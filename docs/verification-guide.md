# Пошаговая локальная проверка проекта

Каждый шаг — команда и ожидаемый результат.
Проверено на Windows 11 + Docker Desktop 29 (Kubernetes включён).

## 0. Предусловия

- Docker Desktop запущен, **Settings → Kubernetes → Enable Kubernetes** ✓
- Python 3.11+ : `pip install -r requirements.txt`
- В git-bash: `export PATH="$PATH:/c/Program Files/Docker/Docker/resources/bin"`

---

## 1. ML-пайплайн (Этап 1)

```bash
python -m src.data.make_dataset       # -> data/raw/credit_scoring.csv (20 000 строк)
python -m src.models.train            # обучение NN, ~30 сек
python -m src.models.onnx_conversion  # конвертация + валидация
python -m src.models.optimize         # INT8 quantization
python -m src.models.benchmark        # нагрузочный тест
```

Ожидаемое:

- `models/metrics.json` → `roc_auc ≈ 0.985`
- `reports/onnx_conversion_report.json` → `"passed": true`, `max_abs_proba_diff ≈ 3e-7`,
  ONNX быстрее sklearn ~в 100 раз
- `reports/optimization_report.json` → размер 16.8 KB → 8.2 KB, ROC-AUC без деградации
- `reports/benchmark_report.md` → таблица RPS/latency + рекомендация ресурсов

## 2. Тесты

```bash
pytest tests/ -v    # 7 passed: модель, ONNX-эквивалентность, API
```

## 3. Контейнеры (Этап 3)

```bash
docker build -f docker/backend.Dockerfile -t credit-scoring-backend:v1 .
docker build -f docker/frontend.Dockerfile -t credit-scoring-frontend:v1 .
```

Ожидаемое: backend ~760 МБ, frontend ~48 МБ, сборка успешна.

## 4. Быстрый демо-режим без кубера (опционально)

Если Kubernetes не нужен прямо сейчас — приложение можно поднять просто в контейнерах:

```bash
docker network create mlops
docker run -d --name backend --network mlops \
  --network-alias credit-scoring-backend.credit-scoring.svc.cluster.local \
  -p 8000:8000 credit-scoring-backend:v1
docker run -d --name frontend --network mlops -p 8080:8080 credit-scoring-frontend:v1
```

- Форма: http://localhost:8080 · Swagger: http://localhost:8000/docs · метрики: http://localhost:8000/metrics
- **Важно:** backend должен стартовать первым — nginx frontend резолвит имя backend при старте.
  Если frontend упал с `host not found in upstream` — `docker restart frontend`.

## 5. Деплой в локальный Kubernetes

```bash
# Образы локальные — подменяем реестр
sed 's|cr.yandex/<registry-id>/credit-scoring-backend:latest|credit-scoring-backend:v1|' \
  k8s/deployment-backend.yaml > /tmp/backend-local.yaml
sed 's|cr.yandex/<registry-id>/credit-scoring-frontend:latest|credit-scoring-frontend:v1|' \
  k8s/deployment-frontend.yaml > /tmp/frontend-local.yaml

kubectl apply -f k8s/namespace.yaml -f k8s/configmap.yaml -f k8s/secret.yaml \
  -f k8s/redis.yaml -f k8s/networkpolicy.yaml -f k8s/service.yaml -f k8s/hpa.yaml \
  -f k8s/servicemonitor.yaml -f /tmp/backend-local.yaml -f /tmp/frontend-local.yaml
```

Ожидаемое (`kubectl -n credit-scoring get pods`): 2× backend, 2× frontend, 1× redis — все `Running`.

## 5. API в кластере

```bash
kubectl -n credit-scoring port-forward svc/credit-scoring-backend 9000:8000 &
curl http://localhost:9000/health
curl -X POST http://localhost:9000/predict -H "Content-Type: application/json" \
  -H "X-Client-Id: demo" -d @tests/fixtures/sample_application.json
```

Ожидаемое: `{"status":"ok","variants":["A","B"]}` и JSON с `default_probability`,
`decision`, `model_variant` (A или B — A/B-роутинг по X-Client-Id).

## 6. Ingress

```bash
helm install ingress-nginx ingress-nginx/ingress-nginx -n ingress-nginx --create-namespace \
  --set controller.hostPort.enabled=true
# локальный вариант без TLS:
sed -e 's|scoring.example.com|localhost|g' -e '/ssl-redirect/d' -e '/cert-manager.io/d' \
  -e '/^  tls:/,$d' k8s/ingress.yaml > /tmp/ingress-local.yaml
kubectl apply -f /tmp/ingress-local.yaml

curl http://localhost/api/health                        # {"status":"ok",...}
curl -X POST http://localhost/api/predict ...           # то же, что выше
curl http://localhost/                                   # HTML-форма скоринга
```

