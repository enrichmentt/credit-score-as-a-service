# Ручная проверка и развёртывание в Yandex Cloud

## Часть 1. Ручная проверка локально

### 1.1 ML-пайплайн (уже прогнан, повторяется так)

```bash
pip install -r requirements.txt

python -m src.data.make_dataset        # data/raw/credit_scoring.csv (20k строк)
python -m src.models.train             # models/model.pkl + metrics.json
python -m src.models.onnx_conversion   # models/model.onnx + валидация конвертации
python -m src.models.optimize          # models/model.int8.onnx + отчёт до/после
python -m src.models.benchmark         # reports/benchmark_report.md
pytest tests/ -v                       # 7 тестов
```

**Что проверять глазами:**

| Файл | Критерий приёмки |
|------|------------------|
| `models/metrics.json` | `roc_auc >= 0.75` |
| `reports/onnx_conversion_report.json` | `passed: true`, `max_abs_proba_diff < 1e-4` |
| `reports/optimization_report.json` | размер уменьшился, ROC-AUC int8 ≈ fp32 |
| `reports/benchmark_report.md` | таблица RPS/latency + рекомендация конфигурации |

### 1.2 API вживую

```bash
uvicorn src.api.main:app --port 8000
```

В другом терминале:

```bash
# health
curl http://localhost:8000/health
# предсказание (A/B-роутинг по X-Client-Id)
curl -X POST http://localhost:8000/predict \
  -H "Content-Type: application/json" -H "X-Client-Id: user-42" \
  -d @tests/fixtures/sample_application.json
# метрики Prometheus
curl http://localhost:8000/metrics | grep predictions_total
```

Swagger UI: http://localhost:8000/docs — можно покликать `/predict` руками.

Проверка A/B: меняйте `X-Client-Id` — у ~10 % клиентов в ответе будет `"model_variant": "B"`.

### 1.3 Дрифт-мониторинг

```bash
python scripts/drift_monitoring.py --no-push
```

Ожидаемый результат: `drift_detected: true` (в демо-данных сдвиг заложен намеренно),
exit code 1. Открыть `reports/drift_report.html` в браузере — визуальный отчёт Evidently.

### 1.4 Docker (нужен Docker Desktop)

```bash
# сборка
docker build -f docker/backend.Dockerfile -t credit-scoring-backend .
docker build -f docker/frontend.Dockerfile -t credit-scoring-frontend .

# запуск
docker run -p 8000:8000 credit-scoring-backend
docker run -p 8080:8080 credit-scoring-frontend

# стек мониторинга локально
docker compose -f docker-compose.monitoring.yml up -d
# Prometheus: http://localhost:9090  Grafana: http://localhost:3000
```

Проверить, что образы «тощие» и непривилегированные: `docker images` (размер),
`docker run --rm credit-scoring-backend whoami` → `appuser`.

### 1.5 Terraform (без применения)

```bash
cd terraform
terraform init -backend=false
terraform fmt -check
terraform validate
```

### 1.6 Kubernetes-манифесты (без кластера)

```bash
kubeconform -strict -summary k8s/
# или: kubectl apply --dry-run=client -f k8s/
```

---

## Часть 2. Развёртывание в Yandex Cloud

### 2.0 Предварительные требования

