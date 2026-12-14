# Lab 8 (Your Turn): Full MLOps Dashboard on LocalStack Pro

This standalone app (`mlops-dashboard/`, initialized with `uv init --no-package`) keeps the original starter `../streamlit-app/` untouched and implements:

| Feature | Integration |
| :--- | :--- |
| **Mandatory: Data visualizations** | Housing map/histogram, S&P 500 charts, Iris pairplot + violin plot, Wine countplot + correlation heatmap, **dynamic sidebar filters** |
| **Mandatory: BigQuery equivalent** | **AWS Athena + AWS Glue Data Catalog** (`streamlit_db`) over S3 |
| **Mandatory: Private GCS equivalent** | **Private S3 bucket** (`streamlit-data`) for optional artifacts (`extras/metrics.json`) & `mlops-housing-pipeline` for Lab 6 artifacts |
| **Mandatory: Cloud Run equivalent** | **AWS ECS (Fargate)** (supports Streamlit WebSockets) |
| **Idea: Lab 5 Iris API (Lambda)** | Live Iris predictions (`POST /predict`) & history (`GET /past_predictions`) via the Lab 5 Flask app deployed to LocalStack Lambda Function URL |
| **Idea: Lab 6 House Price model** | Loads `models/model.pt` + `ingested/data.parquet` + `reports/metrics.json` from private S3 and serves a prediction form |
| **Bonus: Lab 7 vLLM Chatbot** | OpenAI-compatible chat UI (`POST /v1/chat/completions`) for `Qwen/Qwen3.5-4B`, including `<think>` reasoning block expander |

## 1. Private S3 Setup

Create the private bucket and block all public access:
```bash
lstk aws s3 mb s3://streamlit-data
lstk aws s3api put-public-access-block \
  --bucket streamlit-data \
  --public-access-block-configuration \
  "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true"
```

Upload each CSV into its own S3 prefix (required so Athena reads only the matching table file):
```bash
lstk aws s3 cp ../data/housing.csv s3://streamlit-data/warehouse/housing/housing.csv
lstk aws s3 cp ../data/iris.csv s3://streamlit-data/warehouse/iris/iris.csv
lstk aws s3 cp ../data/all_stocks_5yr.csv s3://streamlit-data/warehouse/stocks/all_stocks_5yr.csv
lstk aws s3 cp ../data/winequality-red.csv s3://streamlit-data/warehouse/wine/winequality-red.csv
```

*(Optional)* Copy Lab 6 evaluation metrics into private S3 so they appear in the dashboard sidebar:
```bash
lstk aws s3 cp s3://mlops-housing-pipeline/reports/metrics.json s3://streamlit-data/extras/metrics.json
```

## 2. AWS Glue Data Catalog & Athena Setup

```bash
lstk aws glue create-database \
  --database-input "{\"Name\":\"streamlit_db\"}"

lstk aws athena start-query-execution \
  --query-string "CREATE EXTERNAL TABLE IF NOT EXISTS streamlit_db.housing (\
    longitude double, latitude double, housing_median_age double, total_rooms double,\
    total_bedrooms double, population double, households double, median_income double,\
    ocean_proximity string, median_house_value double\
  ) ROW FORMAT DELIMITED FIELDS TERMINATED BY ','\
    LOCATION 's3://streamlit-data/warehouse/housing/'\
    TBLPROPERTIES ('skip.header.line.count'='1')" \
  --result-configuration "OutputLocation=s3://streamlit-data/athena-results/"

lstk aws athena start-query-execution \
  --query-string "CREATE EXTERNAL TABLE IF NOT EXISTS streamlit_db.iris (\
    Id int, SepalLengthCm double, SepalWidthCm double, PetalLengthCm double,\
    PetalWidthCm double, Species string\
  ) ROW FORMAT DELIMITED FIELDS TERMINATED BY ','\
    LOCATION 's3://streamlit-data/warehouse/iris/'\
    TBLPROPERTIES ('skip.header.line.count'='1')" \
  --result-configuration "OutputLocation=s3://streamlit-data/athena-results/"

lstk aws athena start-query-execution \
  --query-string "CREATE EXTERNAL TABLE IF NOT EXISTS streamlit_db.stocks (\
    \`date\` string, open double, high double, low double, close double, volume bigint, Name string\
  ) ROW FORMAT DELIMITED FIELDS TERMINATED BY ','\
    LOCATION 's3://streamlit-data/warehouse/stocks/'\
    TBLPROPERTIES ('skip.header.line.count'='1')" \
  --result-configuration "OutputLocation=s3://streamlit-data/athena-results/"

lstk aws athena start-query-execution \
  --query-string "CREATE EXTERNAL TABLE IF NOT EXISTS streamlit_db.wine (\
    fixed_acidity double, volatile_acidity double, citric_acid double, residual_sugar double,\
    chlorides double, free_sulfur_dioxide double, total_sulfur_dioxide double, density double,\
    pH double, sulphates double, alcohol double, quality int\
  ) ROW FORMAT DELIMITED FIELDS TERMINATED BY ','\
    LOCATION 's3://streamlit-data/warehouse/wine/'\
    TBLPROPERTIES ('skip.header.line.count'='1')" \
  --result-configuration "OutputLocation=s3://streamlit-data/athena-results/"
```

