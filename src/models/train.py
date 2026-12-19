"""Обучение нейронной сети (MLP) для кредитного скоринга.

Пайплайн: StandardScaler (числовые) + OneHotEncoder (категориальные) -> MLPClassifier.
Сохраняет: sklearn-пайплайн (joblib), метрики (metrics.json), обученный и тестовый сплиты.

Запуск:
    python -m src.models.train
"""
import json
import time
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.metrics import (
    accuracy_score,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import train_test_split
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

ROOT = Path(__file__).resolve().parents[2]
DATA_PATH = ROOT / "data" / "raw" / "credit_scoring.csv"
MODELS_DIR = ROOT / "models"
PROCESSED_DIR = ROOT / "data" / "processed"

TARGET = "default"
NUMERIC = [
    "age", "income", "credit_amount", "duration_months", "existing_credits",
    "debt_to_income", "residence_years", "num_dependents", "monthly_payment",
    "credit_history_length", "delinquencies_2y", "utilization_rate",
    "open_accounts", "loan_to_value", "months_since_inquiry",
]
CATEGORICAL = ["employment_status", "housing", "purpose"]
FEATURES = NUMERIC + CATEGORICAL


def build_pipeline() -> Pipeline:
    preprocessor = ColumnTransformer(
        transformers=[
            ("num", StandardScaler(), NUMERIC),
            ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), CATEGORICAL),
        ]
    )
    # Нейронная сеть: 2 скрытых слоя 64/32, ReLU, Adam, early stopping
    nn = MLPClassifier(
        hidden_layer_sizes=(64, 32),
        activation="relu",
        solver="adam",
        alpha=1e-4,
        batch_size=256,
        learning_rate_init=1e-3,
        max_iter=300,
        early_stopping=True,
        validation_fraction=0.15,
        n_iter_no_change=15,
        random_state=42,
    )
    return Pipeline([("preprocessor", preprocessor), ("model", nn)])


def evaluate(model: Pipeline, X: pd.DataFrame, y: pd.Series) -> dict:
    proba = model.predict_proba(X)[:, 1]
    pred = (proba >= 0.5).astype(int)
    return {
        "roc_auc": float(roc_auc_score(y, proba)),
        "accuracy": float(accuracy_score(y, pred)),
        "precision": float(precision_score(y, pred, zero_division=0)),
        "recall": float(recall_score(y, pred, zero_division=0)),
        "f1": float(f1_score(y, pred, zero_division=0)),
    }


def main() -> None:
    MODELS_DIR.mkdir(exist_ok=True)
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)

    df = pd.read_csv(DATA_PATH)
    X, y = df[FEATURES], df[TARGET]

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, stratify=y, random_state=42
    )
    # Reference-срез для мониторинга дрифта (Evidently)
    reference = X_train.sample(n=min(5_000, len(X_train)), random_state=42).copy()
    reference[TARGET] = y_train.loc[reference.index]
    reference.to_parquet(PROCESSED_DIR / "reference.parquet", index=False)
    X_test.assign(**{TARGET: y_test}).to_parquet(PROCESSED_DIR / "test.parquet", index=False)

    t0 = time.perf_counter()
    model = build_pipeline()
    model.fit(X_train, y_train)
    train_time = time.perf_counter() - t0

    metrics = evaluate(model, X_test, y_test)
    metrics["train_time_sec"] = round(train_time, 2)
    metrics["train_size"] = len(X_train)
    metrics["test_size"] = len(X_test)

    joblib.dump(model, MODELS_DIR / "model.pkl")
    (MODELS_DIR / "metrics.json").write_text(json.dumps(metrics, indent=2, ensure_ascii=False))

    print("Метрики на тесте:")
    for k, v in metrics.items():
        print(f"  {k}: {v}")
    print(f"Модель сохранена -> {MODELS_DIR / 'model.pkl'}")


if __name__ == "__main__":
    main()
