# LocalStack Pro: Deploy on AWS ECS with Private S3

This guide maps the GCP workflow in [README.md](./README.md) to **AWS on LocalStack Pro**, using a **private S3 bucket** (instead of a public GCS bucket), **ECR**, and **AWS ECS (Fargate)** instead of Cloud Run.

> [!NOTE]
> Unlike Flask APIs (Lab 05), Streamlit requires a persistent **WebSocket** (`/_stcore/stream`), which **AWS Lambda Function URLs do not support**. Therefore, **ECS** (rather than Lambda) is the proper AWS equivalent of Cloud Run for Streamlit apps.

## 1. Prerequisites (LocalStack Pro)

1. LocalStack Pro running with your auth token (`LOCALSTACK_AUTH_TOKEN` set)
2. `lstk` CLI (`lstk aws`) installed and configured
3. Add `boto3` to your `uv` project so Streamlit can read from the private S3 bucket:
```cmd
uv add boto3
```

## 2. Private S3 bucket setup

Unlike section 2 of [README.md](./README.md) (public GCS bucket), the S3 bucket remains **private**. Only your ECS task's IAM role will be granted read access.

Create the bucket:
```cmd
lstk aws s3 mb s3://streamlit-data
```

Explicitly block all public access:
```cmd
lstk aws s3api put-public-access-block --bucket streamlit-data --public-access-block-configuration "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true"
```

Upload the datasets from `data/`:
```cmd
lstk aws s3 cp ../data/ s3://streamlit-data/ --recursive
```

## 3. Reading from Private S3 in Streamlit

Update `src/data_visualization.py` to load CSVs via `boto3` instead of public HTTPS URLs:

```python
import io
import os
import boto3
import pandas as pd
import streamlit as st

S3_BUCKET = os.getenv("S3_BUCKET", "streamlit-data")
AWS_ENDPOINT_URL = os.getenv("AWS_ENDPOINT_URL", "http://localhost:4566")

@st.cache_data
def load_csv_from_s3(key: str) -> pd.DataFrame:
    s3 = boto3.client("s3", endpoint_url=AWS_ENDPOINT_URL)
    obj = s3.get_object(Bucket=S3_BUCKET, Key=key)
    return pd.read_csv(io.BytesIO(obj["Body"].read()))

housing = load_csv_from_s3("housing.csv")
iris    = load_csv_from_s3("iris.csv")
stocks  = load_csv_from_s3("all_stocks_5yr.csv")
wine    = load_csv_from_s3("winequality-red.csv")
```

Test locally against LocalStack (CMD):
```cmd
set AWS_ACCESS_KEY_ID=test && set AWS_SECRET_ACCESS_KEY=test && set AWS_DEFAULT_REGION=us-east-1 && uv run streamlit run src/data_visualization.py
```

## 4. Package and deploy to AWS ECS

### 4.1. Dockerfile

```Dockerfile
FROM mirror.gcr.io/library/python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

COPY pyproject.toml uv.lock ./

RUN uv export --frozen --no-dev --no-hashes --no-emit-project -o /tmp/requirements.txt && \
    uv pip install --system -r /tmp/requirements.txt

COPY src/ ./src/

ENV PORT=8501

CMD ["streamlit", "run", "src/data_visualization.py", "--server.port=8501", "--server.address=0.0.0.0"]
```

Build the image:
```cmd
docker build --platform linux/amd64 -t streamlit-app:latest .
```

### 4.2. Push to LocalStack ECR

Create an ECR repository:
```cmd
lstk aws ecr create-repository --repository-name streamlit-repo
```

Tag and push the image to LocalStack ECR:
```cmd
docker tag streamlit-app:latest 000000000000.dkr.ecr.us-east-1.localhost.localstack.cloud:4566/streamlit-repo:latest
docker push 000000000000.dkr.ecr.us-east-1.localhost.localstack.cloud:4566/streamlit-repo:latest
```

### 4.3. Create IAM Role and Deploy ECS Service

