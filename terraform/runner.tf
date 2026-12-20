# ---------------------------------------------------------------------------
# ВРЕМЕННО: self-hosted GitHub Actions runner внутри VPC.
# Нужен, пока публичный endpoint API кластера недоступен из интернета —
# деплой идёт на внутренний адрес мастера (10.10.0.18).
# После восстановления внешнего доступа: удалить файл и `tofu apply`.
# ---------------------------------------------------------------------------

resource "yandex_vpc_security_group" "runner" {
  name       = "${var.cluster_name}-runner-sg"
  network_id = module.vpc.network_id

  ingress {
    protocol       = "TCP"
    description    = "SSH (временно, только по ключам)"
    v4_cidr_blocks = ["0.0.0.0/0"]
    port           = 22
  }

  egress {
    protocol       = "ANY"
    description    = "Исходящий трафик (GitHub, registry, API кластера)"
    v4_cidr_blocks = ["0.0.0.0/0"]
    from_port      = 0
    to_port        = 65535
  }
}

data "yandex_compute_image" "ubuntu_2204" {
  family = "ubuntu-2204-lts"
}

resource "yandex_compute_instance" "runner" {
  name        = "${var.cluster_name}-gh-runner"
  platform_id = "standard-v3"
  zone        = var.zone

  resources {
    cores         = 2
    memory        = 2
    core_fraction = 20
  }

  boot_disk {
    initialize_params {
      image_id = data.yandex_compute_image.ubuntu_2204.id
      # Квота network-hdd зоны почти вся занята нодами кластера (3×30=90 ГБ),
      # остаётся ~10 ГБ — берём минимальный диск
      size = 10
      type = "network-hdd"
    }
  }

  network_interface {
    subnet_id          = module.vpc.subnet_id
    nat                = true
    security_group_ids = [yandex_vpc_security_group.runner.id]
  }

  metadata = {
    ssh-keys  = "ubuntu:ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBYdpDRD39wnqrp2bugfz9npOo0pPeNAoQsi4LCEVhvD enrichment.off@gmail.com"
    user-data = <<-EOF
      #cloud-config
      package_update: true
      packages:
        - curl
        - jq
        - ca-certificates
      runcmd:
        - curl -fsSL -o /usr/local/bin/kubectl "https://dl.k8s.io/release/v1.32.0/bin/linux/amd64/kubectl"
        - chmod +x /usr/local/bin/kubectl
    EOF
  }
}

output "runner_public_ip" {
  value       = yandex_compute_instance.runner.network_interface[0].nat_ip_address
  description = "Публичный IP self-hosted runner (SSH: ubuntu@<ip>)"
}
