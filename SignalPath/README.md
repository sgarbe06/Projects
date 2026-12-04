# SignalPath: Read-only AWS incident investigator

SignalPath is a small, deployable AI-agent project for investigating AWS Lambda
health. An Amazon Bedrock model can call one narrowly scoped tool, which reads
CloudWatch invocation, error, duration, and throttle metrics for a single
user-selected function. The agent explains the evidence and suggests next
checks; it has no permission to modify AWS resources.

## What this demonstrates

- Bedrock Converse tool use with a bounded tool loop and explicit failure paths
- Request validation and a deployment-configured Lambda-name allowlist
- Least-privilege intent: CloudWatch metrics read plus invocation of one
  configured foundation model; no write permissions
- Terraform-managed Lambda, IAM policies, logs, and IAM-authenticated Function URL
- Unit tests that run without AWS credentials or network access

## Architecture

```text
Caller (AWS SigV4) -> Lambda Function URL -> Python Lambda
                                             |-> Bedrock Converse (tool use)
                                             `-> CloudWatch GetMetricData (read only)
```

The caller supplies a question, one Lambda function name, and an optional
lookback period. Terraform configures a required function-name prefix. The
application rejects targets outside that prefix before making AWS calls. The
agent tool cannot select a different function, metric, or AWS operation.

## Run the tests

Python 3.12 is the deployment target. The tests use fake AWS clients and do
not call AWS:

```powershell
Set-Location .\SignalPath
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

To run the handler locally against AWS, install the SDK and configure normal
AWS credentials:

```powershell
Set-Location .\SignalPath
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
$env:ALLOWED_FUNCTION_PREFIX = "demo-"
$env:BEDROCK_MODEL_ID = "amazon.nova-micro-v1:0"
```

## Deploy to AWS

Prerequisites: Terraform 1.6+, AWS CLI credentials with permission to create
the resources below, and access to the selected model in Amazon Bedrock in the
chosen region.

```powershell
Set-Location .\SignalPath\terraform
terraform init
terraform plan -var="region=us-east-1" -var="allowed_function_prefix=demo-"
terraform apply -var="region=us-east-1" -var="allowed_function_prefix=demo-"
terraform output function_url
```

The Function URL uses `AWS_IAM` authentication, not public/anonymous access.
The invoking identity must be authorized for `lambda:InvokeFunctionUrl` and
`lambda:InvokeFunction`; use an AWS SDK or SigV4-capable client to call it.
Choose an allowlist prefix specific to the Lambda functions you intend to
inspect. `terraform destroy` removes the deployed project resources.

## Example request

```json
{
  "function_name": "demo-orders-api",
  "question": "Did this function show elevated errors or throttles?",
  "period_hours": 12
}
```

## Cost and security notes

- Bedrock model inference and CloudWatch API usage may incur charges.
- The Lambda role is restricted to metric reads and invoking the configured
  foundation model. It does not receive application data or log-read access.
- CloudWatch `GetMetricData` is granted on `*`; the application narrows each
  query to the configured function-name prefix and fixed Lambda health metrics.
- The Function URL is IAM-authenticated. Do not change it to `NONE` for a
  public demo without adding appropriate authentication and abuse protection.
- Metrics can be missing when the function has no recent activity; SignalPath
  should report that absence rather than infer a healthy state.
