variable "region" {
  description = "AWS region containing the Lambda function and Bedrock model."
  type        = string
}

variable "project_name" {
  description = "Name for the SignalPath Lambda function and related resources."
  type        = string
  default     = "signalpath-agent"

  validation {
    condition     = can(regex("^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$", var.project_name))
    error_message = "project_name must be a valid Lambda function name."
  }
}

variable "allowed_function_prefix" {
  description = "Required prefix for Lambda function names the agent may inspect."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$", var.allowed_function_prefix))
    error_message = "allowed_function_prefix must start with a letter or number and contain only letters, numbers, underscores, or hyphens."
  }
}

variable "bedrock_model_id" {
  description = "Foundation model ID available in the selected region."
  type        = string
  default     = "amazon.nova-micro-v1:0"

  validation {
    condition     = can(regex("^[A-Za-z0-9._:-]+$", var.bedrock_model_id))
    error_message = "bedrock_model_id must be a foundation model ID without ARN or wildcard characters."
  }
}
