variable "cloud_id" {
  description = "Yandex Cloud ID"
  type        = string
}

variable "folder_id" {
  description = "Yandex Cloud folder ID"
  type        = string
}

variable "zone" {
  description = "Зона доступности по умолчанию"
  type        = string
  default     = "ru-central1-a"
}

variable "environment" {
  description = "Окружение: staging | production"
  type        = string
  default     = "production"
}

variable "cluster_name" {
  description = "Имя кластера Managed Kubernetes"
  type        = string
  default     = "credit-scoring-k8s"
}

variable "k8s_version" {
  description = "Версия Kubernetes (см. yc managed-kubernetes list-versions)"
  type        = string
  default     = "1.32"
}

variable "cpu_node_count" {
  description = "Количество CPU-нод"
  type        = number
  default     = 2
}

variable "gpu_node_count" {
  description = "Количество GPU-нод (0 — не создавать)"
  type        = number
  default     = 0
}

variable "model_bucket_name" {
  description = "Бакет Object Storage для моделей и DVC-артефактов"
  type        = string
  default     = "mlops-credit-scoring-artifacts"
}

variable "ssh_public_key" {
  description = "Публичный SSH-ключ для нод кластера"
  type        = string
  default     = ""
}
