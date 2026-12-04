output "input_bucket" {
  description = "Private S3 bucket for incoming CSV files."
  value       = aws_s3_bucket.input.id
}

output "output_bucket" {
  description = "Private S3 bucket for processed and quarantine reports."
  value       = aws_s3_bucket.output.id
}

output "failure_queue_url" {
  description = "SQS dead-letter queue for Lambda processing failures."
  value       = aws_sqs_queue.failure.url
}
