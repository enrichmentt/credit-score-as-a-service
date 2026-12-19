"""Backend API кредитного скоринга.

* Инференс: ONNX Runtime (int8/fp32 модель), препроцессинг — sklearn-пайплайн.
* A/B-тестирование: заголовок X-Client-Id хэшируется и направляет трафик
  между моделью A (champion) и B (challenger) с долей AB_TRAFFIC_PERCENT.
* Shadow deployment: если задан SHADOW_MODEL_PATH, предсказание теневой модели
  логируется, но не возвращается клиенту.
* Метрики Prometheus: /metrics (latency, счётчики предсказаний, распределение скоров).
* DVC: при старте `dvc pull` подтягивает модель из Object Storage (в Docker-образе).

Запуск локально:
    uvicorn src.api.main:app --host 0.0.0.0 --port 8000
"""
import hashlib
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

import joblib
import numpy as np
from fastapi import FastAPI, Header, HTTPException
from prometheus_client import Counter, Histogram, generate_latest
from pydantic import BaseModel, Field
from starlette.responses import Response

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("credit-scoring-api")

MODELS_DIR = Path(os.getenv("MODELS_DIR", "models"))
PREPROCESSOR_PATH = MODELS_DIR / "model.pkl"
MODEL_A_PATH = Path(os.getenv("MODEL_A_PATH", MODELS_DIR / "model.onnx"))
MODEL_B_PATH = Path(os.getenv("MODEL_B_PATH", MODELS_DIR / "model.int8.onnx"))
SHADOW_MODEL_PATH = os.getenv("SHADOW_MODEL_PATH", "")
AB_TRAFFIC_PERCENT = int(os.getenv("AB_TRAFFIC_PERCENT", "10"))

PREDICT_LATENCY = Histogram(
    "prediction_latency_seconds", "Latency of /predict", ["model_variant"],
    buckets=[0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0],
)
PREDICTIONS_TOTAL = Counter(
    "predictions_total", "Total predictions", ["model_variant", "decision"]
)
SCORE_DIST = Histogram(
    "credit_score", "Distribution of default probabilities", ["model_variant"],
    buckets=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0],
)

NUMERIC = [
    "age", "income", "credit_amount", "duration_months", "existing_credits",
    "debt_to_income", "residence_years", "num_dependents", "monthly_payment",
    "credit_history_length", "delinquencies_2y", "utilization_rate",
    "open_accounts", "loan_to_value", "months_since_inquiry",
]
CATEGORICAL = ["employment_status", "housing", "purpose"]


class Application(BaseModel):
    age: int = Field(..., ge=18, le=100)
    income: float = Field(..., gt=0)
    credit_amount: float = Field(..., gt=0)
    duration_months: int = Field(..., ge=1, le=120)
    existing_credits: int = Field(0, ge=0)
    debt_to_income: float = Field(0.0, ge=0)
    residence_years: int = Field(0, ge=0)
    num_dependents: int = Field(0, ge=0)
    monthly_payment: float = Field(..., gt=0)
    credit_history_length: int = Field(0, ge=0)
    delinquencies_2y: int = Field(0, ge=0)
    utilization_rate: float = Field(0.0, ge=0)
    open_accounts: int = Field(0, ge=0)
    loan_to_value: float = Field(0.0, ge=0)
    months_since_inquiry: int = Field(0, ge=0)
    employment_status: str
    housing: str
    purpose: str


class Prediction(BaseModel):
    default_probability: float
    decision: str  # "approve" | "reject"
    model_variant: str
    threshold: float


class ModelServer:
    def __init__(self):
        import onnxruntime as ort
        self._ort = ort
        self.preprocessor = joblib.load(PREPROCESSOR_PATH).named_steps["preprocessor"]
        self.sessions = {"A": self._load(MODEL_A_PATH)}
        if MODEL_B_PATH.exists() and MODEL_B_PATH != MODEL_A_PATH:
            self.sessions["B"] = self._load(MODEL_B_PATH)
        self.shadow = self._load(Path(SHADOW_MODEL_PATH)) if SHADOW_MODEL_PATH else None
        self.threshold = float(os.getenv("DECISION_THRESHOLD", "0.5"))
        log.info("Loaded variants: %s; shadow=%s", list(self.sessions), bool(self.shadow))

    def _load(self, path: Path):
        return self._ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])

    def choose_variant(self, client_id: str | None) -> str:
        if "B" not in self.sessions or not client_id:
            return "A"
        bucket = int(hashlib.sha256(client_id.encode()).hexdigest(), 16) % 100
        return "B" if bucket < AB_TRAFFIC_PERCENT else "A"

    def predict_proba(self, sess, features: dict) -> float:
        import pandas as pd
        X = pd.DataFrame([features])
        Xt = self.preprocessor.transform(X).astype(np.float32)
        outputs = sess.run(None, {sess.get_inputs()[0].name: Xt})
        if len(outputs) == 2 and isinstance(outputs[1], list):
            return float(outputs[1][0].get(1, 0.0))
        proba = np.asarray(outputs[-1])
        return float(proba[0, 1] if proba.ndim == 2 else proba[0])


# --- Опциональное кеширование предсказаний (Redis) ---
REDIS_URL = os.getenv("REDIS_URL", "")
redis_client = None
if REDIS_URL:
    try:
        import redis
        redis_client = redis.Redis.from_url(REDIS_URL, decode_responses=True,
                                            socket_connect_timeout=2)
        redis_client.ping()
        log.info("Redis cache enabled: %s", REDIS_URL)
    except Exception as exc:  # noqa: BLE001
        log.warning("Redis недоступен, кеширование отключено: %s", exc)
        redis_client = None


def cache_key(features: dict) -> str:
    raw = json.dumps(features, sort_keys=True, ensure_ascii=False)
    return "pred:" + hashlib.sha256(raw.encode()).hexdigest()


server: ModelServer | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global server
    server = ModelServer()
    yield


app = FastAPI(title="Credit Scoring API", version="1.0.0", lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok", "variants": list(server.sessions)}


@app.get("/ready")
def ready():
    if server is None:
        raise HTTPException(503, "model not loaded")
    return {"status": "ready"}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type="text/plain; version=0.0.4")


@app.post("/predict", response_model=Prediction)
def predict(app_in: Application, x_client_id: str | None = Header(default=None)):
    variant = server.choose_variant(x_client_id)
    features = app_in.model_dump()

    key = cache_key(features) + f":{variant}"
    if redis_client is not None:
        cached = redis_client.get(key)
        if cached is not None:
            proba = float(cached)
            decision = "reject" if proba >= server.threshold else "approve"
            PREDICTIONS_TOTAL.labels(model_variant=variant, decision=decision).inc()
            return Prediction(default_probability=round(proba, 4), decision=decision,
                              model_variant=variant, threshold=server.threshold)

    t0 = time.perf_counter()
    proba = server.predict_proba(server.sessions[variant], features)
    PREDICT_LATENCY.labels(model_variant=variant).observe(time.perf_counter() - t0)

    if server.shadow is not None:
        shadow_proba = server.predict_proba(server.shadow, features)
        log.info(json.dumps({"shadow": True, "proba": shadow_proba, "client": x_client_id}))

    decision = "reject" if proba >= server.threshold else "approve"
    PREDICTIONS_TOTAL.labels(model_variant=variant, decision=decision).inc()
    SCORE_DIST.labels(model_variant=variant).observe(proba)
    if redis_client is not None:
        redis_client.setex(key, 3600, proba)  # TTL 1 час
    return Prediction(
        default_probability=round(proba, 4),
        decision=decision,
        model_variant=variant,
        threshold=server.threshold,
    )
