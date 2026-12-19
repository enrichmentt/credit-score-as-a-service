output "cluster_id" {
  description = "ID кластера Managed Kubernetes"
  value       = module.kubernetes.cluster_id
}

output "cluster_endpoint" {
  description = "Внешний endpoint Kubernetes API"
  value       = module.kubernetes.cluster_endpoint
}

output "kubeconfig_command" {
  description = "Команда для получения kubeconfig"
  value       = "yc managed-kubernetes cluster get-credentials ${var.cluster_name} --external"
}

output "model_bucket" {
  description = "Бакет с моделями и DVC-артефактами"
  value       = module.storage.bucket_name
}

output "vpc_network_id" {
  value = module.vpc.network_id
}
