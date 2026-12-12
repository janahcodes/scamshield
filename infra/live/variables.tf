variable "region" {
  type    = string
  default = "us-east-2"
}

variable "image_tag" {
  description = "Image tag to deploy (the git commit SHA in CI)."
  type        = string
  default     = "latest"
}

variable "alert_email" {
  description = "Where alarms and budget warnings are emailed. Confirm the subscription email AWS sends."
  type        = string
}

variable "monthly_budget_usd" {
  # A full month always-on is about $125 (~$4/day). $60 covers the demo
  # window; the forecast alert fires early as a reminder to tear it down after.
  description = "Monthly budget for alert emails (50%, 80%, forecast over 100%)"
  type        = number
  default     = 60
}

variable "certificate_arn" {
  description = "Optional ACM certificate for HTTPS on the load balancer. Empty = HTTP only."
  type        = string
  default     = ""
}

variable "public_url" {
  description = "Address encoded in the QR code on the wall page. Empty = the load balancer's address."
  type        = string
  default     = ""
}

variable "ai_provider" {
  description = "bedrock | anthropic | none"
  type        = string
  default     = "bedrock"
}

variable "ai_model" {
  type    = string
  default = "anthropic.claude-opus-5-5"
}

variable "ai_price_in_per_mtok" {
  description = "USD per million input tokens, for the cost metric. Check the Bedrock price list."
  type        = number
  default     = 4
}

variable "ai_price_out_per_mtok" {
  type    = number
  default = 20
}

variable "sandbox_min_tasks" {
  # 1: a browser is always warm; a check starts in about a second (~$36/month).
  # 0: no browser runs while idle. The API starts one as soon as a link
  #    arrives, so the first check after a quiet spell waits for a cold start
  #    (about a minute while Fargate pulls the image), then everything is
  #    normal until 15 idle minutes pass again.
  description = "Sandbox tasks kept running when idle (0 or 1)"
  type        = number
  default     = 1
  validation {
    condition     = contains([0, 1], var.sandbox_min_tasks)
    error_message = "sandbox_min_tasks must be 0 (scale to zero) or 1 (always warm)."
  }
}

variable "sandbox_max_tasks" {
  type    = number
  default = 10
}

variable "sandbox_backlog_per_task" {
  description = "Autoscaling target: links waiting per running sandbox task."
  type        = number
  default     = 3
}
