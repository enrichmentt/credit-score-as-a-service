"""Этап 1: конвертация NN-модели в ONNX + валидация корректности конвертации.

Что делает скрипт:
  1. Загружает обученный sklearn-пайплайн (preprocessor + MLPClassifier).
  2. Конвертирует его в ONNX (skl2onnx) с именованным входом float_input.
  3. Валидирует конвертацию: сравнивает вероятности sklearn и onnxruntime
     на тестовом срезе (max |diff| и доля расхождений классов).
  4. Бенчмарк инференса на CPU: sklearn vs ONNX (latency, throughput).

Запуск:
    python -m src.models.onnx_conversion
"""
import json
import time
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = ROOT / "models"
REPORTS_DIR = ROOT / "reports"
TEST_PATH = ROOT / "data" / "processed" / "test.parquet"


def convert(model_path: Path, onnx_path: Path) -> None:
    from skl2onnx import convert_sklearn
    from skl2onnx.common.data_types import FloatTensorType

    model = joblib.load(model_path)
    nn = model.named_steps["model"]
    # В ONNX конвертируем саму нейросеть; препроцессинг (scaler/OHE)
    # остаётся в сервисе на Python — стандартный продакшн-паттерн.
    n_features = len(model.named_steps["preprocessor"].get_feature_names_out())
    initial_type = [("float_input", FloatTensorType([None, n_features]))]

    onnx_model = convert_sklearn(nn, initial_types=initial_type, target_opset=17)
    onnx_path.write_bytes(onnx_model.SerializeToString())
    print(f"ONNX-модель сохранена -> {onnx_path} ({onnx_path.stat().st_size / 1024:.1f} KB)")


def _prepare_inputs(model, X: pd.DataFrame) -> np.ndarray:
    """Прогоняем сырые признаки через preprocessor, чтобы получить вход ONNX-графа."""
    Xt = model.named_steps["preprocessor"].transform(X)
    return Xt.astype(np.float32)


def validate(model, onnx_path: Path, X: pd.DataFrame, y: pd.Series) -> dict:
    import onnxruntime as ort

    sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    input_name = sess.get_inputs()[0].name

    Xt = _prepare_inputs(model, X)
    sklearn_proba = model.predict_proba(X)[:, 1]

    outputs = sess.run(None, {input_name: Xt})
    onnx_proba = _extract_proba(outputs)

    max_abs_diff = float(np.max(np.abs(sklearn_proba - onnx_proba)))
    sklearn_pred = (sklearn_proba >= 0.5).astype(int)
    onnx_pred = (onnx_proba >= 0.5).astype(int)
    mismatch_rate = float(np.mean(sklearn_pred != onnx_pred))

    result = {
        "n_samples": len(X),
        "max_abs_proba_diff": max_abs_diff,
        "class_mismatch_rate": mismatch_rate,
        "passed": bool(max_abs_diff < 1e-4 and mismatch_rate < 1e-3),
    }
    print("Валидация конвертации:", json.dumps(result, indent=2))
    if not result["passed"]:
        raise AssertionError("Конвертация в ONNX не прошла валидацию!")
    return result


def _extract_proba(outputs) -> np.ndarray:
    """Извлекает P(class=1) из выходов onnxruntime (tensor или sequence of maps)."""
    if len(outputs) == 2 and isinstance(outputs[1], list):  # label + probabilities как список словарей
        return np.array([p.get(1, 0.0) for p in outputs[1]], dtype=np.float32)
    proba = outputs[-1]
    proba = np.asarray(proba)
    return proba[:, 1] if proba.ndim == 2 else proba


def benchmark_inference(model, onnx_path: Path, X: pd.DataFrame,
                        n_iter: int = 200, batch_size: int = 32) -> dict:
    """Сравнение производительности инференса sklearn vs ONNX на CPU (batch=32)."""
    import onnxruntime as ort

    sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    input_name = sess.get_inputs()[0].name
    Xt = _prepare_inputs(model, X)
    n = min(batch_size, len(X))

    # Прогрев
    for _ in range(10):
        model.predict_proba(X.iloc[:n])
        sess.run(None, {input_name: Xt[:n]})

    t0 = time.perf_counter()
    for _ in range(n_iter):
        model.predict_proba(X.iloc[:n])
    sklearn_ms = (time.perf_counter() - t0) / n_iter * 1000

    t0 = time.perf_counter()
    for _ in range(n_iter):
        sess.run(None, {input_name: Xt[:n]})
    onnx_ms = (time.perf_counter() - t0) / n_iter * 1000

    return {
        "batch_size": n,
        "sklearn_latency_ms": round(sklearn_ms, 3),
        "onnx_latency_ms": round(onnx_ms, 3),
        "speedup": round(sklearn_ms / onnx_ms, 2),
        "sklearn_throughput_rps": round(n / (sklearn_ms / 1000), 0),
        "onnx_throughput_rps": round(n / (onnx_ms / 1000), 0),
    }


def main() -> None:
    REPORTS_DIR.mkdir(exist_ok=True)
    model_path = MODELS_DIR / "model.pkl"
    onnx_path = MODELS_DIR / "model.onnx"

    model = joblib.load(model_path)
    test_df = pd.read_parquet(TEST_PATH)
    X_test = test_df.drop(columns=["default"])
    y_test = test_df["default"]

    convert(model_path, onnx_path)
    validation = validate(model, onnx_path, X_test, y_test)
    bench = benchmark_inference(model, onnx_path, X_test)

    report = {"validation": validation, "cpu_benchmark": bench}
    (REPORTS_DIR / "onnx_conversion_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False)
    )
    print(json.dumps(bench, indent=2))


if __name__ == "__main__":
    main()
