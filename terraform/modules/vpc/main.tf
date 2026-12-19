variable "cluster_name" { type = string }
variable "zone" { type = string }

resource "yandex_vpc_network" "k8s_network" {
  name        = "${var.cluster_name}-network"
  description = "Сеть для кластера кредитного скоринга"
}

resource "yandex_vpc_subnet" "k8s_subnet" {
  name           = "${var.cluster_name}-subnet"
  zone           = var.zone
  network_id     = yandex_vpc_network.k8s_network.id
  v4_cidr_blocks = ["10.10.0.0/16"]
  route_table_id = yandex_vpc_route_table.nat_route.id
}

# NAT-шлюз: ноды кластера без публичных IP получают исходящий доступ
resource "yandex_vpc_gateway" "nat" {
  name = "${var.cluster_name}-nat"
  shared_egress_gateway {}
}

resource "yandex_vpc_route_table" "nat_route" {
  name       = "${var.cluster_name}-routes"
  network_id = yandex_vpc_network.k8s_network.id

  static_route {
    destination_prefix = "0.0.0.0/0"
    gateway_id         = yandex_vpc_gateway.nat.id
  }
}

output "network_id" { value = yandex_vpc_network.k8s_network.id }
output "subnet_id" { value = yandex_vpc_subnet.k8s_subnet.id }

# --- Security Group для нод кластера ---
resource "yandex_vpc_security_group" "k8s_nodes" {
  name       = "${var.cluster_name}-nodes-sg"
  network_id = yandex_vpc_network.k8s_network.id

  # Свободное общение внутри группы (поды, kubelet, CNI)
  ingress {
    protocol          = "ANY"
    description       = "Внутренний трафик кластера"
    predefined_target = "self_security_group"
    from_port         = 0
    to_port           = 65535
  }

  # Трафик от мастера к нодам (kubelet, admission-webhooks, probes)
  ingress {
    protocol       = "ANY"
    description    = "Мастер к нодам (kubelet, webhooks)"
    v4_cidr_blocks = ["10.10.0.0/16"]
    from_port      = 0
    to_port        = 65535
  }

  # Подовый и сервисный CIDR кластера
  ingress {
    protocol       = "ANY"
    description    = "Pod и service CIDR кластера"
    v4_cidr_blocks = ["10.112.0.0/16", "10.96.0.0/16"]
    from_port      = 0
    to_port        = 65535
  }

  # NodePort-сервисы (если используются)
  ingress {
    protocol       = "TCP"
    description    = "NodePort range"
    v4_cidr_blocks = ["0.0.0.0/0"]
    from_port      = 30000
    to_port        = 32767
  }

  # Health-checks от балансировщика нагрузки
  ingress {
    protocol          = "TCP"
    description       = "NLB health checks"
    predefined_target = "loadbalancer_healthchecks"
    from_port         = 0
    to_port           = 65535
  }

  # Весь исходящий трафик (NAT-шлюз)
  egress {
    protocol       = "ANY"
    description    = "Исходящий трафик"
    v4_cidr_blocks = ["0.0.0.0/0"]
    from_port      = 0
    to_port        = 65535
  }
}

output "node_security_group_id" { value = yandex_vpc_security_group.k8s_nodes.id }
