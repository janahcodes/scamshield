variable "subscription_id" {
  description = "Azure subscription to deploy into (az account show --query id -o tsv)."
  type        = string
}

variable "location" {
  description = "Azure region. Student subscriptions allow only some regions; deploy.sh picks one that works."
  type        = string
  default     = "eastus2"
}

variable "sandbox_own_environment" {
  description = "Run the sandbox in its own Container Apps environment (and resource group in sandbox_location). Free and trial subscriptions allow only one environment, so this is off by default."
  type        = bool
  default     = false
}

variable "sandbox_location" {
  description = "Region for the sandbox's own environment when sandbox_own_environment is true."
  type        = string
  default     = "eastus"
}

variable "alert_email" {
  description = "Where alerts and budget warnings are emailed."
  type        = string
}

variable "image_tag" {
  description = "Image tag to run (deploy.sh sets it). Must exist in the registry."
  type        = string
  validation {
    condition     = length(var.image_tag) > 0
    error_message = "image_tag must not be empty: use terraform output image_tag."
  }
}

variable "sandbox_min_replicas" {
  # 0: no browser runs while idle; KEDA starts one when a link is queued
  #    (first check after a quiet spell waits ~30-60 s). 1: always warm.
  type    = number
  default = 0
  validation {
    condition     = contains([0, 1], var.sandbox_min_replicas)
    error_message = "sandbox_min_replicas must be 0 or 1."
  }
}

variable "sandbox_max_replicas" {
  type    = number
  default = 10
}

variable "sandbox_backlog_per_replica" {
  description = "KEDA target: links waiting per running sandbox replica."
  type        = number
  default     = 3
}

variable "ai_provider" {
  description = "none (rules-only wording) | anthropic (needs anthropic_api_key)"
  type        = string
  default     = "none"
}

variable "anthropic_api_key" {
  type      = string
  default   = ""
  sensitive = true
}

variable "monthly_budget_usd" {
  type    = number
  default = 30
}

variable "enable_budget" {
  description = "Some student subscriptions don't support Cost Management budgets; set false if the apply fails on it."
  type        = bool
  default     = true
}

variable "keep_days" {
  type    = number
  default = 7
}
