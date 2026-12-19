# Remote state в Yandex Object Storage (S3-совместимый backend).
#
# Перед `terraform init` создайте бакет и сервисный аккаунт со статическим ключом:
#   yc storage bucket create --name mlops-tfstate-<suffix>
#   yc iam access-key create --service-account-name terraform-sa
#
# Инициализация:
#   terraform init \
#     -backend-config="access_key=$YC_SA_ACCESS_KEY" \
#     -backend-config="secret_key=$YC_SA_SECRET_KEY"
terraform {
  backend "s3" {
    endpoints = {
      s3 = "https://storage.yandexcloud.net"
    }
    bucket = "mlops-credit-scoring-tfstate-1"
    key    = "prod/terraform.tfstate"
    region = "ru-central1"

    skip_region_validation      = true
    skip_credentials_validation = true
    skip_requesting_account_id  = true
    skip_s3_checksum            = true

    # Блокировка состояния через DynamoDB-совместимый сервис Yandex Cloud
    # (Yandex DocumentDB / YDB lock-таблица настраивается отдельно).
  }
}
