"""Этап 6: мониторинг дрифта данных и деградации качества модели (Evidently AI).

Сравнивает «эталонный» датасет (train reference) с «текущим» (новые продакшн-данные):
  * Data Drift — дрейф распределений признаков (DataDriftPreset);
  * Target/Concept Drift — дрейф целевой переменной и скоров модели;
  * Performance decay — ROC-AUC текущей модели на свежих размеченных данных (если есть).

Результаты:
  * reports/drift_report.json — машиночитаемый отчёт;
  * reports/drift_report.html — дашборд для визуального анализа;
  * метрика credit_scoring_drift_share -> Prometheus Pushgateway (для Grafana/алертов);
  * exit code 1, если доля дрифтующих признаков > порога (триггер переобучения).

Запуск:
    python scripts/drift_monitoring.py --current data/production/current.parquet
"""
import argparse
import json
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
REFERENCE_PATH = ROOT / "data" / "processed" / "reference.parquet"
REPORTS_DIR = ROOT / "reports"
DRIFT_THRESHOLD = 0.3
TARGET = "default"


def load_current(path: Path | None) -> pd.DataFrame:
    """Текущие продакшн-данные. Для демо — сэмплированный тест с лёгким сдвигом."""
    if path and path.exists():
        return pd.read_parquet(path)
    demo = pd.read_parquet(ROOT / "data" / "processed" / "test.parquet").copy()
    rng = np.random.default_rng(7)
    # Имитация дрифта: доход и сумма кредита «уползли» вверх
    demo["income"] *= 1.15
    demo["credit_amount"] *= 1.2
    demo["age"] = (demo["age"] + rng.normal(2, 1, len(demo))).clip(18, 75).round().astype(int)
    return demo


def add_model_scores(df: pd.DataFrame, model) -> pd.DataFrame:
    out = df.copy()
    out["prediction"] = model.predict_proba(df.drop(columns=[TARGET], errors="ignore"))[:, 1]
    return out


def run_evidently(reference: pd.DataFrame, current: pd.DataFrame) -> tuple[dict, object]:
    try:  # Evidently >= 0.4 (новый API)
        from evidently import Report
        from evidently.metrics import ValueDrift  # дрейф конкретной колонки
        from evidently.presets import DataDriftPreset

        report = Report(metrics=[
            DataDriftPreset(),                    # data drift по всем признакам
            ValueDrift(column="prediction"),      # concept drift: распределение скоров
            ValueDrift(column=TARGET),            # target drift
        ])
        snapshot = report.run(reference_data=reference, current_data=current)
        snapshot.save_html(str(REPORTS_DIR / "drift_report.html"))
        return json.loads(snapshot.json()), snapshot
    except ImportError:  # старый API (fallback, Evidently < 0.4)
        from evidently.metrics import ColumnDriftMetric, DatasetDriftMetric
        from evidently.report import Report as LegacyReport

        report = LegacyReport(metrics=[
            DatasetDriftMetric(),
            ColumnDriftMetric(column_name="prediction"),
        ])
        report.run(reference_data=reference, current_data=current)
        report.save_html(str(REPORTS_DIR / "drift_report.html"))
        return report.as_dict(), report


def extract_drift_share(report_json: dict) -> float:
    """Достаёт долю дрифтующих признаков из отчёта (устойчиво к версии API)."""
    text = json.dumps(report_json)
    for key in ("share_of_drifted_columns", "drift_share"):
        import re
        m = re.search(rf'"{key}":\s*([0-9.]+)', text)
        if m:
            return float(m.group(1))
    return -1.0


def push_to_gateway(drift_share: float, gateway: str = "pushgateway:9091") -> None:
    try:
        from prometheus_client import CollectorRegistry, Gauge, push_to_gateway as ptg
        registry = CollectorRegistry()
        Gauge("credit_scoring_drift_share", "Share of drifted features",
              registry=registry).set(drift_share)
        ptg(gateway, job="drift_monitoring", registry=registry)
        print(f"Метрика drift_share={drift_share} отправлена в Pushgateway")
    except Exception as exc:  # noqa: BLE001 — pushgateway может быть недоступен локально
        print(f"Pushgateway недоступен ({exc}), пропускаю")


def performance_decay(reference: pd.DataFrame, current: pd.DataFrame) -> dict:
    from sklearn.metrics import roc_auc_score
    result = {}
    for name, df in [("reference", reference), ("current", current)]:
        if TARGET in df.columns:
            result[f"roc_auc_{name}"] = float(roc_auc_score(df[TARGET], df["prediction"]))
    if len(result) == 2:
        result["roc_auc_drop"] = result["roc_auc_reference"] - result["roc_auc_current"]
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--current", type=Path, default=None,
                        help="Путь к parquet с текущими продакшн-данными")
    parser.add_argument("--output", type=Path, default=REPORTS_DIR / "drift_report.json")
    parser.add_argument("--no-push", action="store_true", help="Не пушить метрики")
    args = parser.parse_args()

    REPORTS_DIR.mkdir(exist_ok=True)
    model = joblib.load(ROOT / "models" / "model.pkl")

    reference = add_model_scores(pd.read_parquet(REFERENCE_PATH), model)
    current = add_model_scores(load_current(args.current), model)

    report_json, _ = run_evidently(reference, current)
    drift_share = extract_drift_share(report_json)
    perf = performance_decay(reference, current)

    summary = {
        "drift_share": drift_share,
        "drift_threshold": DRIFT_THRESHOLD,
        "drift_detected": 0 <= DRIFT_THRESHOLD < drift_share,
        "performance": perf,
    }
    args.output.write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    print(json.dumps(summary, indent=2, ensure_ascii=False))

    if not args.no_push:
        push_to_gateway(max(drift_share, 0.0))

    return 1 if summary["drift_detected"] else 0


if __name__ == "__main__":
    sys.exit(main())
