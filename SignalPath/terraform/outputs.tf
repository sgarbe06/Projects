output "function_url" {
  description = "IAM-authenticated Function URL for the agent."
  value       = aws_lambda_function_url.agent.function_url
}

output "lambda_function_name" {
  description = "Lambda function name."
  value       = aws_lambda_function.agent.function_name
}
