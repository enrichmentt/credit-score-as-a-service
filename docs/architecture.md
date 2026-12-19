# Архитектура системы

## Обзор

Промышленная кредитная скоринговая система с полным MLOps-циклом:
обучение → ONNX-оптимизация → контейнеризация → Kubernetes → CI/CD → мониторинг → переобучение.

```
                        ┌───────────────────────────────────────────────────┐
                        │                 Yandex Cloud                       │
                        │                                                    │
  Клиенты ──HTTPS──► Ingress (nginx, TLS, rate-limit)                        │
                        │        ┌─────────────┐                             │
                        ├───────►│  Frontend   │ (nginx, статика)           │
                        │        └──────┬──────┘                             │
                        │               │ /api/*                             │
                        │        ┌──────▼──────┐      ┌──────────┐          │
                        ├───────►│  Backend    │◄────►│  Redis   │ (кеш)    │
                        │        │ FastAPI+ONNX│      └──────────┘          │
                        │        │  A/B: v1/v2 │                            │
                        │        └──────┬──────┘                            │
                        │               │ metrics / logs                    │
                        │   ┌───────────▼───────────────┐                   │
                        │   │ Prometheus + Alertmanager │                   │
                        │   │ Grafana (дашборды)        │                   │
                        │   │ Loki (логи)               │                   │
                        │   └───────────┬───────────────┘                   │
                        │               │ drift metrics                     │
                        │        ┌──────▼──────┐      ┌───────────────┐    │
                        │        │  Airflow    │─────►│ Object Storage│    │
                        │        │ retraining  │ DVC  │ (модели,данные)    │
                        │        └─────────────┘      └───────────────┘    │
                        └───────────────────────────────────────────────────┘
```

## Компоненты

| Компонент | Технология | Назначение |
|-----------|-----------|------------|
| Модель | sklearn MLPClassifier (NN 64×32) | Скоринг P(default) |
| Формат инференса | ONNX (FP32 + INT8 quantized) | Быстрый инференс на CPU |
| Backend | FastAPI + onnxruntime | /predict, /health, /metrics |
| Frontend | nginx + статика | Форма заявки |
| Данные/модели | DVC + Object Storage (S3) | Версионирование |
| Инфраструктура | Terraform (VPC/K8s/Storage/Monitoring) | IaC, remote state в S3 |
| Оркестрация | Managed Kubernetes, Calico NetworkPolicy | Продакшн-рантайм |
| CI/CD | GitHub Actions | test → security → build → deploy → monitor |
| Мониторинг | Prometheus, Grafana, Loki, Alertmanager | Метрики, логи, алерты |
| Дрифт | Evidently AI + Pushgateway | Data/concept drift, performance decay |
| Переобучение | Airflow DAG | Расписание + триггеры по данным/дрифту |
| Кеш | Redis | Кеш предсказаний (опционально) |

## A/B-тестирование и shadow deployment

* Вариант **A** (champion) — `model.onnx` (FP32), вариант **B** (challenger) — `model.int8.onnx` (INT8).
* Роутинг по `X-Client-Id`: SHA-256 хэш клиента → детерминированное ведро
  (`AB_TRAFFIC_PERCENT` процентов уходит в B). Клиент всегда попадает в одну группу.
* Shadow: при заданном `SHADOW_MODEL_PATH` предсказание теневой модели только логируется
  (метка `shadow=true` в Loki) и не влияет на ответ — безопасная проверка новых моделей на реальном трафике.
* Решение о промоушне — по метрикам Prometheus (latency, reject-rate) через `scripts/canary_watch.py`.

## Потоки данных

1. **Инференс:** клиент → Ingress → Frontend → Backend (preprocess → ONNX → score) → ответ; метрики → Prometheus; логи → Loki.
2. **Обучение:** данные → `make_dataset` → `train` → `onnx_conversion` → `optimize` → `benchmark` → DVC push → Object Storage.
3. **Переобучение:** Airflow (расписание/S3-sensor/дрифт) → retrain → валидация → canary deploy → watch → promote/rollback.

## Безопасность

* Secrets в etcd шифруются KMS (Terraform), в Git — только плейсхолдеры (SOPS/External Secrets).
* NetworkPolicy: default-deny, точечные разрешения (ingress → backend, monitoring → metrics, DNS, 443 наружу).
* Образы: non-root пользователь, slim-база, Trivy-сканирование в CI, блокировка по CRITICAL/HIGH.
* pip-audit и gitleaks на каждый PR.

## Масштабирование

* HPA: 2–10 реплик backend по CPU 70% / memory 80%.
* Cluster autoscaler: auto_scale в node group (min=2, max=6).
* GPU node group (taint `nvidia.com/gpu`) — под переобучение/тяжёлые модели, отключается `gpu_node_count=0`.