1. Аккаунт Yandex Cloud с платёжным аккаунтом (грант ~4000 ₽ новым пользователям хватает на демо).
2. Установленные CLI:
   - [yc](https://yandex.cloud/ru/docs/cli/quickstart) — CLI Yandex Cloud
   - **OpenTofu** (`tofu`) вместо Terraform — реестр HashiCorp недоступен из РФ
     (скачать: https://github.com/opentofu/opentofu/releases, положить `tofu.exe` в PATH)
   - `kubectl`, `helm`, `docker`
3. `yc init` — получить OAuth-токен, выбрать облако и каталог (folder).

```bash
export YC_CLOUD_ID=$(yc config get cloud-id)
export YC_FOLDER_ID=$(yc config get folder-id)
export YC_TOKEN=$(yc iam create-token)
```

Зеркало провайдеров (создать файл `tofu.rc` и экспортировать `TF_CLI_CONFIG_FILE`):

```hcl
provider_installation {
  network_mirror {
    url     = "https://terraform-mirror.yandexcloud.net/"
    include = ["*/*"]
  }
  direct {
    exclude = ["*/*"]
  }
}
```

### 2.1 Сервисный аккаунт для Terraform и бакет под state

```bash
# SA для Terraform
yc iam service-account create --name terraform-sa
yc resource-manager folder add-access-binding $YC_FOLDER_ID \
  --role editor --subject serviceAccount:$(yc iam service-account get terraform-sa --format json | jq -r .id)

# Статический ключ (для S3-backend и DVC)
yc iam access-key create --service-account-name terraform-sa \
  --format json > sa-key.json
export YC_SA_ACCESS_KEY=$(jq -r .access_key.key_id sa-key.json)
export YC_SA_SECRET_KEY=$(jq -r .secret sa-key.json)

# Бакет под terraform state (имя должно совпадать с backend.tf)
yc storage bucket create --name mlops-credit-scoring-tfstate
```

### 2.2 Поднять инфраструктуру

```bash
cd terraform
export TF_CLI_CONFIG_FILE=/tmp/tofu.rc   # путь к файлу зеркала из 2.0
tofu init \
  -backend-config="access_key=$YC_SA_ACCESS_KEY" \
  -backend-config="secret_key=$YC_SA_SECRET_KEY"

# Для экономии: GPU-ноды выключены по умолчанию (gpu_node_count=0),
# CPU-ноды: 2 × 4vCPU/8GB (~7-9 тыс. ₽/мес + ~1.5 тыс. ₽/мес за кластер).
tofu plan -var="cloud_id=$YC_CLOUD_ID" -var="folder_id=$YC_FOLDER_ID"
tofu apply -var="cloud_id=$YC_CLOUD_ID" -var="folder_id=$YC_FOLDER_ID"

# Доступ к кластеру
yc managed-kubernetes cluster get-credentials credit-scoring-k8s --external
kubectl get nodes
```

### 2.3 Container Registry и образы

```bash
yc container registry create --name mlops
REGISTRY_ID=$(yc container registry get mlops --format json | jq -r .id)

# Авторизация docker в реестре
yc container registry configure-docker

# Сборка и пуш (на машине с Docker)
docker build -f docker/backend.Dockerfile -t cr.yandex/$REGISTRY_ID/credit-scoring-backend:v1 .
docker build -f docker/frontend.Dockerfile -t cr.yandex/$REGISTRY_ID/credit-scoring-frontend:v1 .
docker push cr.yandex/$REGISTRY_ID/credit-scoring-backend:v1
docker push cr.yandex/$REGISTRY_ID/credit-scoring-frontend:v1
```

### 2.4 Деплой приложения

```bash
# Подставить ID реестра в манифесты
sed -i "s|<registry-id>|$REGISTRY_ID|g" k8s/deployment-backend.yaml k8s/deployment-frontend.yaml

# Секреты: реальные ключи Object Storage (из sa-key.json)
kubectl create namespace credit-scoring
kubectl -n credit-scoring create secret generic credit-scoring-secrets \
  --from-literal=AWS_ACCESS_KEY_ID=$YC_SA_ACCESS_KEY \
  --from-literal=AWS_SECRET_ACCESS_KEY=$YC_SA_SECRET_KEY

kubectl apply -f k8s/
kubectl -n credit-scoring get pods -w   # ждём Running
```

### 2.5 Ingress и мониторинг-стек

```bash
# ingress-nginx
helm repo add ingress-nginx https://kubernetes.github.io/ingress-nginx
helm install ingress-nginx ingress-nginx/ingress-nginx -n ingress-nginx --create-namespace

# kube-prometheus-stack (Prometheus + Grafana + Alertmanager)
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm install monitoring prometheus-community/kube-prometheus-stack -n monitoring --create-namespace

# Loki
helm repo add grafana https://grafana.github.io/helm-charts
helm install loki grafana/loki-stack -n monitoring -f monitoring/loki/loki-values.yaml

# Наши правила алертов и дашборд
kubectl apply -f monitoring/prometheus/rules/ -n monitoring
kubectl create configmap ml-dashboard -n monitoring \
  --from-file=monitoring/grafana/dashboards/ml-service-dashboard.json

# Внешний IP
kubectl -n ingress-nginx get svc ingress-nginx-controller
```

Grafana: `kubectl -n monitoring port-forward svc/monitoring-grafana 3000:80`
(admin / prom-operator). Импортировать `monitoring/grafana/dashboards/ml-service-dashboard.json`.

### 2.6 Проверка в облаке

```bash
EXTERNAL_IP=$(kubectl -n ingress-nginx get svc ingress-nginx-controller \
  -o jsonpath='{.status.loadBalancer.ingress[0].ip}')

curl http://$EXTERNAL_IP/api/health
curl -X POST http://$EXTERNAL_IP/api/predict \
  -H "Content-Type: application/json" -H "X-Client-Id: cloud-test" \
  -d @tests/fixtures/sample_application.json
```

Нагрузочный тест против живого сервиса и наблюдение за HPA:

```bash
kubectl -n credit-scoring get hpa -w &
for i in $(seq 1 500); do curl -s -X POST http://$EXTERNAL_IP/api/predict \
  -H "Content-Type: application/json" -d @tests/fixtures/sample_application.json > /dev/null; done
# replicas должны вырасти 2 -> 3+
```

### 2.7 CI/CD через GitHub Actions

Секреты репозитория (Settings → Secrets and variables → Actions):

| Секрет | Значение |
|--------|----------|
| `YC_REGISTRY_ID` | ID реестра из 2.3 |
| `YC_SA_JSON_KEY` | `yc iam key create --service-account-name terraform-sa --output key.json` |
| `YC_KUBECONFIG_STAGING` / `YC_KUBECONFIG_PROD` | `kubectl config view --minify --flatten` |
| `DVC_REMOTE_URL`, `DVC_ACCESS_KEY`, `DVC_SECRET_KEY` | бакет и ключи из 2.1 |
| `STAGING_URL`, `PROD_URL` | `http://<EXTERNAL_IP>` |

Дальше: push в `main` → деплой в staging; тег `v1.0.0` → деплой в production.

### 2.8 Airflow (опционально)

```bash
helm repo add apache-airflow https://airflow.apache.org
helm install airflow apache-airflow/airflow -n airflow --create-namespace
kubectl -n airflow create configmap dags --from-file=airflow/dags/retraining_dag.py
# UI: kubectl -n airflow port-forward svc/airflow-webserver 8080:8080
```

### 2.9 Удаление (чтобы не тратить деньги)

```bash
cd terraform
TF_CLI_CONFIG_FILE=/tmp/tofu.rc tofu destroy \
  -var="cloud_id=$YC_CLOUD_ID" -var="folder_id=$YC_FOLDER_ID"
```

## Ориентировочная стоимость демо (ru-central1)

| Ресурс | Конфигурация | ~₽/мес |
|--------|--------------|--------|
| Managed K8s | 1 мастер zonal | ~1 500 |
| Node group | 2 × 4vCPU/8GB | ~8 000 |
| Object Storage | < 1 GB | ~30 |
| Load Balancer | 1 шт | ~1 200 |
| **Итого** | | **~11 000** |

Для экономии инфраструктуру достаточно поднять на 1–2 дня (~400–800 ₽) и удалить.