Verify tables:
```bash
lstk aws glue get-tables --database-name streamlit_db --query "TableList[].Name"
```

## Troubleshooting Athena CLI

AWS CLI v2 releases from December 1, 2026 use Athena's REST-JSON protocol. LocalStack
`2026.11.x` expects the older AWS JSON 1.1 protocol, which can cause `unknown operation`
errors even when the command and SQL are valid. Run Athena commands with AWS CLI v1
below `1.38.0` through `uvx`; this keeps the workaround isolated from the system AWS CLI.

First, check that the compatibility CLI can reach LocalStack and returns the `primary`
workgroup:

```bash
uvx --from "awscli<1.38.0" aws \
  --endpoint-url=http://localhost:4566 \
  athena list-work-groups
```

Use the following `start-query-execution` commands to create the tables. They are the
section 2 Athena commands with the compatible CLI prefix applied:

```bash
uvx --from "awscli<1.38.0" aws \
  --endpoint-url=http://localhost:4566 \
  athena start-query-execution \
  --query-string "CREATE EXTERNAL TABLE IF NOT EXISTS streamlit_db.housing (\
    longitude double, latitude double, housing_median_age double, total_rooms double,\
    total_bedrooms double, population double, households double, median_income double,\
    ocean_proximity string, median_house_value double\
  ) ROW FORMAT DELIMITED FIELDS TERMINATED BY ','\
    LOCATION 's3://streamlit-data/warehouse/housing/'\
    TBLPROPERTIES ('skip.header.line.count'='1')" \
  --result-configuration "OutputLocation=s3://streamlit-data/athena-results/"

uvx --from "awscli<1.38.0" aws \
  --endpoint-url=http://localhost:4566 \
  athena start-query-execution \
  --query-string "CREATE EXTERNAL TABLE IF NOT EXISTS streamlit_db.iris (\
    Id int, SepalLengthCm double, SepalWidthCm double, PetalLengthCm double,\
    PetalWidthCm double, Species string\
  ) ROW FORMAT DELIMITED FIELDS TERMINATED BY ','\
    LOCATION 's3://streamlit-data/warehouse/iris/'\
    TBLPROPERTIES ('skip.header.line.count'='1')" \
  --result-configuration "OutputLocation=s3://streamlit-data/athena-results/"

uvx --from "awscli<1.38.0" aws \
  --endpoint-url=http://localhost:4566 \
  athena start-query-execution \
  --query-string "CREATE EXTERNAL TABLE IF NOT EXISTS streamlit_db.stocks (\
    \`date\` string, open double, high double, low double, close double, volume bigint, Name string\
  ) ROW FORMAT DELIMITED FIELDS TERMINATED BY ','\
    LOCATION 's3://streamlit-data/warehouse/stocks/'\
    TBLPROPERTIES ('skip.header.line.count'='1')" \
  --result-configuration "OutputLocation=s3://streamlit-data/athena-results/"

uvx --from "awscli<1.38.0" aws \
  --endpoint-url=http://localhost:4566 \
  athena start-query-execution \
  --query-string "CREATE EXTERNAL TABLE IF NOT EXISTS streamlit_db.wine (\
    fixed_acidity double, volatile_acidity double, citric_acid double, residual_sugar double,\
    chlorides double, free_sulfur_dioxide double, total_sulfur_dioxide double, density double,\
    pH double, sulphates double, alcohol double, quality int\
  ) ROW FORMAT DELIMITED FIELDS TERMINATED BY ','\
    LOCATION 's3://streamlit-data/warehouse/wine/'\
    TBLPROPERTIES ('skip.header.line.count'='1')" \
  --result-configuration "OutputLocation=s3://streamlit-data/athena-results/"
```

