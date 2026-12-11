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
  type    = number
  default = 10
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

variable "sandbox_max_tasks" {
  type    = number
  default = 10
}

variable "sandbox_backlog_per_task" {
  description = "Autoscaling target: links waiting per running sandbox task."
  type        = number
  default     = 3
}
