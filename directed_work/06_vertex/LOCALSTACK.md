# Lab 6 (Alternative): ML Pipelines on LocalStack Pro

## 0. Introduction

In this section, you will build and run the **House Price Prediction ML Pipeline** locally using **LocalStack Pro** instead of Google Cloud Platform (Vertex AI, BigQuery, GCS, and Artifact Registry).

### GCP to AWS (LocalStack Pro) Mapping

| Lab 6 (GCP) | LocalStack Pro (AWS) | Role in Pipeline |
| :--- | :--- | :--- |
| **Vertex AI Pipelines** | **AWS Step Functions** | Orchestrates the 4-step ML workflow (`Ingestion` → `Preprocessing` → `Training` → `Evaluation`) |
| **Vertex AI Component Containers** | **AWS Lambda (Container Images)** | Runs each pipeline step inside an isolated Docker container |
| **Artifact Registry** | **Amazon ECR** | Stores the Docker image(s) for the pipeline components |
| **Google Cloud Storage (GCS)** | **Amazon S3** | Stores raw data, intermediate Parquet files, trained PyTorch model, and evaluation reports |
| **BigQuery** | **Amazon S3 (Raw Data)** / **Athena** | Stores the source dataset and exports/serves it for ingestion |
| **Service Account & IAM** | **IAM Roles & Policies** | Grants Step Functions and Lambda permissions to access S3 and ECR |

### 0.1. Prerequisites