Use the same `uvx --from "awscli<1.38.0" aws --endpoint-url=http://localhost:4566`
prefix for other Athena operations such as `get-query-execution`. The existing
`lstk aws` commands for Glue, S3, IAM, and ECS stay unchanged.

> [!NOTE]
> `boto3`/`botocore` >= 1.38.0 (Dec 2026+) also switched Athena to `rest-json`,
> causing the same `unknown operation` error when the Streamlit app calls
> `StartQueryExecution`. `pyproject.toml` pins `boto3>=1.35.0,<1.38.0` so both
> local `uv run` and the Docker image use AWS JSON 1.1. If you see this error,
> stop Streamlit and run `uv sync` to update `.venv`.

### Hadoop 3.3.5 & Spark 3.5.9 download failures (`Connection refused`)

On the first Athena query, LocalStack downloads Hadoop 3.3.5 and Spark 3.5.9 in
the background. If the default Apache mirror (`mirror.lyrahosting.com`) or
`archive.apache.org` is unreachable from inside the container, LocalStack logs:

```text
WARN --- [  Thread-128] localstack.utils.archives  : Attempt 1. Failed to download archive from https://archive.apache.org/dist/hadoop/common/hadoop-3.3.5/hadoop-3.3.5.tar.gz: ... (Caused by NewConnectionError("HTTPSConnection(host='archive.apache.org', port=443): Failed to establish a new connection: [Errno 111] Connection refused"))
ERROR --- [  Thread-128] l.p.c.s.athena.provider    : Athena error for query ...: Installation of hadoop 3.3.5 failed.
```

Or for Spark (`spark-3.5.9` is only on `archive.apache.org`, while `dlcdn.apache.org` serves `spark-3.5.10`):

```text
WARN --- [    Thread-6] localstack.utils.archives  : Attempt 1. Failed to download archive from https://archive.apache.org/dist/spark/spark-3.5.9/spark-3.5.9-bin-without-hadoop.tgz: ... (Caused by NewConnectionError("HTTPSConnection(host='archive.apache.org', port=443): Failed to establish a new connection: [Errno 111] Connection refused"))
ERROR --- [    Thread-6] l.p.c.s.athena.provider    : Athena error for query ...: Installation of spark 3.5.9 failed.
```

Point both Hadoop and Spark download URLs in the running `localstack-aws`
container to `https://dlcdn.apache.org/` and restart LocalStack (use
`MSYS_NO_PATHCONV=1` in Git Bash on Windows so paths are not rewritten):

```bash
MSYS_NO_PATHCONV=1 docker exec localstack-aws sh -c "sed -i 's#https://mirror.lyrahosting.com/apache/hadoop/common/#https://dlcdn.apache.org/hadoop/common/#g; s#https://archive.apache.org/dist/hadoop/common/#https://dlcdn.apache.org/hadoop/common/#g' /opt/code/localstack/.venv/lib/python3.13/site-packages/localstack/lpm/installers/bigdata.py /opt/code/localstack/.venv/lib/python3.13/site-packages/localstack/pro/core/packages/hadoop.py"

MSYS_NO_PATHCONV=1 docker exec localstack-aws sh -c "sed -i 's#https://archive.apache.org/dist/spark/spark-{{ version }}/spark-{{ version }}-bin-without-hadoop.tgz#https://dlcdn.apache.org/spark/spark-3.5.10/spark-3.5.10-bin-without-hadoop.tgz#g; s#https://mirror.lyrahosting.com/apache/spark/spark-{{ version }}/spark-{{ version }}-bin-without-hadoop.tgz#https://dlcdn.apache.org/spark/spark-3.5.10/spark-3.5.10-bin-without-hadoop.tgz#g; s#https://archive.apache.org/dist/spark/spark-{version}/spark-{version}-bin-without-hadoop.tgz#https://dlcdn.apache.org/spark/spark-3.5.10/spark-3.5.10-bin-without-hadoop.tgz#g; s#https://mirror.lyrahosting.com/apache/spark/spark-{version}/spark-{version}-bin-without-hadoop.tgz#https://dlcdn.apache.org/spark/spark-3.5.10/spark-3.5.10-bin-without-hadoop.tgz#g' /opt/code/localstack/.venv/lib/python3.13/site-packages/localstack/lpm/installers/bigdata.py /opt/code/localstack/.venv/lib/python3.13/site-packages/localstack/pro/core/packages/spark.py"

docker restart localstack-aws
```

