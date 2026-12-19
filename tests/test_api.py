"""Тесты API."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.api.main import app

FIXTURE = Path(__file__).parent / "fixtures" / "sample_application.json"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_predict(client):
    payload = json.loads(FIXTURE.read_text())
    r = client.post("/predict", json=payload, headers={"X-Client-Id": "test-client"})
    assert r.status_code == 200
    body = r.json()
    assert 0.0 <= body["default_probability"] <= 1.0
    assert body["decision"] in ("approve", "reject")
    assert body["model_variant"] in ("A", "B")


def test_predict_validation_error(client):
    r = client.post("/predict", json={"age": 10})
    assert r.status_code == 422


def test_metrics_endpoint(client):
    client.post("/predict", json=json.loads(FIXTURE.read_text()))
    r = client.get("/metrics")
    assert r.status_code == 200
    assert "predictions_total" in r.text
