# CreditScore-as-a-Service

Промышленное развертывание кредитной скоринговой системы с полным MLOps-циклом.

Нейронная сеть (MLP) кредитного скоринга упакована в отказоустойчивую систему:
ONNX-инференс, Kubernetes, Terraform IaC, CI/CD с security-сканированием,
мониторинг Prometheus/Grafana/Loki, дрифт-мониторинг Evidently и
автоматическое переобучение через Airflow.

## Структура репозитория

```
├── src/
│   ├── data/make_dataset.py        # генерация датасета скоринга
│   ├── models/train.py             # обучение NN (MLPClassifier)
│   ├── models/onnx_conversion.py   # конвертация в ONNX + валидация + CPU-бенчмарк
│   ├── models/optimize.py          # INT8 quantization + метрики до/после
│   ├── models/benchmark.py         # нагрузочное тестирование, benchmark-отчёт
│   └── api/main.py                 # FastAPI: /predict, /metrics, A/B, shadow, Redis-кеш
├── frontend/                       # статика + nginx-конфиг
├── docker/                         # многостадийные Dockerfile (backend с DVC, frontend)
├── k8s/                            # манифесты: deployments, services, ingress, HPA,
│                                   # configmap/secret, networkpolicy, redis
├── terraform/                      # IaC: модули vpc / kubernetes / storage / monitoring,
│                                   # remote state в Object Storage
├── .github/workflows/ci-cd.yml     # build → test → security → deploy → monitor
├── monitoring/                     # prometheus (+rules), grafana (дашборды),
│                                   # loki, alertmanager
├── scripts/
│   ├── drift_monitoring.py         # Evidently: data/concept drift, performance decay
│   └── canary_watch.py             # наблюдение за canary, авто-откат
├── airflow/dags/retraining_dag.py  # DAG переобучения (расписание + триггеры)
├── tests/                          # pytest: модель, ONNX-валидация, API
├── docs/architecture.md            # архитектура системы
├── docs/deployment.md              # развёртывание в Yandex Cloud
├── docs/verification-guide.md      # пошаговая локальная проверка
├── docs/runbook.md                 # реагирование на инциденты
├── dvc.yaml                        # DVC-пайплайн воспроизводимости
└── requirements.txt
```

## Быстрый старт (локально)

```bash
pip install -r requirements.txt

# Этап 1: данные -> обучение -> ONNX -> оптимизация -> бенчмарк
python -m src.data.make_dataset
python -m src.models.train
python -m src.models.onnx_conversion   # валидация конвертации внутри
python -m src.models.optimize          # INT8 quantization
python -m src.models.benchmark         # reports/benchmark_report.md

# API
uvicorn src.api.main:app --port 8000
curl -X POST localhost:8000/predict \
  -H "Content-Type: application/json" \
  -d @tests/fixtures/sample_application.json

# Тесты
pytest tests/ -v

# Дрифт-мониторинг
python scripts/drift_monitoring.py --no-push
```

То же самое через DVC: `dvc repro` (remote настроен в `.dvc/config`).

## Развертывание инфраструктуры (Этап 2)

```bash
cd terraform
terraform init \
  -backend-config="access_key=$YC_SA_ACCESS_KEY" \
  -backend-config="secret_key=$YC_SA_SECRET_KEY"
terraform apply -var="cloud_id=$YC_CLOUD_ID" -var="folder_id=$YC_FOLDER_ID"
yc managed-kubernetes cluster get-credentials credit-scoring-k8s --external
kubectl apply -f k8s/
```

Модули: `vpc` (сеть + NAT), `kubernetes` (кластер, CPU/GPU node groups, KMS, Calico),
`storage` (Object Storage с версионированием для DVC/моделей), `monitoring` (log group, SA).

## CI/CD (Этап 4)

Пайплайн `.github/workflows/ci-cd.yml`:

| Стадия | Содержание |
|--------|-----------|
| test | lint (ruff), обучение+конвертация модели, pytest, валидация манифестов и Terraform |
| security | pip-audit (уязвимости зависимостей), gitleaks (секреты) |
| build | многостадийные образы backend/frontend, Trivy-скан (блок по HIGH/CRITICAL), push в Container Registry |
| deploy-staging | rolling update в staging + smoke-тест (ветка main) |
| deploy-production | rolling update в prod по тегу `v*`, **автоматический rollback** при провале smoke-теста |
| monitor | post-deploy health-watch + drift-check (Evidently) |

## Мониторинг (Этапы 5–6)

* **Prometheus**: scrape API (`/metrics`), инфраструктура; правила алертов — `monitoring/prometheus/rules/alerts.yml`.
* **Grafana**: дашборд *Credit Scoring — ML Service* (RPS, latency p50/p95/p99, approve/reject,
  распределение скоров A/B, ресурсы подов, drift gauge).
* **Loki**: централизованные логи; теневые предсказания помечены `shadow=true`.
* **Alertmanager**: Telegram-уведомления, критические — с эскалацией. Runbook: `docs/runbook.md`.
* **Evidently**: data drift + target/concept drift + ROC-AUC decay;
  метрика `credit_scoring_drift_share` пушится в Prometheus; HTML-дашборд — `reports/drift_report.html`.

## Переобучение (Этап 7)

Airflow DAG `credit_scoring_retraining`:

* триггеры — еженедельное расписание, новый батч в S3 (S3KeySensor), обнаруженный дрифт;
* качественный гейт — новая модель не хуже порога ROC-AUC и текущей продакшн-модели;
* canary-выкат (10% трафика как вариант B) → `canary_watch.py` → promote или **авто-rollback**.

## Результаты Этапа 1

См. `reports/`:

* `onnx_conversion_report.json` — валидация конвертации (max |Δp| < 1e-4) и CPU-бенчмарк sklearn vs ONNX;
* `optimization_report.json` — размер/latency/качество FP32 vs INT8;
* `benchmark_report.md` — нагрузочные тесты (batch × concurrency) и рекомендуемая конфигурация ресурсов.
