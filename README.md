# Sydney Garbe | Projects

Selected projects focused on AWS, Python, serverless systems, and practical
automation. Each project includes implementation notes, tests, and deployment
infrastructure where applicable.

## Projects

### [SignalPath](./SignalPath/)

A read-only AWS Lambda incident investigator. It uses Amazon Bedrock tool use
to analyze a fixed set of CloudWatch health metrics, with a configurable
function-name allowlist and IAM-authenticated invocation.

**Highlights:** Python 3.12, AWS Lambda, Amazon Bedrock, CloudWatch, IAM,
Terraform, offline unit tests.

### [ClearLake](./ClearLake/)

A serverless S3 CSV data-quality pipeline. It validates a defined schema and
writes processed and quarantine reports to private S3 storage, with failed
invocations routed to SQS.

**Highlights:** Python 3.12, AWS Lambda, S3, SQS, least-privilege IAM,
Terraform, offline unit tests.

## Development

Both projects include offline unit tests that do not require AWS credentials.
From the repository root:

```powershell
Set-Location .\SignalPath
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
Set-Location ..\ClearLake
python -m unittest discover -s tests -v
```

GitHub Actions runs the unit tests and checks Terraform formatting and
configuration validity. Deploying either project requires an AWS account and
may incur charges; see each project README for details.
