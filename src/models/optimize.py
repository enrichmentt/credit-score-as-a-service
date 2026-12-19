"""Этап 1: оптимизация ONNX-модели — dynamic quantization (INT8) + метрики до/после.

Что делает скрипт:
  1. Применяет dynamic quantization (onnxruntime.quantization) — веса float32 -> int8.
  2. Сравнивает: размер файла, latency/throughput на CPU, качество (ROC-AUC, max diff).
  3. Сохраняет reports/optimization_report.json.

Запуск:
    python -m src.models.optimize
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


def quantize(onnx_path: Path, out_path: Path) -> None:
    from onnxruntime.quantization import QuantType, quantize_dynamic

    quantize_dynamic(
        model_input=str(onnx_path),
        model_output=str(out_path),
        weight_type=QuantType.QInt8,
    )
    print(f"Квантизованная модель -> {out_path} ({out_path.stat().st_size / 1024:.1f} KB)")


def bench_session(sess, Xt: np.ndarray, n_iter: int = 200, batch_size: int = 32) -> dict:
    input_name = sess.get_inputs()[0].name
    n = min(batch_size, len(Xt))
    for _ in range(10):  # прогрев
        sess.run(None, {input_name: Xt[:n]})
    t0 = time.perf_counter()
    for _ in range(n_iter):
        sess.run(None, {input_name: Xt[:n]})
    ms = (time.perf_counter() - t0) / n_iter * 1000
    return {"latency_ms": round(ms, 3), "throughput_rps": round(n / (ms / 1000), 0)}


def proba_of(sess, Xt: np.ndarray) -> np.ndarray:
    input_name = sess.get_inputs()[0].name
    outputs = sess.run(None, {input_name: Xt})
    if len(outputs) == 2 and isinstance(outputs[1], list):
        return np.array([p.get(1, 0.0) for p in outputs[1]], dtype=np.float32)
    proba = np.asarray(outputs[-1])
    return proba[:, 1] if proba.ndim == 2 else proba


def main() -> None:
    import onnxruntime as ort
    from sklearn.metrics import roc_auc_score

    REPORTS_DIR.mkdir(exist_ok=True)
    onnx_fp32 = MODELS_DIR / "model.onnx"
    onnx_int8 = MODELS_DIR / "model.int8.onnx"

    quantize(onnx_fp32, onnx_int8)

    model = joblib.load(MODELS_DIR / "model.pkl")
    test_df = pd.read_parquet(ROOT / "data" / "processed" / "test.parquet")
    X_test = test_df.drop(columns=["default"])
    y_test = test_df["default"].to_numpy()
    Xt = model.named_steps["preprocessor"].transform(X_test).astype(np.float32)

    sess_fp32 = ort.InferenceSession(str(onnx_fp32), providers=["CPUExecutionProvider"])
    sess_int8 = ort.InferenceSession(str(onnx_int8), providers=["CPUExecutionProvider"])

    proba_fp32 = proba_of(sess_fp32, Xt)
    proba_int8 = proba_of(sess_int8, Xt)

    size_fp32 = onnx_fp32.stat().st_size
    size_int8 = onnx_int8.stat().st_size

    report = {
        "model_size_kb": {
            "fp32": round(size_fp32 / 1024, 1),
            "int8": round(size_int8 / 1024, 1),
            "compression_ratio": round(size_fp32 / size_int8, 2),
        },
        "cpu_benchmark": {
            "fp32": bench_session(sess_fp32, Xt),
            "int8": bench_session(sess_int8, Xt),
        },
        "quality": {
            "roc_auc_fp32": float(roc_auc_score(y_test, proba_fp32)),
            "roc_auc_int8": float(roc_auc_score(y_test, proba_int8)),
            "max_abs_proba_diff": float(np.max(np.abs(proba_fp32 - proba_int8))),
        },
    }
    speedup = report["cpu_benchmark"]["fp32"]["latency_ms"] / report["cpu_benchmark"]["int8"]["latency_ms"]
    report["cpu_benchmark"]["speedup_int8_vs_fp32"] = round(speedup, 2)

    (REPORTS_DIR / "optimization_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False)
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
