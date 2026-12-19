# Runbook: реагирование на инциденты

Сервис: **Credit Scoring API** (namespace `credit-scoring`).
Канал алертов: Telegram `@mlops-alerts` (Alertmanager). Дашборд: Grafana → *Credit Scoring — ML Service*.

---

## APIDown

**Симптом:** `up{job="credit-scoring-api"} == 0` более 2 минут.

1. Проверить состояние подов:
   ```bash
   kubectl -n credit-scoring get pods -l app=credit-scoring-backend
   kubectl -n credit-scoring describe pod <pod>
   ```
2. Если поды в `CrashLoopBackOff` → смотреть логи: `kubectl -n credit-scoring logs <pod> --previous`.
   Частые причины: не подтянулась модель (`dvc pull` / отсутствует файл `models/model.onnx`),
   неверные Secrets (Object Storage keys).
3. Если поды `Pending` — проверить ресурсы кластера: `kubectl get nodes`, `kubectl describe node`.
4. Быстрый откат на предыдущую версию:
   ```bash
   kubectl -n credit-scoring rollout undo deployment/credit-scoring-backend
   ```
5. Эскалация: если не восстановлено за 15 минут — дежурный ML-инженер + команда платформы.

## HighPredictionLatency

**Симптом:** p95 latency > 250 мс в течение 5 минут.

1. Grafana → панель *Prediction latency* — проверить, все ли поды затронуты.
2. Проверить насыщение CPU подов: `kubectl -n credit-scoring top pods`.
   Если CPU в limits → увеличить `maxReplicas` HPA или limits в `deployment-backend.yaml`.
3. Проверить Redis-кеш: hit-rate в логах; при отключённом Redis нагрузка на инференс выше.
4. Проверить, не включён ли shadow deployment (`SHADOW_MODEL_PATH`) — он удваивает инференс.
5. При росте трафика: убедиться, что HPA масштабирует (`kubectl -n credit-scoring get hpa`).

## HighErrorRate

**Симптом:** доля 5xx > 5%.

1. Логи: `kubectl -n credit-scoring logs -l app=credit-scoring-backend --tail=200 | grep ERROR`
   или Loki: `{namespace="credit-scoring"} |= "ERROR"`.
2. Частые причины: невалидные входные данные от нового клиента (422 маскируются под 500),
   недоступность Object Storage при старте, OOM.
3. При массовых OOM — увеличить memory limits и пересмотреть batch-размер инференса.

## RejectRateAnomaly

**Симптом:** доля отказов > 70% за 30 минут.

1. Это ML-инцидент, а не инфраструктурный. Проверить дрифт: Grafana → *Data drift share*,
   отчёт `reports/drift_report.html`.
2. Сверить распределение входных признаков с эталоном (Evidently):
   ```bash
   python scripts/drift_monitoring.py --current data/production/current.parquet
   ```
3. Если дрифт подтверждён → запустить DAG `credit_scoring_retraining` вручную
   (`airflow dags trigger credit_scoring_retraining`).
4. Если дрифта нет, но отказов много — проверить `DECISION_THRESHOLD` в ConfigMap
   и не изменился ли upstream-источник заявок.

## DataDriftDetected

**Симптом:** `credit_scoring_drift_share > 0.3`.

1. Открыть `reports/drift_report.html` — определить, какие признаки дрифтуют.
2. Проверить performance decay: сравнить `roc_auc_reference` и `roc_auc_current`.
3. Запустить переобучение (DAG) на свежих данных; модель пройдёт canary-выкат автоматически.
4. После выката — следить за панелью *Approve/reject rate* 24 часа.

## PodCrashLooping

1. `kubectl -n credit-scoring logs <pod> --previous` — причина последнего падения.
2. Проверить последние деплои: `kubectl -n credit-scoring rollout history deployment/credit-scoring-backend`.
3. Откат: `rollout undo`, затем разбор в staging.

## NodeHighMemory

1. `kubectl top nodes` — найти ноду; `kubectl describe node <node>` — какие поды едят память.
2. Проверить утечки (рост RSS без нагрузки) — при подтверждении рестарт пода и баг-репорт.
3. Добавить ноды через Terraform: `cpu_node_count` → `terraform apply`.