## 7. Rolling update и HPA

```bash
# Rolling update без простоя:
kubectl -n credit-scoring patch deployment credit-scoring-backend \
  -p '{"spec":{"template":{"metadata":{"annotations":{"demo":"1"}}}}}'
kubectl -n credit-scoring rollout status deployment/credit-scoring-backend
# Видно: сначала поднимаются новые поды, потом гаснут старые (maxUnavailable: 0)

# HPA:
kubectl -n credit-scoring get hpa
# TARGETS: cpu: X%/70%, memory: Y%/80% (нужен metrics-server, см. ниже)
```

metrics-server для локального кубера:

```bash
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml
kubectl patch deployment metrics-server -n kube-system --type='json' \
  -p='[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]'
```

Автомасштабирование под нагрузкой:

```bash
kubectl -n credit-scoring get hpa -w &   # наблюдаем
# В другом терминале гоняем нагрузку:
for i in $(seq 1 2000); do curl -s -X POST http://localhost/api/predict \
  -H "Content-Type: application/json" -d @tests/fixtures/sample_application.json > /dev/null; done
# REPLICAS вырастет 2 -> 3+
```

## 8. Мониторинг (Этап 5) — два варианта

### 8a. Docker Compose (лёгкий, вне кубера)

```bash
docker-compose -f docker-compose.monitoring.yml up -d
```

- Grafana: http://localhost:3000 → Dashboards → **Credit Scoring — ML Service**
- Prometheus: http://localhost:9090 → Status → Targets (все up)
- Alertmanager: http://localhost:9093
- Сырые метрики: http://localhost:8000/metrics

### 8b. В Kubernetes (полный стек)

```bash
# ВАЖНО для Docker Desktop: пингуем Prometheus v2 (v3 падает с SIGSEGV)
# и выключаем node-exporter (на Docker Desktop всё равно не работает)
helm install monitoring prometheus-community/kube-prometheus-stack -n monitoring \
  --create-namespace --set grafana.adminPassword=admin \
  --set prometheus.prometheusSpec.ruleSelectorNilUsesHelmValues=false \
  --set prometheus.prometheusSpec.serviceMonitorSelectorNilUsesHelmValues=false \
  --set prometheus.prometheusSpec.image.registry=quay.io \
  --set prometheus.prometheusSpec.image.repository=prometheus/prometheus \
  --set prometheus.prometheusSpec.image.tag=v2.53.4 \
  --set nodeExporter.enabled=false

# Наш дашборд и алерты
kubectl -n monitoring create configmap ml-dashboard \
  --from-file=monitoring/grafana/dashboards/ml-service-dashboard.json
kubectl -n monitoring label configmap ml-dashboard grafana_dashboard=1

kubectl -n monitoring port-forward svc/monitoring-grafana 3000:80
# http://localhost:3000 (admin/admin) → дашборд Credit Scoring
kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-prometheus 9090:9090
# Status → Targets → serviceMonitor/credit-scoring-backend — up
```

## 9. Дрифт-мониторинг (Этап 6)

```bash
python scripts/drift_monitoring.py --no-push
```

Ожидаемое: JSON с `drift_share`, `drift_detected`, `roc_auc_drop`;
визуальный отчёт — `reports/drift_report.html` (открыть в браузере).

## 10. Terraform (Этап 2)

Без облака (валидация конфигурации; в РФ реестр провайдеров недоступен напрямую —
используется зеркало Yandex Cloud и OpenTofu):

```bash
cd terraform
tofu fmt -recursive
TF_CLI_CONFIG_FILE=/tmp/tofu.rc tofu init -backend=false
TF_CLI_CONFIG_FILE=/tmp/tofu.rc tofu validate
# Success! The configuration is valid.
```

`tofu.rc`: network_mirror `https://terraform-mirror.yandexcloud.net/`.

## 11. Остановка

```bash
docker rm -f backend frontend                          # standalone-контейнеры (если были)
docker-compose -f docker-compose.monitoring.yml down   # compose-стек
kubectl delete namespace credit-scoring monitoring     # K8s-часть
# Kubernetes выключается в Docker Desktop Settings (Reset Kubernetes Cluster)
```
