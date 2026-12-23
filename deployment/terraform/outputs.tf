output "service_url" {
  description = "HTTPS URL of the deployed Cloud Run service (requires IAM auth by default)."
  value       = google_cloud_run_v2_service.agent.uri
}

output "service_account_email" {
  description = "Least-privilege runtime service account email."
  value       = google_service_account.runtime.email
}

output "artifact_registry_repository" {
  description = "Artifact Registry repository URI prefix for pushing container images."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.agent.repository_id}"
}

output "genai_api_key_secret_name" {
  description = "Secret Manager resource name for optional API-key authentication."
  value       = google_secret_manager_secret.genai_api_key.name
}
