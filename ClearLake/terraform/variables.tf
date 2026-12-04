variable "region" {
  description = "AWS region for the pipeline."
  type        = string
  default     = "us-east-1"
}

variable "project_name" {
  description = "Lowercase name prefix used for AWS resources."
  type        = string
  default     = "clearlake"

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,20}$", var.project_name))
    error_message = "project_name must be 2-21 lowercase letters, numbers, or hyphens and start with a letter or number."
  }
}

variable "max_input_bytes" {
  description = "Maximum CSV size accepted by the Lambda function."
  type        = number
  default     = 5242880

  validation {
    condition     = var.max_input_bytes > 0 && var.max_input_bytes <= 5242880
    error_message = "max_input_bytes must be between 1 byte and 5 MiB."
  }
}
