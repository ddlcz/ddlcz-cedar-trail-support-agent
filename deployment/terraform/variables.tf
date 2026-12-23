variable "project_id" {
  description = "Google Cloud project ID where resources are provisioned."
  type        = string
}

variable "region" {
  description = "Google Cloud region for Artifact Registry and Cloud Run."
  type        = string
  default     = "us-central1"
}

variable "vertex_location" {
  description = "Vertex AI model location (use 'global' for Gemini 3 models)."
  type        = string
  default     = "us-central1"
}

variable "service_name" {
  description = "Base name for the Cloud Run service, Artifact Registry repo, and service account."
  type        = string
  default     = "cedar-trail-support"
}

variable "container_image" {
  description = "Full container image URI to deploy to Cloud Run."
  type        = string
}

variable "model_fast" {
  description = "Fast Gemini model ID for routing, FAQ lookup, and history compaction."
  type        = string
  default     = "gemini-2.5-flash"
}

variable "model_reasoning" {
  description = "Reasoning Gemini model ID for refund eligibility and escalations."
  type        = string
  default     = "gemini-2.5-pro"
}

variable "session_backend" {
  description = "ADK session backend: 'database' or 'vertex'."
  type        = string
  default     = "database"
}

variable "memory_backend" {
  description = "ADK memory backend: 'in_memory' or 'vertex_memory_bank'."
  type        = string
  default     = "in_memory"
}

variable "vertex_agent_engine_id" {
  description = "Optional Vertex AI Agent Engine numeric ID for managed sessions and Memory Bank."
  type        = string
  default     = ""
}

variable "pii_redaction_mode" {
  description = "PII redaction backend: 'dlp' (Sensitive Data Protection) or 'local'."
  type        = string
  default     = "dlp"
}

variable "refund_approval_threshold_usd" {
  description = "Refunds strictly above this USD amount pause for human confirmation."
  type        = number
  default     = 50
}

variable "model_armor_prompt_template" {
  description = "Optional Model Armor template resource name for screening user prompts."
  type        = string
  default     = ""
}

variable "model_armor_response_template" {
  description = "Optional Model Armor template resource name for screening model responses."
  type        = string
  default     = ""
}

variable "mount_api_key_secret" {
  description = "Set true only when authenticating via Secret Manager API key instead of Vertex AI ADC."
  type        = bool
  default     = false
}

variable "labels" {
  description = "Resource labels applied to provisioned Google Cloud infrastructure."
  type        = map(string)
  default = {
    app         = "cedar-trail-support"
    environment = "sandbox"
    managed_by  = "terraform"
  }
}
