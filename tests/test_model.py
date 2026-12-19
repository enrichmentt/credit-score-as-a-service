"""Тесты качества и корректности модели."""
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "models"


@pytest.fixture(scope="module")
def model():
    assert (MODELS / "model.pkl").exists(), "Сначала запустите python -m src.models.train"
    return joblib.load(MODELS / "model.pkl")


@pytest.fixture(scope="module")
def test_data():
    df = pd.read_parquet(ROOT / "data" / "processed" / "test.parquet")
    return df.drop(columns=["default"]), df["default"]


def test_metrics_above_threshold():
    metrics = json.loads((MODELS / "metrics.json").read_text())
    assert metrics["roc_auc"] >= 0.75, f"ROC-AUC слишком низкий: {metrics['roc_auc']}"


def test_prediction_shape_and_range(model, test_data):
    X, _ = test_data
    proba = model.predict_proba(X.head(100))[:, 1]
    assert proba.shape == (100,)
    assert np.all((proba >= 0) & (proba <= 1))


def test_onnx_matches_sklearn(model, test_data):
    """Валидация корректности ONNX-конвертации."""
    onnx_path = MODELS / "model.onnx"
    if not onnx_path.exists():
        pytest.skip("ONNX-модель ещё не создана")
    import onnxruntime as ort

    X, _ = test_data
    X = X.head(500)
    sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    Xt = model.named_steps["preprocessor"].transform(X).astype(np.float32)
    out = sess.run(None, {sess.get_inputs()[0].name: Xt})
    if len(out) == 2 and isinstance(out[1], list):
        onnx_proba = np.array([p.get(1, 0.0) for p in out[1]])
    else:
        onnx_proba = np.asarray(out[-1])[:, 1]
    sklearn_proba = model.predict_proba(X)[:, 1]
    assert np.max(np.abs(sklearn_proba - onnx_proba)) < 1e-4
