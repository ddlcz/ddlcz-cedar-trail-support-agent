locals {
  runtime_roles = toset([
    "roles/aiplatform.user",
    "roles/cloudtrace.agent",
    "roles/dlp.user",
    "roles/logging.logWriter",
    "roles/modelarmor.user",
    "roles/monitoring.metricWriter",
    "roles/telemetry.writer",
  ])
}

resource "google_artifact_registry_repository" "agent" {
  location      = var.region
  repository_id = var.service_name
  description   = "Container images for the Cedar Trail synthetic customer service agent."
  format        = "DOCKER"
  labels        = var.labels

  depends_on = [google_project_service.required]
}

resource "google_service_account" "runtime" {
  account_id   = "${var.service_name}-sa"
  display_name = "Cedar Trail Support Agent Runtime"
  description  = "Least-privilege runtime identity for the Cedar Trail ADK Cloud Run service."

  depends_on = [google_project_service.required]
}

resource "google_project_iam_member" "runtime" {
  for_each = local.runtime_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.runtime.email}"
}

# Secret container only; populate versions out-of-band via `gcloud secrets versions add`.
resource "google_secret_manager_secret" "genai_api_key" {
  secret_id = "${var.service_name}-genai-api-key"
  labels    = var.labels

  replication {
    auto {}
  }

  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret_iam_member" "runtime_secret_access" {
  secret_id = google_secret_manager_secret.genai_api_key.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_cloud_run_v2_service" "agent" {
  name                = var.service_name
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = false
  labels              = var.labels

  template {
    service_account = google_service_account.runtime.email

    scaling {
      min_instance_count = 0
      max_instance_count = 3
    }

    containers {
      image = var.container_image

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "1Gi"
        }
      }

      env {
        name  = "GOOGLE_GENAI_USE_ENTERPRISE"
        value = var.mount_api_key_secret ? "FALSE" : "TRUE"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.vertex_location
      }
      env {
        name  = "MODEL_FAST"
        value = var.model_fast
      }
      env {
        name  = "MODEL_REASONING"
        value = var.model_reasoning
      }
      env {
        name  = "SECRET_PROVIDER"
        value = "secret_manager"
      }
      env {
        name  = "SESSION_BACKEND"
        value = var.session_backend
      }
      env {
        name  = "MEMORY_BACKEND"
        value = var.memory_backend
      }
      env {
        name  = "VERTEX_AGENT_ENGINE_ID"
        value = var.vertex_agent_engine_id
      }
      env {
        name  = "PII_REDACTION_MODE"
        value = var.pii_redaction_mode
      }
      env {
        name  = "REFUND_APPROVAL_THRESHOLD_USD"
        value = tostring(var.refund_approval_threshold_usd)
      }
      env {
        name  = "MODEL_ARMOR_PROMPT_TEMPLATE"
        value = var.model_armor_prompt_template
      }
      env {
        name  = "MODEL_ARMOR_RESPONSE_TEMPLATE"
        value = var.model_armor_response_template
      }
      env {
        name  = "OTEL_TO_CLOUD"
        value = "true"
      }
      env {
        name  = "SERVE_WEB_UI"
        value = "false"
      }

      dynamic "env" {
        for_each = var.mount_api_key_secret ? [1] : []
        content {
          name = "GOOGLE_API_KEY"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.genai_api_key.secret_id
              version = "latest"
            }
          }
        }
      }

      startup_probe {
        http_get {
          path = "/healthz"
        }
        initial_delay_seconds = 5
        period_seconds        = 10
        failure_threshold     = 6
      }
    }
  }

  depends_on = [
    google_project_service.required,
    google_project_iam_member.runtime,
    google_secret_manager_secret_iam_member.runtime_secret_access,
  ]
}
