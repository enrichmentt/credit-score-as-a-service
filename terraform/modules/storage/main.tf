variable "bucket_name" { type = string }
variable "environment" { type = string }
variable "folder_id" { type = string }

# Сервисный аккаунт для доступа к Object Storage (DVC remote, артефакты моделей)
resource "yandex_iam_service_account" "storage_sa" {
  name = "mlops-storage-sa-${var.environment}"
}

resource "yandex_resourcemanager_folder_iam_member" "storage_editor" {
  folder_id = data.yandex_resourcemanager_folder.current.id
  # storage.admin: конфигурация бакета (versioning/encryption) через S3 API
  # требует admin, editor даёт только операции с объектами
  role   = "storage.admin"
  member = "serviceAccount:${yandex_iam_service_account.storage_sa.id}"
}

data "yandex_resourcemanager_folder" "current" {
  folder_id = var.folder_id
}

resource "yandex_iam_service_account_static_access_key" "storage_key" {
  service_account_id = yandex_iam_service_account.storage_sa.id
  description        = "Static key for DVC remote / model artifacts"
}

# KMS-ключ для шифрования бакета
resource "yandex_kms_symmetric_key" "storage_key" {
  name              = "${var.bucket_name}-sse-key"
  default_algorithm = "AES_256"
}

resource "yandex_storage_bucket" "artifacts" {
  bucket     = var.bucket_name
  access_key = yandex_iam_service_account_static_access_key.storage_key.access_key
  secret_key = yandex_iam_service_account_static_access_key.storage_key.secret_key

  # Ждём, пока роль storage.editor разойдётся по IAM,
  # иначе versioning/encryption падают с AccessDenied
  depends_on = [yandex_resourcemanager_folder_iam_member.storage_editor]

  # Версионирование: старые версии моделей не теряются
  versioning {
    enabled = true
  }

  # Шифрование на стороне сервера (SSE-KMS)
  server_side_encryption_configuration {
    rule {
      apply_server_side_encryption_by_default {
        kms_master_key_id = yandex_kms_symmetric_key.storage_key.id
        sse_algorithm     = "aws:kms"
      }
    }
  }
}

output "bucket_name" { value = yandex_storage_bucket.artifacts.bucket }
output "access_key" {
  value     = yandex_iam_service_account_static_access_key.storage_key.access_key
  sensitive = true
}
output "secret_key" {
  value     = yandex_iam_service_account_static_access_key.storage_key.secret_key
  sensitive = true
}
