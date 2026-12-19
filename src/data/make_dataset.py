"""Генерация датасета кредитного скоринга.

Используется синтетический датасет, воспроизводящий структуру
German Credit Data: смесь числовых и категориальных признаков,
целевая переменная — дефолт заёмщика (1) / возврат кредита (0).

Запуск:
    python -m src.data.make_dataset
"""
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.datasets import make_classification

RAW_DIR = Path(__file__).resolve().parents[2] / "data" / "raw"
RANDOM_STATE = 42


def generate(n_samples: int = 20_000) -> pd.DataFrame:
    X, y = make_classification(
        n_samples=n_samples,
        n_features=15,
        n_informative=9,
        n_redundant=3,
        n_classes=2,
        weights=[0.7, 0.3],  # дисбаланс классов, характерный для скоринга
        flip_y=0.02,
        random_state=RANDOM_STATE,
    )
    rng = np.random.default_rng(RANDOM_STATE)

    df = pd.DataFrame(X, columns=[f"num_{i}" for i in range(X.shape[1])])
    # Осмысленные имена признаков
    df = df.rename(columns={
        "num_0": "age",
        "num_1": "income",
        "num_2": "credit_amount",
        "num_3": "duration_months",
        "num_4": "existing_credits",
        "num_5": "debt_to_income",
        "num_6": "residence_years",
        "num_7": "num_dependents",
        "num_8": "monthly_payment",
        "num_9": "credit_history_length",
        "num_10": "delinquencies_2y",
        "num_11": "utilization_rate",
        "num_12": "open_accounts",
        "num_13": "loan_to_value",
        "num_14": "months_since_inquiry",
    })
    # Приведение к реалистичным диапазонам
    df["age"] = (df["age"] * 10 + 40).clip(18, 75).round().astype(int)
    df["income"] = (df["income"] * 40_000 + 90_000).clip(15_000, 500_000).round(0)
    df["credit_amount"] = (df["credit_amount"] * 150_000 + 350_000).clip(10_000, 2_000_000).round(0)
    df["duration_months"] = (df["duration_months"] * 12 + 30).clip(6, 84).round().astype(int)
    df["existing_credits"] = (df["existing_credits"] + 2).clip(0, 8).round().astype(int)
    df["debt_to_income"] = (df["debt_to_income"] * 0.15 + 0.35).clip(0, 1).round(3)
    df["residence_years"] = (df["residence_years"] * 3 + 6).clip(0, 30).round().astype(int)
    df["num_dependents"] = (df["num_dependents"] * 0.5 + 1).clip(0, 5).round().astype(int)
    df["monthly_payment"] = (df["monthly_payment"] * 5_000 + 15_000).clip(1_000, 100_000).round(0)
    df["credit_history_length"] = (df["credit_history_length"] * 24 + 72).clip(0, 360).round().astype(int)
    df["delinquencies_2y"] = (df["delinquencies_2y"] * 0.5 + 0.5).clip(0, 6).round().astype(int)
    df["utilization_rate"] = (df["utilization_rate"] * 0.2 + 0.5).clip(0, 1).round(3)
    df["open_accounts"] = (df["open_accounts"] + 4).clip(0, 15).round().astype(int)
    df["loan_to_value"] = (df["loan_to_value"] * 0.15 + 0.6).clip(0, 1.2).round(3)
    df["months_since_inquiry"] = (df["months_since_inquiry"] * 2 + 6).clip(0, 36).round().astype(int)

    # Категориальные признаки
    df["employment_status"] = rng.choice(
        ["employed", "self_employed", "unemployed", "retired"],
        size=n_samples, p=[0.65, 0.2, 0.08, 0.07],
    )
    df["housing"] = rng.choice(["own", "rent", "mortgage"], size=n_samples, p=[0.35, 0.3, 0.35])
    df["purpose"] = rng.choice(
        ["car", "consumer", "mortgage", "education", "business"],
        size=n_samples, p=[0.25, 0.35, 0.15, 0.1, 0.15],
    )

    df["default"] = y
    return df


def main() -> None:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    df = generate()
    out = RAW_DIR / "credit_scoring.csv"
    df.to_csv(out, index=False)
    print(f"Saved {len(df)} rows -> {out}")


if __name__ == "__main__":
    main()
