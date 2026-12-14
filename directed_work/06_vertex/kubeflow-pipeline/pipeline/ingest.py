import io
import os
import boto3
import pandas as pd

BUCKET = os.environ.get("BUCKET_NAME", "mlops-housing-pipeline")
ENDPOINT_URL = os.environ.get("AWS_ENDPOINT_URL", "http://localhost:4566")


def handler(event, context):
    s3 = boto3.client("s3", endpoint_url=ENDPOINT_URL)
    obj = s3.get_object(Bucket=BUCKET, Key="raw/Housing.csv")
    df = pd.read_csv(io.BytesIO(obj["Body"].read()))

    out_buffer = io.BytesIO()
    df.to_parquet(out_buffer, index=False)
    s3.put_object(Bucket=BUCKET, Key="ingested/data.parquet", Body=out_buffer.getvalue())

    return {"status": "ingested", "rows": len(df), "s3_key": "ingested/data.parquet"}