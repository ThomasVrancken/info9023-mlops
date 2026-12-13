import base64
import io
import json
import math
import os
import boto3
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
import torch
from sklearn.metrics import mean_squared_error, r2_score
from sklearn.model_selection import train_test_split
from train import HousePriceMLP

BUCKET = os.environ.get("BUCKET_NAME", "mlops-housing-pipeline")
ENDPOINT_URL = os.environ.get("AWS_ENDPOINT_URL", "http://localhost:4566")


def build_html_report(y_true, y_pred, metrics):
    residuals = y_true - y_pred

    fig, axes = plt.subplots(1, 2, figsize=(12, 5))

    axes[0].scatter(y_true, y_pred, alpha=0.6, edgecolors="k", linewidth=0.5)
    min_val = min(y_true.min(), y_pred.min())
    max_val = max(y_true.max(), y_pred.max())
    axes[0].plot([min_val, max_val], [min_val, max_val], "r--", lw=1.5)
    axes[0].set_title("Actual vs Predicted Price")
    axes[0].set_xlabel("Actual Price")
    axes[0].set_ylabel("Predicted Price")

    axes[1].hist(residuals, bins=20, edgecolor="k", alpha=0.75)
    axes[1].axvline(0, color="r", linestyle="--", lw=1.5)
    axes[1].set_title("Residuals Distribution")
    axes[1].set_xlabel("Residual (Actual - Predicted)")
    axes[1].set_ylabel("Count")

    plt.tight_layout()
    img_buf = io.BytesIO()
    fig.savefig(img_buf, format="png", dpi=120)
    plt.close(fig)
    img_b64 = base64.b64encode(img_buf.getvalue()).decode("ascii")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>House Price Evaluation Report</title>
  <style>
    body {{ font-family: system-ui, sans-serif; max-width: 960px; margin: 2rem auto; padding: 0 1rem; color: #1f2937; }}
    h1 {{ margin-bottom: 1rem; }}
    .metrics {{ display: flex; gap: 1rem; margin-bottom: 1.5rem; }}
    .card {{ flex: 1; background: #f3f4f6; border-radius: 8px; padding: 1rem; }}
    .label {{ font-size: 0.85rem; color: #6b7280; }}
    .value {{ font-size: 1.4rem; font-weight: 600; margin-top: 0.25rem; }}
    img {{ width: 100%; border: 1px solid #e5e7eb; border-radius: 8px; }}
  </style>
</head>
<body>
  <h1>House Price Model Evaluation Report</h1>
  <div class="metrics">
    <div class="card"><div class="label">MSE</div><div class="value">{metrics["mse"]:,.2f}</div></div>
    <div class="card"><div class="label">RMSE</div><div class="value">{metrics["rmse"]:,.2f}</div></div>
    <div class="card"><div class="label">R&sup2;</div><div class="value">{metrics["r2"]:.4f}</div></div>
  </div>
  <img src="data:image/png;base64,{img_b64}" alt="Evaluation Plots" />
</body>
</html>"""


def handler(event, context):
    event = event or {}
    hp = event.get("hyperparameters", {})
    test_size = float(hp.get("test_size", 0.2))
    random_state = int(hp.get("random_state", 42))

    s3 = boto3.client("s3", endpoint_url=ENDPOINT_URL)

    data_obj = s3.get_object(Bucket=BUCKET, Key="preprocessed/data.parquet")
    df = pd.read_parquet(io.BytesIO(data_obj["Body"].read()))
    X = df.drop(columns=["price"]).values.astype("float32")
    y = df["price"].values.astype("float32").reshape(-1, 1)
    _, X_val, _, y_val = train_test_split(
        X, y, test_size=test_size, random_state=random_state
    )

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

    mse = float(mean_squared_error(y_val, preds))
    metrics = {
        "mse": mse,
        "rmse": float(math.sqrt(mse)),
        "r2": float(r2_score(y_val, preds)),
    }
    s3.put_object(
        Bucket=BUCKET,
        Key="reports/metrics.json",
        Body=json.dumps(metrics, indent=2),
        ContentType="application/json",
    )

    html = build_html_report(y_val.ravel(), preds.ravel(), metrics)
    s3.put_object(
        Bucket=BUCKET,
        Key="reports/evaluation.html",
        Body=html.encode("utf-8"),
        ContentType="text/html; charset=utf-8",
    )

    return {
        "status": "evaluated",
        "metrics": metrics,
        "html_report": "reports/evaluation.html",
    }