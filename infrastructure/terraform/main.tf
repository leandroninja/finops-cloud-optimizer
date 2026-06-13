terraform {
  required_version = ">= 1.5"
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = "~> 3.90" }
    aws     = { source = "hashicorp/aws",     version = "~> 5.40" }
  }
  backend "azurerm" {
    resource_group_name  = "rg-finops-tfstate"
    storage_account_name = "stfinopstfstate"
    container_name       = "tfstate"
    key                  = "finops-optimizer.tfstate"
    use_azuread_auth     = true
  }
}

provider "azurerm" {
  features {}
  subscription_id = var.azure_subscription_id
}

provider "aws" {
  region = var.aws_region
}

locals {
  common_tags = {
    Project     = "finops-cloud-optimizer"
    Environment = var.environment
    ManagedBy   = "terraform"
  }
}

# ── Azure Resource Group ──────────────────────────────────────────────────────
resource "azurerm_resource_group" "finops" {
  name     = "rg-finops-${var.environment}"
  location = var.azure_location
  tags     = local.common_tags
}

# ── Azure Container App (FastAPI) ─────────────────────────────────────────────
resource "azurerm_log_analytics_workspace" "finops" {
  name                = "law-finops-${var.environment}"
  resource_group_name = azurerm_resource_group.finops.name
  location            = azurerm_resource_group.finops.location
  sku                 = "PerGB2018"
  retention_in_days   = 30
  tags                = local.common_tags
}

resource "azurerm_container_app_environment" "finops" {
  name                       = "cae-finops-${var.environment}"
  resource_group_name        = azurerm_resource_group.finops.name
  location                   = azurerm_resource_group.finops.location
  log_analytics_workspace_id = azurerm_log_analytics_workspace.finops.id
  tags                       = local.common_tags
}

resource "azurerm_container_app" "api" {
  name                         = "ca-finops-api-${var.environment}"
  container_app_environment_id = azurerm_container_app_environment.finops.id
  resource_group_name          = azurerm_resource_group.finops.name
  revision_mode                = "Single"
  tags                         = local.common_tags

  ingress {
    external_enabled = true
    target_port      = 8000
    traffic_weight {
      percentage      = 100
      latest_revision = true
    }
  }

  template {
    min_replicas = 1
    max_replicas = 5

    container {
      name   = "finops-api"
      image  = "${var.container_registry}/finops-api:${var.image_tag}"
      cpu    = 0.5
      memory = "1Gi"

      env {
        name  = "ENV"
        value = var.environment
      }
      env {
        name        = "AZURE_SUBSCRIPTION_ID"
        secret_name = "azure-subscription-id"
      }
    }
  }

  secret {
    name  = "azure-subscription-id"
    value = var.azure_subscription_id
  }
}

# ── Azure Database (PostgreSQL Flexible) ──────────────────────────────────────
resource "azurerm_postgresql_flexible_server" "finops" {
  name                   = "psql-finops-${var.environment}"
  resource_group_name    = azurerm_resource_group.finops.name
  location               = azurerm_resource_group.finops.location
  version                = "15"
  administrator_login    = "finopsadmin"
  administrator_password = var.db_password
  storage_mb             = 32768
  sku_name               = "B_Standard_B1ms"
  backup_retention_days  = 7
  tags                   = local.common_tags

  lifecycle { ignore_changes = [zone, high_availability] }
}

resource "azurerm_postgresql_flexible_server_database" "finops" {
  name      = "finops"
  server_id = azurerm_postgresql_flexible_server.finops.id
  collation = "en_US.utf8"
  charset   = "utf8"
}

# ── Azure Key Vault ───────────────────────────────────────────────────────────
data "azurerm_client_config" "current" {}

resource "azurerm_key_vault" "finops" {
  name                        = "kv-finops-${var.environment}"
  resource_group_name         = azurerm_resource_group.finops.name
  location                    = azurerm_resource_group.finops.location
  tenant_id                   = data.azurerm_client_config.current.tenant_id
  sku_name                    = "standard"
  purge_protection_enabled    = var.environment == "prod"
  soft_delete_retention_days  = 7
  enable_rbac_authorization   = true
  tags                        = local.common_tags
}

# ── AWS S3 Bucket (cost report archive) ──────────────────────────────────────
resource "aws_s3_bucket" "finops_reports" {
  bucket = "finops-reports-${var.environment}-${data.aws_caller_identity.current.account_id}"
  tags   = local.common_tags
}

data "aws_caller_identity" "current" {}

resource "aws_s3_bucket_versioning" "finops_reports" {
  bucket = aws_s3_bucket.finops_reports.id
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "finops_reports" {
  bucket = aws_s3_bucket.finops_reports.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "finops_reports" {
  bucket                  = aws_s3_bucket.finops_reports.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "finops_reports" {
  bucket = aws_s3_bucket.finops_reports.id
  rule {
    id     = "archive-old-reports"
    status = "Enabled"
    filter { prefix = "reports/" }
    transition {
      days          = 90
      storage_class = "STANDARD_IA"
    }
    transition {
      days          = 365
      storage_class = "GLACIER"
    }
    expiration { days = 2555 }
  }
}
