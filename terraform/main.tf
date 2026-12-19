provider "yandex" {
  cloud_id  = var.cloud_id
  folder_id = var.folder_id
  zone      = var.zone
}

module "vpc" {
  source       = "./modules/vpc"
  cluster_name = var.cluster_name
  zone         = var.zone
}

module "storage" {
  source      = "./modules/storage"
  bucket_name = var.model_bucket_name
  environment = var.environment
  folder_id   = var.folder_id
}

module "kubernetes" {
  source = "./modules/kubernetes"

  cluster_name           = var.cluster_name
  k8s_version            = var.k8s_version
  folder_id              = var.folder_id
  zone                   = var.zone
  network_id             = module.vpc.network_id
  subnet_id              = module.vpc.subnet_id
  node_security_group_id = module.vpc.node_security_group_id
  cpu_node_count         = var.cpu_node_count
  gpu_node_count         = var.gpu_node_count
  ssh_public_key         = var.ssh_public_key
}

module "monitoring" {
  source = "./modules/monitoring"

  cluster_name = var.cluster_name
  environment  = var.environment
  folder_id    = var.folder_id
}
