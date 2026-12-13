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
    event = event or {}
    hp = event.get("hyperparameters", {})
    batch_size = int(hp.get("batch_size", 32))
    hidden_size = int(hp.get("hidden_size", 64))
    learning_rate = float(hp.get("learning_rate", 0.01))
    epochs = int(hp.get("epochs", 50))
    test_size = float(hp.get("test_size", 0.2))
    random_state = int(hp.get("random_state", 42))

    s3 = boto3.client("s3", endpoint_url=ENDPOINT_URL)
    obj = s3.get_object(Bucket=BUCKET, Key="preprocessed/data.parquet")
    df = pd.read_parquet(io.BytesIO(obj["Body"].read()))

    X = df.drop(columns=["price"]).values.astype("float32")
    y = df["price"].values.astype("float32").reshape(-1, 1)

    X_train, X_val, y_train, y_val = train_test_split(
        X, y, test_size=test_size, random_state=random_state
    )
    train_loader = DataLoader(
        TensorDataset(torch.tensor(X_train), torch.tensor(y_train)),
        batch_size=batch_size,
        shuffle=True,
    )

    input_size = X.shape[1]
    model = HousePriceMLP(input_size=input_size, hidden_size=hidden_size)
    optimizer = torch.optim.Adam(model.parameters(), lr=learning_rate)
    criterion = nn.MSELoss()

    for _ in range(epochs):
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

    return {
        "status": "trained",
        "s3_key": "models/model.pt",
        "hyperparameters": {
            "batch_size": batch_size,
            "hidden_size": hidden_size,
            "learning_rate": learning_rate,
            "epochs": epochs,
            "test_size": test_size,
            "random_state": random_state,
        },
    }