> [!NOTE]
> After `AWS athena.StartQueryExecution => 200`, the first query remains in
> `RUNNING` state with no further console logs for a few minutes while
> LocalStack finishes downloading `bigdata-jars` (such as
> `aws-java-sdk-bundle`), Spark, and Hive in the background. Avoid restarting
> the container during this step. Check progress and completion with:
> - `docker logs -f --tail 30 localstack-aws` (watch for errors or Hive startup)
> - `MSYS_NO_PATHCONV=1 docker exec localstack-aws ls -lh /var/lib/localstack/lib/` (done when `hadoop`, `spark`, and `hive` are all present)
> - `uvx --from "awscli<1.38.0" aws --endpoint-url=http://localhost:4566 athena get-query-execution --query-execution-id <QUERY_ID> --query "QueryExecution.Status"` (done when `State` is `SUCCEEDED`)

## 3. Run Locally

Because your Lab 5 Flask app is deployed to **LocalStack Lambda** (not running locally on port `8080`), **you must attach its Lambda Function URL** to `FLASK_API_URL` (or paste it into the **Flask API URL** field in the Streamlit sidebar) — otherwise `src/app.py` defaults to `http://localhost:8080` and Iris predictions will fail.

Retrieve your Lab 5 Lambda Function URL:
```bash
lstk aws lambda get-function-url-config --function-name flask-app --query FunctionUrl --output text
```

Then run Streamlit with `FLASK_API_URL` set to that URL:

**Bash / Git Bash:**
```bash
export AWS_ACCESS_KEY_ID=test \
  AWS_SECRET_ACCESS_KEY=test \
  AWS_DEFAULT_REGION=us-east-1 \
  ATHENA_DATABASE=streamlit_db \
  S3_BUCKET=streamlit-data \
  LAB6_BUCKET=mlops-housing-pipeline \
  FLASK_API_URL=http://<id>.lambda-url.us-east-1.localhost.localstack.cloud:4566 \
  VLLM_BASE_URL=http://localhost:8000

uv run streamlit run src/app.py
```

**PowerShell (Windows):**
```powershell
$env:AWS_ACCESS_KEY_ID="test"
$env:AWS_SECRET_ACCESS_KEY="test"
$env:AWS_DEFAULT_REGION="us-east-1"
$env:ATHENA_DATABASE="streamlit_db"
$env:S3_BUCKET="streamlit-data"
$env:LAB6_BUCKET="mlops-housing-pipeline"
$env:FLASK_API_URL="http://<id>.lambda-url.us-east-1.localhost.localstack.cloud:4566"
$env:VLLM_BASE_URL="http://localhost:8000"

uv run streamlit run src/app.py
```

## 4. Deploy to LocalStack ECS (Fargate)

Build & push image:
```bash
docker build --platform linux/amd64 -t mlops-dashboard:latest .
lstk aws ecr create-repository --repository-name mlops-dashboard-repo
docker tag mlops-dashboard:latest \
  000000000000.dkr.ecr.us-east-1.localhost.localstack.cloud:4566/mlops-dashboard-repo:latest
docker push \
  000000000000.dkr.ecr.us-east-1.localhost.localstack.cloud:4566/mlops-dashboard-repo:latest
```

