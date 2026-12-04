import json
import os
import unittest
from unittest.mock import patch

import app
from botocore.exceptions import ClientError


class FakeCloudWatch:
    def __init__(self):
        self.request = None

    def get_metric_data(self, **kwargs):
        self.request = kwargs
        return {
            "MetricDataResults": [
                {"Id": "invocations", "Values": [12.0]},
                {"Id": "errors", "Values": [1.0]},
                {"Id": "duration_ms", "Values": [145.0]},
                {"Id": "throttles", "Values": [0.0]},
            ]
        }


class FakeBedrock:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.requests = []

    def converse(self, **kwargs):
        self.requests.append(kwargs)
        return next(self.responses)


def tool_call_response(name="get_lambda_health_metrics", tool_input=None):
    return {
        "stopReason": "tool_use",
        "output": {
            "message": {
                "role": "assistant",
                "content": [
                    {
                        "toolUse": {
                            "toolUseId": "call-1",
                            "name": name,
                            "input": {} if tool_input is None else tool_input,
                        }
                    }
                ],
            }
        },
    }


class SignalPathTests(unittest.TestCase):
    def setUp(self):
        self.prefix = patch.dict(
            os.environ,
            {
                "ALLOWED_FUNCTION_PREFIX": "demo-",
                "BEDROCK_MODEL_ID": "amazon.nova-micro-v1:0",
            },
        )
        self.prefix.start()
        self.addCleanup(self.prefix.stop)

    def test_validate_request_rejects_function_outside_allowlist(self):
        with self.assertRaisesRegex(ValueError, "allowed prefix"):
            app.validate_request(
                {
                    "question": "Why did this function return errors?",
                    "function_name": "billing-api",
                }
            )

    def test_validate_request_rejects_boolean_lookback(self):
        with self.assertRaisesRegex(ValueError, "period_hours"):
            app.validate_request(
                {
                    "question": "Why did this function return errors?",
                    "function_name": "demo-api",
                    "period_hours": True,
                }
            )

    def test_validate_request_rejects_invalid_lambda_name(self):
        with self.assertRaisesRegex(ValueError, "valid Lambda"):
            app.validate_request(
                {
                    "question": "Why did this function return errors?",
                    "function_name": "_demo-api",
                }
            )

    def test_agent_uses_scoped_read_only_tool_then_returns_analysis(self):
        bedrock = FakeBedrock(
            [
                tool_call_response(),
                {
                    "stopReason": "end_turn",
                    "output": {
                        "message": {
                            "role": "assistant",
                            "content": [{"text": "One error occurred; check its logs."}],
                        }
                    },
                },
            ]
        )
        cloudwatch = FakeCloudWatch()

        answer = app.run_agent(
            "Why did this function return errors?",
            "demo-api",
            12,
            bedrock,
            cloudwatch,
        )

        self.assertEqual(answer, "One error occurred; check its logs.")
        self.assertEqual(len(cloudwatch.request["MetricDataQueries"]), 4)
        self.assertTrue(
            all(
                query["MetricStat"]["Metric"]["Dimensions"][0]["Value"] == "demo-api"
                for query in cloudwatch.request["MetricDataQueries"]
            )
        )
        self.assertEqual(
            bedrock.requests[1]["messages"][-1]["content"][0]["toolResult"]["status"],
            "success",
        )

    def test_agent_rejects_unsupported_model_tool(self):
        bedrock = FakeBedrock([tool_call_response(name="delete_lambda")])
        with self.assertRaisesRegex(RuntimeError, "unsupported tool"):
            app.run_agent(
                "Why did this function return errors?",
                "demo-api",
                24,
                bedrock,
                FakeCloudWatch(),
            )

    def test_agent_stops_after_maximum_tool_rounds(self):
        bedrock = FakeBedrock(
            [tool_call_response() for _ in range(app.MAX_TOOL_ROUNDS + 1)]
        )
        cloudwatch = FakeCloudWatch()

        with self.assertRaisesRegex(RuntimeError, "maximum number"):
            app.run_agent(
                "Why did this function return errors?",
                "demo-api",
                24,
                bedrock,
                cloudwatch,
            )

        self.assertEqual(len(bedrock.requests), app.MAX_TOOL_ROUNDS + 1)

    def test_handler_returns_bad_request_without_calling_aws(self):
        response = app.lambda_handler(
            {"body": json.dumps({"function_name": "other-api", "question": "Investigate errors"})},
            None,
            bedrock_client=object(),
            cloudwatch_client=object(),
        )
        self.assertEqual(response["statusCode"], 400)
        self.assertIn("allowed prefix", response["body"])

    def test_handler_reports_aws_failure_without_exposing_provider_details(self):
        bedrock = FakeBedrock([])

        def fail_converse(**kwargs):
            raise ClientError(
                {"Error": {"Code": "AccessDeniedException", "Message": "details"}},
                "Converse",
            )

        bedrock.converse = fail_converse
        with patch.object(app.LOGGER, "exception"):
            response = app.lambda_handler(
                {
                    "body": json.dumps(
                        {
                            "function_name": "demo-api",
                            "question": "Investigate recent Lambda errors",
                        }
                    )
                },
                None,
                bedrock_client=bedrock,
                cloudwatch_client=FakeCloudWatch(),
            )

        self.assertEqual(response["statusCode"], 502)
        self.assertNotIn("AccessDeniedException", response["body"])


if __name__ == "__main__":
    unittest.main()
