import csv
import hashlib
import io
import json
import logging
import os
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import unquote_plus


LOGGER = logging.getLogger()
LOGGER.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

EXPECTED_FIELDS = ("record_id", "event_date", "amount")
MAX_ROWS = 10_000
MAX_REPORTED_ERRORS = 100


def _error_report(code: str) -> dict[str, Any]:
    return {
        "status": "rejected",
        "valid_rows": 0,
        "rejected_rows": 0,
        "errors": [{"line": 0, "code": code}],
        "errors_truncated": False,
        "rows_truncated": False,
        "processed_rows": 0,
        "rows": [],
    }


def analyze_csv(contents: bytes) -> dict[str, Any]:
    try:
        text = contents.decode("utf-8-sig")
    except UnicodeDecodeError:
        return _error_report("invalid_encoding")

    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    try:
        fieldnames = tuple(reader.fieldnames or ())
    except csv.Error:
        return _error_report("invalid_csv")
    if fieldnames != EXPECTED_FIELDS:
        return _error_report("invalid_header")

    valid_rows = []
    errors = []
    errors_truncated = False
    rejected_rows = 0
    rows_truncated = False
    seen_ids = set()

    def add_error(line_number: int, code: str) -> None:
        nonlocal errors_truncated
        if len(errors) < MAX_REPORTED_ERRORS:
            errors.append({"line": line_number, "code": code})
        else:
            errors_truncated = True

    try:
        for line_number, row in enumerate(reader, start=2):
            if line_number - 1 > MAX_ROWS:
                add_error(line_number, "row_limit_exceeded")
                rows_truncated = True
                break

            error_codes = []
            if None in row:
                error_codes.append("extra_columns")

            record_id = (row.get("record_id") or "").strip()
            if not record_id:
                error_codes.append("missing_record_id")
            elif record_id in seen_ids:
                error_codes.append("duplicate_record_id")
            else:
                seen_ids.add(record_id)

            event_date = (row.get("event_date") or "").strip()
            try:
                parsed_date = date.fromisoformat(event_date)
                if parsed_date.isoformat() != event_date:
                    error_codes.append("invalid_event_date")
            except ValueError:
                error_codes.append("invalid_event_date")

            amount_text = (row.get("amount") or "").strip()
            try:
                amount = Decimal(amount_text)
                if not amount.is_finite() or amount < 0:
                    error_codes.append("invalid_amount")
            except InvalidOperation:
                error_codes.append("invalid_amount")

            if error_codes:
                rejected_rows += 1
                for code in error_codes:
                    add_error(line_number, code)
            else:
                valid_rows.append(
                    {
                        "record_id": record_id,
                        "event_date": event_date,
                        "amount": amount_text,
                    }
                )
    except csv.Error:
        add_error(reader.line_num, "invalid_csv")
        rejected_rows += 1

    return {
        "status": "partial" if rejected_rows or rows_truncated else "accepted",
        "valid_rows": len(valid_rows),
        "rejected_rows": rejected_rows,
        "errors": errors,
        "errors_truncated": errors_truncated,
        "rows_truncated": rows_truncated,
        "rows": valid_rows,
        "processed_rows": len(valid_rows) + rejected_rows,
    }


def _max_input_bytes() -> int:
    value = os.environ.get("MAX_INPUT_BYTES", "5242880")
    try:
        max_bytes = int(value)
    except ValueError as error:
        raise ValueError("MAX_INPUT_BYTES must be an integer.") from error
    if max_bytes <= 0:
        raise ValueError("MAX_INPUT_BYTES must be greater than zero.")
    return max_bytes


def _process_record(s3_client: Any, record: dict[str, Any]) -> dict[str, Any]:
    source_bucket = os.environ["INPUT_BUCKET"]
    output_bucket = os.environ["OUTPUT_BUCKET"]
    if source_bucket == output_bucket:
        raise ValueError("INPUT_BUCKET and OUTPUT_BUCKET must be different.")
    event_bucket = record["s3"]["bucket"]["name"]
    if event_bucket != source_bucket:
        raise ValueError("S3 event bucket does not match INPUT_BUCKET.")

    object_info = record["s3"]["object"]
    key = unquote_plus(object_info["key"])
    max_bytes = _max_input_bytes()
    declared_size = object_info.get("size")
    if declared_size is not None and (
        isinstance(declared_size, bool) or not isinstance(declared_size, int)
    ):
        raise ValueError("S3 event object size must be an integer.")
    if declared_size is not None and declared_size > max_bytes:
        raise ValueError("Input object exceeds MAX_INPUT_BYTES.")

    version_id = object_info.get("versionId")
    get_object_args = {"Bucket": source_bucket, "Key": key}
    if version_id:
        get_object_args["VersionId"] = version_id
    response = s3_client.get_object(**get_object_args)
    body = response["Body"]
    contents = body.read(max_bytes + 1)
    body.close()
    if len(contents) > max_bytes:
        raise ValueError("Input object exceeds MAX_INPUT_BYTES.")

    report = analyze_csv(contents)
    version_id = version_id or ""
    fingerprint = hashlib.sha256(
        f"{source_bucket}\0{key}\0{version_id}".encode("utf-8")
    ).hexdigest()
    report["source_fingerprint"] = fingerprint
    report["source_version"] = version_id or None

    serialized = json.dumps(report, indent=2).encode("utf-8")
    s3_client.put_object(
        Bucket=output_bucket,
        Key=f"processed/{fingerprint}.json",
        Body=serialized,
        ContentType="application/json",
    )
    if report["status"] != "accepted":
        s3_client.put_object(
            Bucket=output_bucket,
            Key=f"quarantine/{fingerprint}.json",
            Body=serialized,
            ContentType="application/json",
        )

    LOGGER.info(
        "Processed object fingerprint=%s status=%s valid_rows=%d rejected_rows=%d",
        fingerprint,
        report["status"],
        report["valid_rows"],
        report["rejected_rows"],
    )
    return {
        "source_fingerprint": fingerprint,
        "status": report["status"],
        "valid_rows": report["valid_rows"],
        "rejected_rows": report["rejected_rows"],
    }


def _create_s3_client() -> Any:
    import boto3

    return boto3.client("s3")


def lambda_handler(
    event: dict[str, Any], context: Any, *, s3_client: Any = None
) -> dict[str, Any]:
    if not isinstance(event, dict) or not isinstance(event.get("Records"), list):
        raise ValueError("Expected an S3 notification event with Records.")
    if s3_client is None:
        s3_client = _create_s3_client()

    results = [_process_record(s3_client, record) for record in event["Records"]]
    return {"processed_objects": len(results), "results": results}
