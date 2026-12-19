variable "cluster_name" { type = string }
variable "environment" { type = string }
variable "folder_id" { type = string }

# Сервисный аккаунт для записи метрик/логов в Yandex Monitoring / Logging
resource "yandex_iam_service_account" "monitoring_sa" {
  name = "${var.cluster_name}-monitoring-sa"
}

resource "yandex_resourcemanager_folder_iam_member" "monitoring_writer" {
  for_each  = toset(["monitoring.editor", "logging.writer"])
  folder_id = data.yandex_resourcemanager_folder.current.id
  role      = each.value
  member    = "serviceAccount:${yandex_iam_service_account.monitoring_sa.id}"
}

data "yandex_resourcemanager_folder" "current" {
  folder_id = var.folder_id
}

# ПРИМЕЧАНИЕ: yandex_logging_group убран — Cloud Logging API возвращает
# Unavailable для новых каталогов; централизованные логи собирает Loki
# (monitoring/loki/loki-values.yaml, ставится helm'ом в кластер).

# Алерт-политика верхнего уровня (детальные алерты — в Prometheus Alertmanager,
# см. monitoring/prometheus/rules/alerts.yml)
resource "yandex_monitoring_dashboard" "overview" {
  name        = "${var.cluster_name}-${var.environment}-overview"
  description = "Обзорный дашборд кластера кредитного скоринга"
  # Тело дашборда формируется через консоль / API; Grafana-дашборды лежат в monitoring/grafana/
}
