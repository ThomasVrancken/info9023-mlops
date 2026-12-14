import io
import json
import os
import time

import boto3
import pandas as pd
import streamlit as st
from botocore.exceptions import ClientError

S3_BUCKET = os.getenv("S3_BUCKET", "streamlit-data")
ATHENA_DATABASE = os.getenv("ATHENA_DATABASE", "streamlit_db")
ATHENA_OUTPUT = os.getenv("ATHENA_OUTPUT", f"s3://{S3_BUCKET}/athena-results/")
LAB6_BUCKET = os.getenv("LAB6_BUCKET", "mlops-housing-pipeline")
AWS_ENDPOINT_URL = os.getenv("AWS_ENDPOINT_URL", "http://localhost:4566")
AWS_REGION = os.getenv("AWS_DEFAULT_REGION", "us-east-1")


def make_client(service: str):
    return boto3.client(
        service, endpoint_url=AWS_ENDPOINT_URL, region_name=AWS_REGION
    )


@st.cache_data(ttl=300)
def query_athena(query: str) -> pd.DataFrame:
    """Run a SQL query in AWS Athena (backed by Glue Data Catalog) and return a DataFrame."""
    athena = make_client("athena")
    s3 = make_client("s3")

    resp = athena.start_query_execution(
        QueryString=query,
        QueryExecutionContext={"Database": ATHENA_DATABASE},
        ResultConfiguration={"OutputLocation": ATHENA_OUTPUT},
    )
    execution_id = resp["QueryExecutionId"]

    while True:
        status_resp = athena.get_query_execution(QueryExecutionId=execution_id)
        state = status_resp["QueryExecution"]["Status"]["State"]
        if state == "SUCCEEDED":
            break
        if state in ("FAILED", "CANCELLED"):
            reason = status_resp["QueryExecution"]["Status"].get(
                "StateChangeReason", state
            )
            raise RuntimeError(f"Athena query {state}: {reason}")
        time.sleep(0.5)

    result_loc = status_resp["QueryExecution"]["ResultConfiguration"]["OutputLocation"]
    _, _, bucket_and_key = result_loc.partition("s3://")
    result_bucket, _, result_key = bucket_and_key.partition("/")

    obj = s3.get_object(Bucket=result_bucket, Key=result_key)
    return pd.read_csv(io.BytesIO(obj["Body"].read()))


def read_s3_bytes(bucket: str, key: str) -> bytes:
    s3 = make_client("s3")
    obj = s3.get_object(Bucket=bucket, Key=key)
    return obj["Body"].read()


@st.cache_data(ttl=300)
def load_optional_json_from_s3(bucket: str, key: str) -> dict | None:
    try:
        return json.loads(read_s3_bytes(bucket, key).decode("utf-8"))
    except ClientError as exc:
        if exc.response["Error"]["Code"] in ("NoSuchKey", "404", "NoSuchBucket"):
            return None
        raise