Create IAM role with S3 + Athena + Glue permissions:
```bash
lstk aws iam create-role \
  --role-name mlops-dashboard-ecs-role \
  --assume-role-policy-document \
  "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",\"Principal\":{\"Service\":\"ecs-tasks.amazonaws.com\"},\"Action\":\"sts:AssumeRole\"}]}"

lstk aws iam put-role-policy \
  --role-name mlops-dashboard-ecs-role \
  --policy-name athena-glue-s3-access \
  --policy-document \
  "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",\"Action\":[\"s3:GetObject\",\"s3:PutObject\",\"s3:ListBucket\",\"s3:GetBucketLocation\"],\"Resource\":[\"arn:aws:s3:::streamlit-data\",\"arn:aws:s3:::streamlit-data/*\",\"arn:aws:s3:::mlops-housing-pipeline\",\"arn:aws:s3:::mlops-housing-pipeline/*\"]},{\"Effect\":\"Allow\",\"Action\":[\"athena:StartQueryExecution\",\"athena:GetQueryExecution\",\"athena:GetQueryResults\"],\"Resource\":\"*\"},{\"Effect\":\"Allow\",\"Action\":[\"glue:GetDatabase\",\"glue:GetTable\",\"glue:GetTables\",\"glue:GetPartitions\"],\"Resource\":\"*\"}]}"
```

Create cluster, register task definition (replace `<id>` in `FLASK_API_URL` with your Lab 5 Lambda Function URL from Section 3), and create service:
```bash
lstk aws ecs create-cluster --cluster-name mlops-dashboard-cluster

lstk aws ecs register-task-definition \
  --family mlops-dashboard-task \
  --network-mode awsvpc \
  --requires-compatibilities FARGATE \
  --cpu 512 \
  --memory 1024 \
  --execution-role-arn arn:aws:iam::000000000000:role/mlops-dashboard-ecs-role \
  --task-role-arn arn:aws:iam::000000000000:role/mlops-dashboard-ecs-role \
  --container-definitions '[
    {
      "name": "mlops-dashboard",
      "image": "000000000000.dkr.ecr.us-east-1.localhost.localstack.cloud:4566/mlops-dashboard-repo:latest",
      "essential": true,
      "portMappings": [
        {"containerPort": 8501, "protocol": "tcp"}
      ],
      "environment": [
        {"name": "S3_BUCKET", "value": "streamlit-data"},
        {"name": "LAB6_BUCKET", "value": "mlops-housing-pipeline"},
        {"name": "ATHENA_DATABASE", "value": "streamlit_db"},
        {"name": "ATHENA_OUTPUT", "value": "s3://streamlit-data/athena-results/"},
        {"name": "FLASK_API_URL", "value": "http://<id>.lambda-url.us-east-1.localhost.localstack.cloud:4566"},
        {"name": "VLLM_BASE_URL", "value": "http://host.docker.internal:8000"},
        {"name": "AWS_ENDPOINT_URL", "value": "http://localhost.localstack.cloud:4566"},
        {"name": "AWS_ACCESS_KEY_ID", "value": "test"},
        {"name": "AWS_SECRET_ACCESS_KEY", "value": "test"},
        {"name": "AWS_DEFAULT_REGION", "value": "us-east-1"}
      ]
    }
  ]'

lstk aws ec2 describe-subnets --query "Subnets[0].SubnetId" --output text
lstk aws ecs create-service \
  --cluster mlops-dashboard-cluster \
  --service-name mlops-dashboard-service \
  --task-definition mlops-dashboard-task \
  --desired-count 1 \
  --launch-type FARGATE \
  --network-configuration "awsvpcConfiguration={subnets=[YOUR_SUBNET_ID],assignPublicIp=ENABLED}"
```

## 5. Cleanup

```bash
lstk aws ecs update-service \
  --cluster mlops-dashboard-cluster \
  --service mlops-dashboard-service \
  --desired-count 0
lstk aws ecs delete-service \
  --cluster mlops-dashboard-cluster \
  --service mlops-dashboard-service \
  --force
lstk aws ecs delete-cluster \
  --cluster mlops-dashboard-cluster
lstk aws ecr delete-repository \
  --repository-name mlops-dashboard-repo \
  --force
lstk aws glue delete-database \
  --name streamlit_db
lstk aws s3 rb s3://streamlit-data \
  --force
lstk aws iam delete-role-policy \
  --role-name mlops-dashboard-ecs-role \
  --policy-name athena-glue-s3-access
lstk aws iam delete-role \
  --role-name mlops-dashboard-ecs-role
```

