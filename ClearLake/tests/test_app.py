import io
import json
import os
import unittest
from unittest.mock import patch

import app


class FakeS3:
    def __init__(self, contents):
        self.contents = contents
        self.get_requests = []
        self.put_requests = []

    def get_object(self, **kwargs):
        self.get_requests.append(kwargs)
        return {"Body": io.BytesIO(self.contents)}

    def put_object(self, **kwargs):
        self.put_requests.append(kwargs)


class PipelineTests(unittest.TestCase):
    def test_analyze_csv_accepts_valid_rows(self):
        report = app.analyze_csv(
            b"record_id,event_date,amount\nr-1,2026-10-12,14.25\n"
        )

        self.assertEqual(report["status"], "accepted")
        self.assertEqual(report["valid_rows"], 1)
        self.assertEqual(report["rows"][0]["amount"], "14.25")

    def test_analyze_csv_rejects_bad_and_duplicate_rows(self):
        report = app.analyze_csv(
            b"record_id,event_date,amount\n"
            b"r-1,2026-10-12,14.25\n"
            b"r-1,not-a-date,-4\n"
        )

        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["valid_rows"], 1)
        self.assertEqual(report["rejected_rows"], 1)
        self.assertEqual(
            {error["code"] for error in report["errors"]},
            {"duplicate_record_id", "invalid_event_date", "invalid_amount"},
        )

    def test_analyze_csv_rejects_wrong_header_and_encoding(self):
        self.assertEqual(
            app.analyze_csv(b"id,event_date,amount\n")["errors"][0]["code"],
            "invalid_header",
        )
        self.assertEqual(
            app.analyze_csv(b"\xff")["errors"][0]["code"],
            "invalid_encoding",
        )

    def test_handler_decodes_key_and_writes_processed_and_quarantine_results(self):
        s3 = FakeS3(
            b"record_id,event_date,amount\nr-1,2026-10-12,14.25\nr-2,wrong,1\n"
        )
        event = {
            "Records": [
                {
                    "s3": {
                        "bucket": {"name": "incoming"},
                        "object": {"key": "incoming%2Forders+oct.csv", "size": 70},
                    }
                }
            ]
        }

        with patch.dict(
            os.environ,
            {"INPUT_BUCKET": "incoming", "OUTPUT_BUCKET": "results"},
        ):
            result = app.lambda_handler(event, None, s3_client=s3)

        self.assertEqual(result["processed_objects"], 1)
        self.assertEqual(s3.get_requests[0]["Key"], "incoming/orders oct.csv")
        self.assertEqual(len(s3.put_requests), 2)
        self.assertTrue(
            any(request["Key"].startswith("quarantine/") for request in s3.put_requests)
        )
        report = json.loads(s3.put_requests[0]["Body"])
        self.assertNotIn("source_key", report)

    def test_handler_reads_exact_s3_object_version(self):
        s3 = FakeS3(b"record_id,event_date,amount\nr-1,2026-10-12,14.25\n")
        event = {
            "Records": [
                {
                    "s3": {
                        "bucket": {"name": "incoming"},
                        "object": {
                            "key": "orders.csv",
                            "size": 50,
                            "versionId": "v-1",
                        },
                    }
                }
            ]
        }
        with patch.dict(
            os.environ,
            {"INPUT_BUCKET": "incoming", "OUTPUT_BUCKET": "results"},
        ):
            app.lambda_handler(event, None, s3_client=s3)
        self.assertEqual(s3.get_requests[0]["VersionId"], "v-1")

    def test_handler_rejects_wrong_bucket_before_reading_object(self):
        s3 = FakeS3(b"")
        event = {
            "Records": [
                {
                    "s3": {
                        "bucket": {"name": "unexpected"},
                        "object": {"key": "file.csv", "size": 0},
                    }
                }
            ]
        }
        with patch.dict(
            os.environ,
            {"INPUT_BUCKET": "incoming", "OUTPUT_BUCKET": "results"},
        ):
            with self.assertRaisesRegex(ValueError, "does not match"):
                app.lambda_handler(event, None, s3_client=s3)
        self.assertEqual(s3.get_requests, [])


if __name__ == "__main__":
    unittest.main()
