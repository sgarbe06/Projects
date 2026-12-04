# ClearLake: Serverless S3 data-quality pipeline

ClearLake validates CSV files uploaded to a private S3 bucket. An S3 object
event invokes a Python Lambda, which checks a small, explicit schema and writes
a JSON report to a separate private bucket. Valid rows are retained in the
processed report; rejected rows are summarized by line number and reason code.
Failures that cannot be processed are sent to an SQS dead-letter queue.

## Architecture

```text
CSV upload -> private S3 input bucket -> Lambda validator
                                           |-> private S3 output bucket
                                           `-> SQS dead-letter queue on failure
```

The pipeline accepts exactly `record_id,event_date,amount`. Dates must use
`YYYY-MM-DD`; amounts must be finite, non-negative decimals. Duplicate IDs,
invalid values, malformed headers, invalid text encoding, and oversized
objects are handled explicitly. Output keys are deterministic hashes of the
source bucket, object key, and version, so duplicate S3 notifications overwrite
the same reports rather than creating duplicate files.

## Run tests

From the Projects repository root:

```powershell
Set-Location .\ClearLake
python -m unittest discover -s tests -v
```

Tests use fake S3 clients and run offline without AWS credentials.

## Deploy

Prerequisites: Terraform 1.6+, AWS CLI credentials authorized to create the
resources, and a region configured in your AWS profile.

```powershell
Set-Location .\ClearLake\terraform
terraform init
terraform plan
terraform apply
terraform output input_bucket
terraform output output_bucket
```

Upload a CSV with the exact header to the input bucket. Terraform also outputs
the SQS dead-letter queue URL. `terraform destroy` removes the stack and buckets;
empty both buckets first if they contain objects.

## Security and cost

- Both buckets block public access and enforce server-side encryption.
- The input bucket is versioned so retries process the exact object version
  named by the S3 event.
- The Lambda role can read only from the input bucket, write only to the output
  bucket, and send failures to its dedicated queue.
- Object keys and raw file contents are not logged. Reports include a
  deterministic source fingerprint rather than the original key.
- Maximum input size is configurable and defaults to 5 MiB; maximum row count
  is 10,000.
- S3 storage/requests, Lambda, CloudWatch Logs, and SQS may incur AWS charges.