1. Have [Python](https://www.python.org/downloads/) and `uv` installed.
2. Have [Docker Desktop](https://docs.docker.com/desktop/) installed and running.
3. Install the **LocalStack CLI** and **AWS CLI (`aws`)**, and have your **LocalStack Pro** auth token (`LOCALSTACK_AUTH_TOKEN`).
4. Download the [Housing Prices Dataset](https://www.kaggle.com/datasets/yasserh/housing-prices-dataset?resource=download) from Kaggle and place it at `data/Housing.csv`.

---

## 1. Set Up LocalStack Pro

Start LocalStack Pro in the background:

```bash
export LOCALSTACK_AUTH_TOKEN="your-auth-token"
localstack start -d
```

Verify that LocalStack is running on port `4566`:

```bash
localstack status services
```

Set up the environment variables (when using `lstk aws`, the endpoint URL is configured automatically):

```bash
export AWS_ACCESS_KEY_ID="test"
export AWS_SECRET_ACCESS_KEY="test"
export AWS_DEFAULT_REGION="us-east-1"
```

---

## 2. Create S3 Buckets and Upload Dataset

Create an S3 bucket for pipeline artifacts (raw data, preprocessed Parquet, trained model, and evaluation report) and upload `data/Housing.csv`:

```bash
lstk aws s3 mb s3://mlops-housing-pipeline
lstk aws s3 cp data/Housing.csv s3://mlops-housing-pipeline/raw/Housing.csv
```

Verify the upload:

```bash
lstk aws s3 ls s3://mlops-housing-pipeline/raw/
```

---

## 3. Required IAM Permissions

Just like Vertex AI uses a service agent, **AWS Lambda** and **AWS Step Functions** use **IAM Roles** to access S3, ECR, and CloudWatch Logs.

Create a trust policy and execution role for Lambda and Step Functions:

```bash
cat << 'EOF' > trust-policy.json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {
        "Service": [
          "lambda.amazonaws.com",
          "states.amazonaws.com"
        ]
      },
      "Action": "sts:AssumeRole"
    }
  ]
}
EOF

lstk aws iam create-role \
  --role-name mlops-pipeline-role \
  --assume-role-policy-document file://trust-policy.json

lstk aws iam attach-role-policy \
  --role-name mlops-pipeline-role \
  --policy-arn arn:aws:iam::aws:policy/AmazonS3FullAccess

lstk aws iam attach-role-policy \
  --role-name mlops-pipeline-role \
  --policy-arn arn:aws:iam::aws:policy/AWSLambda_FullAccess
```

---

## 4. Project Setup & Pipeline Components

Initialize the project with `uv` and install the required dependencies (using `boto3` instead of `google-cloud-*`):

```bash
uv init --no-package .
uv add boto3 pandas pyarrow scikit-learn torch matplotlib seaborn
```

Create a `pipeline/` directory with the 4 pipeline components. Each component reads its inputs from S3, performs its task, and writes its outputs back to S3.

### 4.1. Data Ingestion (`pipeline/ingest.py`)

Reads `raw/Housing.csv` from S3 and writes it as Parquet to `ingested/data.parquet`:

```python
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
```

### 4.2. Preprocessing (`pipeline/preprocess.py`)

Reads `ingested/data.parquet`, scales numerical features (`StandardScaler`), encodes categorical features (`OneHotEncoder`), and writes `preprocessed/data.parquet`:

```python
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
```

### 4.3. Training (`pipeline/train.py`)

Loads `preprocessed/data.parquet`, trains a PyTorch MLP with `DataLoader`, and saves the checkpoint (`model.pt`) to S3:

```python
import io
import os
import boto3
import pandas as pd
import torch
import torch.nn as nn
from sklearn.model_selection import train_test_split
from torch.utils.data import DataLoader, TensorDataset

BUCKET = os.environ.get("BUCKET_NAME", "mlops-housing-pipeline")
ENDPOINT_URL = os.environ.get("AWS_ENDPOINT_URL", "http://localhost:4566")


class HousePriceMLP(nn.Module):
    def __init__(self, input_size: int, hidden_size: int = 64):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(input_size, hidden_size),
            nn.ReLU(),
            nn.Linear(hidden_size, hidden_size // 2),
            nn.ReLU(),
            nn.Linear(hidden_size // 2, 1),
        )

    def forward(self, x):
        return self.net(x)


def handler(event, context):
    s3 = boto3.client("s3", endpoint_url=ENDPOINT_URL)
    obj = s3.get_object(Bucket=BUCKET, Key="preprocessed/data.parquet")
    df = pd.read_parquet(io.BytesIO(obj["Body"].read()))

    X = df.drop(columns=["price"]).values.astype("float32")
    y = df["price"].values.astype("float32").reshape(-1, 1)

    X_train, X_val, y_train, y_val = train_test_split(X, y, test_size=0.2, random_state=42)
    train_loader = DataLoader(
        TensorDataset(torch.tensor(X_train), torch.tensor(y_train)),
        batch_size=32,
        shuffle=True,
    )

    input_size = X.shape[1]
    hidden_size = 64
    model = HousePriceMLP(input_size=input_size, hidden_size=hidden_size)
    optimizer = torch.optim.Adam(model.parameters(), lr=0.01)
    criterion = nn.MSELoss()

    for _ in range(50):
        model.train()
        for xb, yb in train_loader:
            optimizer.zero_grad()
            loss = criterion(model(xb), yb)
            loss.backward()
            optimizer.step()

    buffer = io.BytesIO()
    torch.save(
        {
            "state_dict": model.state_dict(),
            "input_size": input_size,
            "hidden_size": hidden_size,
        },
        buffer,
    )
    s3.put_object(Bucket=BUCKET, Key="models/model.pt", Body=buffer.getvalue())

    return {"status": "trained", "s3_key": "models/model.pt"}
```

### 4.4. Evaluation (`pipeline/evaluate.py`)

Loads `models/model.pt` and `preprocessed/data.parquet` from S3, computes MSE and R², and uploads `reports/metrics.json`:

```python
import io
import json
import os
import boto3
import pandas as pd
import torch
from sklearn.metrics import mean_squared_error, r2_score
from sklearn.model_selection import train_test_split
from train import HousePriceMLP

BUCKET = os.environ.get("BUCKET_NAME", "mlops-housing-pipeline")
ENDPOINT_URL = os.environ.get("AWS_ENDPOINT_URL", "http://localhost:4566")


def handler(event, context):
    s3 = boto3.client("s3", endpoint_url=ENDPOINT_URL)

    data_obj = s3.get_object(Bucket=BUCKET, Key="preprocessed/data.parquet")
    df = pd.read_parquet(io.BytesIO(data_obj["Body"].read()))
    X = df.drop(columns=["price"]).values.astype("float32")
    y = df["price"].values.astype("float32").reshape(-1, 1)
    _, X_val, _, y_val = train_test_split(X, y, test_size=0.2, random_state=42)

    model_obj = s3.get_object(Bucket=BUCKET, Key="models/model.pt")
    checkpoint = torch.load(io.BytesIO(model_obj["Body"].read()), weights_only=True)

    model = HousePriceMLP(
        input_size=checkpoint["input_size"],
        hidden_size=checkpoint["hidden_size"],
    )
    model.load_state_dict(checkpoint["state_dict"])
    model.eval()

    with torch.no_grad():
        preds = model(torch.tensor(X_val)).numpy()

    metrics = {
        "mse": float(mean_squared_error(y_val, preds)),
        "r2": float(r2_score(y_val, preds)),
    }
    s3.put_object(Bucket=BUCKET, Key="reports/metrics.json", Body=json.dumps(metrics, indent=2))

    return {"status": "evaluated", "metrics": metrics}
```

---

## 5. Build & Push Container Image to Amazon ECR (LocalStack Pro)

Create an ECR repository in LocalStack Pro:

```bash
lstk aws ecr create-repository --repository-name housing-pipeline
```

Create a `Dockerfile` that packages the dependencies and `pipeline/` scripts:

```dockerfile
FROM public.ecr.aws/lambda/python:3.14

COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv && uv export --frozen --no-dev -o requirements.txt \
    && pip install --no-cache-dir -r requirements.txt

COPY pipeline/ ${LAMBDA_TASK_ROOT}/
```

Build and push the image to LocalStack ECR:

```bash
ECR_URI="000000000000.dkr.ecr.us-east-1.localhost.localstack.cloud:4566/housing-pipeline:latest"
docker build -t $ECR_URI .
docker push $ECR_URI
```

---

## 6. Deploy Lambda Functions & Step Functions State Machine

Create the 4 Lambda functions using the ECR image (overriding `CMD` for each handler, and giving `housing-train` higher memory & timeout — note that AWS Lambda scales CPU proportionally with memory and does not support GPUs):

```bash
ROLE_ARN="arn:aws:iam::000000000000:role/mlops-pipeline-role"
ENV_VARS="Variables={BUCKET_NAME=mlops-housing-pipeline}"

for STEP in ingest preprocess train evaluate; do
  if [ "$STEP" = "train" ]; then
    MEMORY_SIZE=3008
    TIMEOUT=900
  else
    MEMORY_SIZE=1024
    TIMEOUT=300
  fi

  lstk aws lambda create-function \
    --function-name "housing-$STEP" \
    --package-type Image \
    --code ImageUri=$ECR_URI \
    --image-config Command="[$STEP.handler]" \
    --role $ROLE_ARN \
    --timeout $TIMEOUT \
    --memory-size $MEMORY_SIZE \
    --environment "$ENV_VARS"
done
```

Define the **Step Functions** state machine (`pipeline_state_machine.json`). Using `ResultPath` keeps `$.hyperparameters` from the execution input available to `Training` and `Evaluation`:

```json
{
  "Comment": "House Price Prediction ML Pipeline",
  "StartAt": "DataIngestion",
  "States": {
    "DataIngestion": {
      "Type": "Task",
      "Resource": "arn:aws:lambda:us-east-1:000000000000:function:housing-ingest",
      "ResultPath": "$.ingest",
      "Next": "Preprocessing"
    },
    "Preprocessing": {
      "Type": "Task",
      "Resource": "arn:aws:lambda:us-east-1:000000000000:function:housing-preprocess",
      "ResultPath": "$.preprocess",
      "Next": "Training"
    },
    "Training": {
      "Type": "Task",
      "Resource": "arn:aws:lambda:us-east-1:000000000000:function:housing-train",
      "ResultPath": "$.train",
      "Next": "Evaluation"
    },
    "Evaluation": {
      "Type": "Task",
      "Resource": "arn:aws:lambda:us-east-1:000000000000:function:housing-evaluate",
      "End": true
    }
  }
}
```

Create and execute the Step Functions state machine (passing dynamic `hyperparameters` in `--input`):

```bash
lstk aws stepfunctions create-state-machine \
  --name housing-ml-pipeline \
  --definition file://pipeline_state_machine.json \
  --role-arn $ROLE_ARN

EXECUTION_ARN=$(lstk aws stepfunctions start-execution \
  --state-machine-arn arn:aws:states:us-east-1:000000000000:stateMachine:housing-ml-pipeline \
  --input '{"hyperparameters":{"batch_size":32,"hidden_size":128,"learning_rate":0.005,"epochs":100,"test_size":0.2,"random_state":42}}' \
  --query 'executionArn' --output text)
```

---

## 7. Monitor Execution & Inspect Results

Check the execution status:

```bash
lstk aws stepfunctions describe-execution \
  --execution-arn "$EXECUTION_ARN"
```

Once the status is `SUCCEEDED`, inspect the generated evaluation metrics and HTML report from S3:

```bash
# JSON metrics
lstk aws s3 cp s3://mlops-housing-pipeline/reports/metrics.json -

# Download HTML report (with Actual vs Predicted & Residuals plots)
lstk aws s3 cp s3://mlops-housing-pipeline/reports/evaluation.html ./evaluation.html
```

You can also open the HTML report directly in your browser via LocalStack S3:

```text
http://localhost:4566/mlops-housing-pipeline/reports/evaluation.html
```

---

## 8. Clean Up

Delete the Step Functions state machine, Lambda functions, ECR repository, IAM role, and S3 bucket created during this lab:

```bash
# 1. Delete Step Functions state machine
lstk aws stepfunctions delete-state-machine \
  --state-machine-arn arn:aws:states:us-east-1:000000000000:stateMachine:housing-ml-pipeline

# 2. Delete the 4 Lambda functions
for STEP in ingest preprocess train evaluate; do
  lstk aws lambda delete-function --function-name "housing-$STEP"
done

# 3. Delete the ECR repository (including pushed images)
lstk aws ecr delete-repository --repository-name housing-pipeline --force

# 4. Detach policies and delete IAM role
lstk aws iam detach-role-policy \
  --role-name mlops-pipeline-role \
  --policy-arn arn:aws:iam::aws:policy/AmazonS3FullAccess
lstk aws iam detach-role-policy \
  --role-name mlops-pipeline-role \
  --policy-arn arn:aws:iam::aws:policy/AWSLambda_FullAccess
lstk aws iam delete-role --role-name mlops-pipeline-role

# 5. Empty and delete the S3 bucket
lstk aws s3 rb s3://mlops-housing-pipeline --force
```

Optionally, remove the local Docker image and stop LocalStack:

```bash
docker rmi 000000000000.dkr.ecr.us-east-1.localhost.localstack.cloud:4566/housing-pipeline:latest
localstack stop
```


