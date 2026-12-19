variable "cluster_name" { type = string }
variable "k8s_version" { type = string }
variable "folder_id" { type = string }
variable "zone" { type = string }
variable "network_id" { type = string }
variable "subnet_id" { type = string }
variable "node_security_group_id" { type = string }
variable "cpu_node_count" { type = number }
variable "gpu_node_count" { type = number }
variable "ssh_public_key" {
  type    = string
  default = ""
}

# --- Сервисные аккаунты: один для кластера, один для нод ---
resource "yandex_iam_service_account" "k8s_master_sa" {
  name = "${var.cluster_name}-master-sa"
}

resource "yandex_iam_service_account" "k8s_node_sa" {
  name = "${var.cluster_name}-node-sa"
}

resource "yandex_resourcemanager_folder_iam_member" "master_roles" {
  for_each  = toset(["k8s.clusters.agent", "vpc.publicAdmin", "load-balancer.admin"])
  folder_id = var.folder_id
  role      = each.value
  member    = "serviceAccount:${yandex_iam_service_account.k8s_master_sa.id}"
}

resource "yandex_resourcemanager_folder_iam_member" "node_roles" {
  for_each  = toset(["container-registry.images.puller", "monitoring.editor"])
  folder_id = var.folder_id
  role      = each.value
  member    = "serviceAccount:${yandex_iam_service_account.k8s_node_sa.id}"
}

# --- Кластер Managed Kubernetes ---
resource "yandex_kubernetes_cluster" "main" {
  name       = var.cluster_name
  network_id = var.network_id

  master {
    version   = var.k8s_version
    public_ip = true

    zonal {
      zone      = var.zone
      subnet_id = var.subnet_id
    }

    # Security: журналирование событий control plane
    master_logging {
      enabled                    = true
      audit_enabled              = true
      kube_apiserver_enabled     = true
      cluster_autoscaler_enabled = true
      events_enabled             = true
    }

    maintenance_policy {
      auto_upgrade = true
      maintenance_window {
        day        = "sunday"
        start_time = "02:00"
        duration   = "3h"
      }
    }
  }

  service_account_id      = yandex_iam_service_account.k8s_master_sa.id
  node_service_account_id = yandex_iam_service_account.k8s_node_sa.id

  release_channel = "REGULAR"

  network_policy_provider = "CALICO" # сетевые политики (см. k8s/networkpolicy.yaml)

  kms_provider {
    key_id = yandex_kms_symmetric_key.k8s_secrets.id # шифрование Secrets в etcd
  }
}

resource "yandex_kms_symmetric_key" "k8s_secrets" {
  name              = "${var.cluster_name}-secrets-key"
  default_algorithm = "AES_256"
}

# --- Node group: CPU (инференс ONNX-модели) ---
resource "yandex_kubernetes_node_group" "cpu" {
  cluster_id = yandex_kubernetes_cluster.main.id
  name       = "${var.cluster_name}-cpu-ng"
  version    = var.k8s_version

  instance_template {
    platform_id = "standard-v3"

    resources {
      memory = 4
      cores  = 2
    }

    boot_disk {
      type = "network-ssd"
      size = 64
    }

    network_interface {
      nat                = false # исходящий доступ через NAT-шлюз, без публичных IP
      subnet_ids         = [var.subnet_id]
      security_group_ids = [var.node_security_group_id]
    }

    metadata = {
      ssh-keys = var.ssh_public_key != "" ? "ubuntu:${var.ssh_public_key}" : null
    }
  }

  scale_policy {
    auto_scale {
      min     = var.cpu_node_count
      max     = var.cpu_node_count * 3
      initial = var.cpu_node_count
    }
  }

  allocation_policy {
    location {
      zone = var.zone
    }
  }

  deploy_policy {
    max_unavailable = 1
    max_expansion   = 1
  }
}

# --- Node group: GPU (опционально, для тяжёлого инференса / переобучения) ---
resource "yandex_kubernetes_node_group" "gpu" {
  count      = var.gpu_node_count > 0 ? 1 : 0
  cluster_id = yandex_kubernetes_cluster.main.id
  name       = "${var.cluster_name}-gpu-ng"
  version    = var.k8s_version

  instance_template {
    platform_id = "gpu-standard-v3"

    resources {
      memory = 48
      cores  = 8
      gpus   = 1
    }

    boot_disk {
      type = "network-ssd"
      size = 128
    }

    network_interface {
      nat                = false
      subnet_ids         = [var.subnet_id]
      security_group_ids = [var.node_security_group_id]
    }
  }

  scale_policy {
    fixed_scale { size = var.gpu_node_count }
  }

  allocation_policy {
    location {
      zone = var.zone
    }
  }

  node_taints = ["nvidia.com/gpu=true:NoSchedule"]

  node_labels = {
    workload = "gpu"
  }
}

output "cluster_id" { value = yandex_kubernetes_cluster.main.id }
output "cluster_endpoint" { value = yandex_kubernetes_cluster.main.master[0].external_v4_endpoint }
