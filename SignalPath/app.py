import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError


LOGGER = logging.getLogger()
LOGGER.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

MAX_TOOL_ROUNDS = 3
MAX_PERIOD_HOURS = 24
METRICS = (
    ("invocations", "Invocations", "Sum"),
    ("errors", "Errors", "Sum"),
    ("duration_ms", "Duration", "Average"),
    ("throttles", "Throttles", "Sum"),
)

SYSTEM_PROMPT = """You are SignalPath, a read-only AWS Lambda incident investigator.
Use the provided CloudWatch metrics tool before diagnosing the target function.
Explain what the observed numbers support, distinguish evidence from hypotheses,
and recommend safe next checks. Never claim to change AWS resources or invent
metric values. If the tool returns no data, say so clearly."""

TOOLS = [
    {
        "toolSpec": {
            "name": "get_lambda_health_metrics",
            "description": (
                "Read the last requested number of hours of CloudWatch health "
                "metrics for the one Lambda function selected by the user."
            ),
            "inputSchema": {
                "json": {
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                }
            },
        }
    }
]


def validate_request(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object.")

    question = payload.get("question")
    if not isinstance(question, str) or not 8 <= len(question.strip()) <= 1200:
        raise ValueError("question must contain between 8 and 1200 characters.")

    function_name = payload.get("function_name")
    if (
        not isinstance(function_name, str)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", function_name)
    ):
        raise ValueError("function_name must be a valid Lambda function name.")

    prefix = os.environ.get("ALLOWED_FUNCTION_PREFIX", "")
    if not prefix:
        raise ValueError("ALLOWED_FUNCTION_PREFIX is not configured.")
    if not function_name.startswith(prefix):
        raise ValueError("function_name is outside the configured allowed prefix.")

    period_hours = payload.get("period_hours", 24)
    if (
        isinstance(period_hours, bool)
        or not isinstance(period_hours, int)
        or not 1 <= period_hours <= MAX_PERIOD_HOURS
    ):
        raise ValueError("period_hours must be an integer from 1 to 24.")

    return {
        "question": question.strip(),
        "function_name": function_name,
        "period_hours": period_hours,
    }


def get_lambda_health_metrics(
    cloudwatch_client: Any, function_name: str, period_hours: int
) -> dict[str, Any]:
    end_time = datetime.now(timezone.utc)
    start_time = end_time - timedelta(hours=period_hours)
    queries = [
        {
            "Id": query_id,
            "MetricStat": {
                "Metric": {
                    "Namespace": "AWS/Lambda",
                    "MetricName": metric_name,
                    "Dimensions": [{"Name": "FunctionName", "Value": function_name}],
                },
                "Period": 3600,
                "Stat": statistic,
            },
            "ReturnData": True,
        }
        for query_id, metric_name, statistic in METRICS
    ]
    response = cloudwatch_client.get_metric_data(
        MetricDataQueries=queries,
        StartTime=start_time,
        EndTime=end_time,
        ScanBy="TimestampAscending",
    )
    results = {
        result["Id"]: result.get("Values", [])
        for result in response.get("MetricDataResults", [])
    }
    return {
        "function_name": function_name,
        "period_hours": period_hours,
        "metrics": {
            query_id: results.get(query_id, [])
            for query_id, _, _ in METRICS
        },
    }


def run_agent(
    question: str,
    function_name: str,
    period_hours: int,
    bedrock_client: Any,
    cloudwatch_client: Any,
) -> str:
    messages = [
        {
            "role": "user",
            "content": [
                {
                    "text": (
                        f"Target Lambda function: {function_name}\n"
                        f"Metrics lookback: {period_hours} hours\n"
                        f"Question: {question}"
                    )
                }
            ],
        }
    ]

    tool_rounds = 0
    while True:
        response = bedrock_client.converse(
            modelId=os.environ["BEDROCK_MODEL_ID"],
            system=[{"text": SYSTEM_PROMPT}],
            messages=messages,
            inferenceConfig={"maxTokens": 700, "temperature": 0.1},
            toolConfig={
                "tools": TOOLS,
                "toolChoice": {"auto": {}},
            },
        )
        message = response.get("output", {}).get("message")
        if not isinstance(message, dict) or not isinstance(
            message.get("content"), list
        ):
            raise RuntimeError("Bedrock returned an invalid assistant message.")

        stop_reason = response.get("stopReason")
        if stop_reason != "tool_use":
            if stop_reason != "end_turn":
                raise RuntimeError("Bedrock ended before completing its analysis.")
            answer = "\n".join(
                block["text"]
                for block in message["content"]
                if isinstance(block, dict) and isinstance(block.get("text"), str)
            ).strip()
            if not answer:
                raise RuntimeError("Bedrock returned no text analysis.")
            return answer

        tool_uses = [
            block["toolUse"]
            for block in message["content"]
            if isinstance(block, dict) and "toolUse" in block
        ]
        if len(tool_uses) != 1:
            raise RuntimeError("Bedrock must request exactly one supported tool.")
        if tool_rounds >= MAX_TOOL_ROUNDS:
            raise RuntimeError("Bedrock exceeded the maximum number of tool-use rounds.")

        tool_use = tool_uses[0]
        if tool_use.get("name") != "get_lambda_health_metrics":
            raise RuntimeError("Bedrock requested an unsupported tool.")
        tool_input = tool_use.get("input")
        if not isinstance(tool_input, dict) or tool_input:
            raise RuntimeError("Bedrock supplied invalid tool arguments.")

        metrics = get_lambda_health_metrics(
            cloudwatch_client, function_name, period_hours
        )
        messages.extend(
            [
                message,
                {
                    "role": "user",
                    "content": [
                        {
                            "toolResult": {
                                "toolUseId": tool_use["toolUseId"],
                                "content": [{"json": metrics}],
                                "status": "success",
                            }
                        }
                    ],
                },
            ]
        )
        tool_rounds += 1


def _create_clients() -> tuple[Any, Any]:
    import boto3

    return (
        boto3.client("bedrock-runtime"),
        boto3.client("cloudwatch"),
    )


def _response(status_code: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(body),
    }


def lambda_handler(
    event: dict[str, Any],
    context: Any,
    *,
    bedrock_client: Any = None,
    cloudwatch_client: Any = None,
) -> dict[str, Any]:
    body = event.get("body") if isinstance(event, dict) else None
    if not isinstance(body, str):
        return _response(400, {"error": "Request body must be a JSON string."})

    try:
        request = validate_request(json.loads(body))
    except json.JSONDecodeError:
        return _response(400, {"error": "Request body must contain valid JSON."})
    except ValueError as error:
        return _response(400, {"error": str(error)})

    if bedrock_client is None or cloudwatch_client is None:
        bedrock_client, cloudwatch_client = _create_clients()

    try:
        analysis = run_agent(
            request["question"],
            request["function_name"],
            request["period_hours"],
            bedrock_client,
            cloudwatch_client,
        )
    except (BotoCoreError, ClientError, KeyError, RuntimeError):
        LOGGER.exception("Agent request failed.")
        return _response(502, {"error": "The agent could not complete the analysis."})

    return _response(200, {"analysis": analysis})
