import io
import os
import boto3
import pandas as pd
from sklearn.preprocessing import OneHotEncoder, StandardScaler

BUCKET = os.environ.get("BUCKET_NAME", "mlops-housing-pipeline")
ENDPOINT_URL = os.environ.get("AWS_ENDPOINT_URL", "http://localhost:4566")


def handler(event, context):
    s3 = boto3.client("s3", endpoint_url=ENDPOINT_URL)
    obj = s3.get_object(Bucket=BUCKET, Key="ingested/data.parquet")
    df = pd.read_parquet(io.BytesIO(obj["Body"].read()))

    target_col = "price"
    num_cols = df.select_dtypes(include=["int64", "float64"]).columns.drop(target_col).tolist()
    cat_cols = df.select_dtypes(include=["object", "category"]).columns.tolist()

    scaler = StandardScaler()
    df_num = pd.DataFrame(scaler.fit_transform(df[num_cols]), columns=num_cols)

    encoder = OneHotEncoder(sparse_output=False, drop="first")
    encoded = encoder.fit_transform(df[cat_cols])
    df_cat = pd.DataFrame(encoded, columns=encoder.get_feature_names_out(cat_cols))

    df_processed = pd.concat([df_num, df_cat, df[[target_col]].reset_index(drop=True)], axis=1)

    out_buffer = io.BytesIO()
    df_processed.to_parquet(out_buffer, index=False)
    s3.put_object(Bucket=BUCKET, Key="preprocessed/data.parquet", Body=out_buffer.getvalue())

    return {"status": "preprocessed", "s3_key": "preprocessed/data.parquet"}