Create an IAM role for ECS tasks with read-only access to the private S3 bucket:
```cmd
lstk aws iam create-role --role-name streamlit-ecs-role --assume-role-policy-document "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",\"Principal\":{\"Service\":\"ecs-tasks.amazonaws.com\"},\"Action\":\"sts:AssumeRole\"}]}"

lstk aws iam put-role-policy --role-name streamlit-ecs-role --policy-name private-s3-read --policy-document "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",\"Action\":[\"s3:GetObject\",\"s3:ListBucket\"],\"Resource\":[\"arn:aws:s3:::streamlit-data\",\"arn:aws:s3:::streamlit-data/*\"]}]}"
```

Create an ECS cluster:
```cmd
lstk aws ecs create-cluster --cluster-name streamlit-cluster
```

Register the ECS task definition:
```cmd
lstk aws ecs register-task-definition --family streamlit-task --network-mode awsvpc --requires-compatibilities FARGATE --cpu 512 --memory 1024 --execution-role-arn arn:aws:iam::000000000000:role/streamlit-ecs-role --task-role-arn arn:aws:iam::000000000000:role/streamlit-ecs-role --container-definitions "[{\"name\":\"streamlit-app\",\"image\":\"000000000000.dkr.ecr.us-east-1.localhost.localstack.cloud:4566/streamlit-repo:latest\",\"essential\":true,\"portMappings\":[{\"containerPort\":8501,\"protocol\":\"tcp\"}],\"environment\":[{\"name\":\"S3_BUCKET\",\"value\":\"streamlit-data\"},{\"name\":\"AWS_ENDPOINT_URL\",\"value\":\"http://localhost.localstack.cloud:4566\"},{\"name\":\"AWS_ACCESS_KEY_ID\",\"value\":\"test\"},{\"name\":\"AWS_SECRET_ACCESS_KEY\",\"value\":\"test\"},{\"name\":\"AWS_DEFAULT_REGION\",\"value\":\"us-east-1\"}]}]"
```

Find a default subnet ID:
```cmd
lstk aws ec2 describe-subnets --query "Subnets[0].SubnetId" --output text
```

Create the ECS service (replace `YOUR_SUBNET_ID` with the output above):
```cmd
lstk aws ecs create-service --cluster streamlit-cluster --service-name streamlit-service --task-definition streamlit-task --desired-count 1 --launch-type FARGATE --network-configuration "awsvpcConfiguration={subnets=[YOUR_SUBNET_ID],assignPublicIp=ENABLED}"
```

Check the running container's mapped port with `docker ps` (look for `0.0.0.0:<PORT>->8501/tcp`), then open `http://localhost:<PORT>` in your browser.

## 5. Troubleshooting

- **Blank page or `403 Forbidden` when using AWS Lambda + Function URL (`curl -i` returns `200 OK`)**:
  - `GET /` only returns Streamlit's ~7.8 KB HTML shell; Streamlit then opens a persistent **WebSocket** (`/_stcore/stream`) to render charts and handle UI events.
  - **AWS Lambda Function URLs do not support WebSockets** (`101 Switching Protocols`), so Streamlit cannot connect in the browser. Use **ECS** (above) or `docker run -p 8501:8501` instead of Lambda.
- **`uv export` fails with `Python 3.13 does not satisfy Python>=3.14`**:
  - Update `requires-python = ">=3.13"` in `pyproject.toml` and run `uv lock`.
- **`uv export` fails with `Expected a Python module at: src/streamlit_app/__init__.py`**:
  - Add `--no-emit-project` to the `uv export` command in `Dockerfile`.
- **Windows CMD `The filename, directory name, or volume label syntax is incorrect`**:
  - Remove bash `\` line continuations and run commands on a single line.

## 6. Cleanup (LocalStack)

```cmd
lstk aws ecs update-service --cluster streamlit-cluster --service streamlit-service --desired-count 0
lstk aws ecs delete-service --cluster streamlit-cluster --service streamlit-service --force
lstk aws ecs delete-cluster --cluster streamlit-cluster
lstk aws ecr delete-repository --repository-name streamlit-repo --force
lstk aws s3 rb s3://streamlit-data --force
lstk aws iam delete-role-policy --role-name streamlit-ecs-role --policy-name private-s3-read
lstk aws iam delete-role --role-name streamlit-ecs-role
```

