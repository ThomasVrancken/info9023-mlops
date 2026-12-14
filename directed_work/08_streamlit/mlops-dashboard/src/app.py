import io
import os
import re

import matplotlib.pyplot as plt
import pandas as pd
import requests
import seaborn as sns
import streamlit as st
from botocore.exceptions import BotoCoreError, ClientError
from sklearn.preprocessing import MinMaxScaler, OneHotEncoder, StandardScaler

from aws_clients import (
    ATHENA_DATABASE,
    LAB6_BUCKET,
    S3_BUCKET,
    load_optional_json_from_s3,
    query_athena,
    read_s3_bytes,
)

FLASK_API_URL = os.getenv("FLASK_API_URL", "http://localhost:8080")
VLLM_BASE_URL = os.getenv("VLLM_BASE_URL", "http://localhost:8000")
VLLM_MODEL = os.getenv("VLLM_MODEL", "Qwen/Qwen3.5-4B")
VLLM_API_KEY = os.getenv("VLLM_API_KEY", "EMPTY")
EXTRA_METRICS_KEY = os.getenv("EXTRA_METRICS_KEY", "extras/metrics.json")

st.set_page_config(page_title="MLOps Lab 8 Dashboard", layout="wide")


def apply_theme(theme: str) -> None:
    if theme == "Dark":
        sns.set(style="ticks", context="talk")
        plt.style.use("dark_background")
    else:
        sns.set_style("whitegrid")
        plt.style.use("default")


# ---------------------------------------------------------------------------
# Page 1: Athena + Glue Data Dashboard (with dynamic sidebar filters)
# ---------------------------------------------------------------------------
def render_dashboard(theme: str) -> None:
    st.title("Data Visualization Dashboard")
    st.caption(
        f"Data source: AWS Athena (`{ATHENA_DATABASE}`) backed by Glue Data Catalog & private S3 (`{S3_BUCKET}`)"
    )

    apply_theme(theme)

    dataset = st.sidebar.selectbox(
        "Select dataset",
        [
            "California House Price",
            "S&P 500 stock data",
            "Iris dataset",
            "Wine Quality",
        ],
    )

    extra_metrics = None
    try:
        extra_metrics = load_optional_json_from_s3(S3_BUCKET, EXTRA_METRICS_KEY)
    except (ClientError, BotoCoreError):
        pass

    if extra_metrics:
        with st.sidebar.expander("Lab 6 Metrics (private S3)"):
            st.json(extra_metrics)

    table_map = {
        "California House Price": "housing",
        "S&P 500 stock data": "stocks",
        "Iris dataset": "iris",
        "Wine Quality": "wine",
    }

    try:
        df = query_athena(f"SELECT * FROM {table_map[dataset]}")
    except Exception as exc:
        st.error(
            f"Could not query Athena table `{ATHENA_DATABASE}.{table_map[dataset]}`.\n\n"
            f"Make sure LocalStack Pro, Glue database, and Athena tables are set up (`LOCALSTACK.md`).\n\n"
            f"Details: {exc}"
        )
        return

    if dataset == "California House Price":
        proximities = sorted(df["ocean_proximity"].dropna().unique().tolist())
        selected_prox = st.sidebar.multiselect(
            "Ocean proximity", proximities, default=proximities
        )
        min_val = int(df["median_house_value"].min())
        max_val = int(df["median_house_value"].max())
        val_range = st.sidebar.slider(
            "Median house value range", min_val, max_val, (min_val, max_val)
        )

        filtered = df[
            df["ocean_proximity"].isin(selected_prox)
            & df["median_house_value"].between(val_range[0], val_range[1])
        ].copy()

        color_map = {
            "NEAR BAY": "#a6cee3",
            "INLAND": "#b2df8a",
            "NEAR OCEAN": "#fb9a99",
            "ISLAND": "#fdbf6f",
            "<1H OCEAN": "#cab2d6",
        }
        if not filtered.empty:
            scaler = MinMaxScaler(feature_range=(1, 100))
            filtered["size"] = scaler.fit_transform(filtered[["median_house_value"]])
            filtered["color"] = filtered["ocean_proximity"].map(color_map)

        st.metric("Matching rows", f"{len(filtered):,}")
        st.dataframe(filtered.head(100), use_container_width=True)

        if not filtered.empty:
            fig, ax = plt.subplots()
            sns.histplot(
                filtered["median_house_value"], bins=50, ax=ax, edgecolor="black"
            )
            ax.set_xlabel("Median House Value")
            ax.set_ylabel("Number of Houses")
            ax.set_title("Histogram of Median House Values")
            st.pyplot(fig)

            st.map(
                filtered,
                latitude="latitude",
                longitude="longitude",
                size="size",
                color="color",
            )

    elif dataset == "S&P 500 stock data":
        name_col = "Name" if "Name" in df.columns else "name"
        symbols = sorted(df[name_col].dropna().unique().tolist())
        stock_symbol = st.sidebar.selectbox("Select stock symbol", symbols)
        stock_data = df[df[name_col] == stock_symbol].copy()
        stock_data["date"] = pd.to_datetime(stock_data["date"])
        stock_data = stock_data.sort_values("date")

        min_date = stock_data["date"].min().date()
        max_date = stock_data["date"].max().date()
        date_range = st.sidebar.date_input(
            "Date range", value=(min_date, max_date), min_value=min_date, max_value=max_date
        )
        if isinstance(date_range, (list, tuple)) and len(date_range) == 2:
            stock_data = stock_data[
                stock_data["date"].dt.date.between(date_range[0], date_range[1])
            ]

        st.metric("Trading days", f"{len(stock_data):,}")
        st.dataframe(stock_data, use_container_width=True)
        if not stock_data.empty:
            st.line_chart(stock_data.set_index("date")["close"])
            st.scatter_chart(stock_data[["close", "volume"]])

    elif dataset == "Iris dataset":
        species_col = "species" if "species" in df.columns else df.columns[-1]
        all_species = sorted(df[species_col].dropna().unique().tolist())
        selected_species = st.sidebar.multiselect(
            "Species filter", all_species, default=all_species
        )
        filtered = df[df[species_col].isin(selected_species)].copy()

        st.metric("Samples", f"{len(filtered):,}")
        st.dataframe(filtered, use_container_width=True)

        if not filtered.empty:
            numeric_cols = [
                c
                for c in filtered.select_dtypes(include="number").columns
                if c.lower() != "id"
            ]
            pair_fig = sns.pairplot(
                filtered[numeric_cols + [species_col]], hue=species_col
            )
            pair_fig.fig.suptitle("Iris Feature Pair Plot by Species", y=1.02)
            st.pyplot(pair_fig.fig)

            selected_feature = st.selectbox(
                "Select feature for violin plot", numeric_cols
            )
            fig, ax = plt.subplots()
            sns.violinplot(data=filtered, x=species_col, y=selected_feature, ax=ax)
            ax.set_title(f"{selected_feature} Distribution by Species")
            st.pyplot(fig)

    elif dataset == "Wine Quality":
        min_q = int(df["quality"].min())
        max_q = int(df["quality"].max())
        q_range = st.sidebar.slider("Quality rating range", min_q, max_q, (min_q, max_q))
        filtered = df[df["quality"].between(q_range[0], q_range[1])].copy()

        st.metric("Wine samples", f"{len(filtered):,}")
        st.dataframe(filtered.head(100), use_container_width=True)

        if not filtered.empty:
            fig_count, ax_count = plt.subplots()
            sns.countplot(data=filtered, x="quality", ax=ax_count)
            ax_count.set_xlabel("Wine Quality")
            ax_count.set_ylabel("Count")
            ax_count.set_title("Distribution of Wine Quality Ratings")
            st.pyplot(fig_count)

            fig_corr, ax_corr = plt.subplots(figsize=(10, 8))
            sns.heatmap(
                filtered.corr(numeric_only=True),
                annot=True,
                fmt=".2f",
                cmap="coolwarm",
                ax=ax_corr,
            )
            ax_corr.set_title("Wine Quality Feature Correlation Heatmap")
            st.pyplot(fig_corr)


# ---------------------------------------------------------------------------
# Page 2: Lab 4 Flask API (Iris live predictions)
# ---------------------------------------------------------------------------
def render_iris_api() -> None:
    st.title("Iris Classifier (Lab 4 Flask API)")
    api_url = st.sidebar.text_input("Flask API URL", value=FLASK_API_URL).rstrip("/")

    with st.form("iris_predict_form"):
        col1, col2 = st.columns(2)
        with col1:
            sepal_length = st.number_input("Sepal length (cm)", value=5.1, step=0.1)
            sepal_width = st.number_input("Sepal width (cm)", value=3.5, step=0.1)
        with col2:
            petal_length = st.number_input("Petal length (cm)", value=1.4, step=0.1)
            petal_width = st.number_input("Petal width (cm)", value=0.2, step=0.1)
        submitted = st.form_submit_button("Predict")

    if submitted:
        payload = {
            "sepal_length": float(sepal_length),
            "sepal_width": float(sepal_width),
            "petal_length": float(petal_length),
            "petal_width": float(petal_width),
        }
        try:
            resp = requests.post(f"{api_url}/predict", json=payload, timeout=10)
            resp.raise_for_status()
            result = resp.json()
            st.success(f"Predicted species: **{result['class_name']}** (class `{result['prediction']}`)")
            st.bar_chart(result["probabilities"])
        except Exception as exc:
            st.error(f"Failed to call Flask API at `{api_url}/predict`: {exc}")

    st.subheader("Past predictions")
    if st.button("Refresh history"):
        st.rerun()
    try:
        hist_resp = requests.get(f"{api_url}/past_predictions", timeout=5)
        hist_resp.raise_for_status()
        history = hist_resp.json()
        if history:
            st.dataframe(pd.DataFrame(history), use_container_width=True)
        else:
            st.info("No past predictions yet.")
    except Exception as exc:
        st.warning(f"Could not fetch prediction history from `{api_url}/past_predictions`: {exc}")


# ---------------------------------------------------------------------------
# Page 3: Lab 6 House Price Model (PyTorch checkpoint from Private S3)
# ---------------------------------------------------------------------------
@st.cache_resource
def load_lab6_artifacts(bucket: str):
    import torch
    import torch.nn as nn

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

    raw_bytes = read_s3_bytes(bucket, "ingested/data.parquet")
    df = pd.read_parquet(io.BytesIO(raw_bytes))
    target_col = "price"
    num_cols = (
        df.select_dtypes(include=["int64", "float64"]).columns.drop(target_col).tolist()
    )
    cat_cols = df.select_dtypes(include=["object", "category"]).columns.tolist()

    scaler = StandardScaler().fit(df[num_cols])
    encoder = OneHotEncoder(sparse_output=False, drop="first").fit(df[cat_cols])

    model_bytes = read_s3_bytes(bucket, "models/model.pt")
    checkpoint = torch.load(io.BytesIO(model_bytes), weights_only=True)
    model = HousePriceMLP(
        input_size=checkpoint["input_size"],
        hidden_size=checkpoint["hidden_size"],
    )
    model.load_state_dict(checkpoint["state_dict"])
    model.eval()

    return model, scaler, encoder, num_cols, cat_cols


def render_lab6_house_price() -> None:
    st.title("House Price Predictor (Lab 6 PyTorch Model)")
    bucket = st.sidebar.text_input("Lab 6 S3 bucket", value=LAB6_BUCKET)

    metrics = None
    try:
        metrics = load_optional_json_from_s3(bucket, "reports/metrics.json")
    except Exception:
        pass
    if metrics:
        c1, c2, c3 = st.columns(3)
        c1.metric("MSE", f"{metrics['mse']:,.2f}")
        c2.metric("RMSE", f"{metrics['rmse']:,.2f}")
        c3.metric("R²", f"{metrics['r2']:.4f}")

    with st.form("house_price_form"):
        c1, c2, c3 = st.columns(3)
        with c1:
            area = st.number_input("Area (sq ft)", min_value=500, max_value=20000, value=5000, step=100)
            bedrooms = st.number_input("Bedrooms", min_value=1, max_value=10, value=3)
            bathrooms = st.number_input("Bathrooms", min_value=1, max_value=6, value=2)
            stories = st.number_input("Stories", min_value=1, max_value=4, value=2)
        with c2:
            parking = st.number_input("Parking spaces", min_value=0, max_value=4, value=1)
            mainroad = st.selectbox("Main road", ["yes", "no"])
            guestroom = st.selectbox("Guest room", ["no", "yes"])
            basement = st.selectbox("Basement", ["no", "yes"])
        with c3:
            hotwaterheating = st.selectbox("Hot water heating", ["no", "yes"])
            airconditioning = st.selectbox("Air conditioning", ["yes", "no"])
            prefarea = st.selectbox("Preferred area", ["no", "yes"])
            furnishingstatus = st.selectbox(
                "Furnishing status", ["furnished", "semi-furnished", "unfurnished"]
            )
        submitted = st.form_submit_button("Predict price")

    if submitted:
        try:
            import torch

            model, scaler, encoder, num_cols, cat_cols = load_lab6_artifacts(bucket)
            row = {
                "area": area,
                "bedrooms": bedrooms,
                "bathrooms": bathrooms,
                "stories": stories,
                "parking": parking,
                "mainroad": mainroad,
                "guestroom": guestroom,
                "basement": basement,
                "hotwaterheating": hotwaterheating,
                "airconditioning": airconditioning,
                "prefarea": prefarea,
                "furnishingstatus": furnishingstatus,
            }
            sample_df = pd.DataFrame([row])
            x_num = pd.DataFrame(
                scaler.transform(sample_df[num_cols]), columns=num_cols
            )
            x_cat = pd.DataFrame(
                encoder.transform(sample_df[cat_cols]),
                columns=encoder.get_feature_names_out(cat_cols),
            )
            x_all = pd.concat([x_num, x_cat], axis=1).values.astype("float32")
            with torch.no_grad():
                pred = float(model(torch.tensor(x_all)).item())
            st.success(f"Predicted house price: **${pred:,.2f}**")
        except Exception as exc:
            st.error(
                f"Failed to load/run Lab 6 model from `s3://{bucket}/models/model.pt`.\n\n"
                f"Ensure the Lab 6 pipeline has been executed in LocalStack.\n\nDetails: {exc}"
            )


# ---------------------------------------------------------------------------
# Page 4: vLLM Chatbot (Lab 7 OpenAI-compatible server)
# ---------------------------------------------------------------------------
def _split_thinking(content: str | None) -> tuple[str | None, str]:
    if not content:
        return None, ""
    match = re.match(r"^\s*<think>(.*?)</think>\s*(.*)$", content, flags=re.DOTALL)
    if match:
        return match.group(1).strip(), match.group(2).strip()
    return None, content


def render_vllm_chatbot() -> None:
    st.title("vLLM Chatbot (Lab 7)")

    base_url = st.sidebar.text_input("vLLM base URL", value=VLLM_BASE_URL).rstrip("/")
    model_name = st.sidebar.text_input("Model name", value=VLLM_MODEL)
    api_key = st.sidebar.text_input("API key", value=VLLM_API_KEY, type="password")
    system_prompt = st.sidebar.text_area(
        "System prompt", value="You are a helpful MLOps assistant."
    )
    temperature = st.sidebar.slider("Temperature", 0.0, 1.5, 0.7, 0.05)
    max_tokens = st.sidebar.slider("Max tokens", 64, 2048, 512, 64)

    if st.sidebar.button("Clear chat"):
        st.session_state.pop("chat_messages", None)
        st.rerun()

    if "chat_messages" not in st.session_state:
        st.session_state["chat_messages"] = []

    for msg in st.session_state["chat_messages"]:
        with st.chat_message(msg["role"]):
            if msg["role"] == "assistant":
                thinking, answer = _split_thinking(msg["content"])
                if thinking:
                    with st.expander("Reasoning (<think>)"):
                        st.markdown(thinking)
                st.markdown(answer)
            else:
                st.markdown(msg["content"])

    user_prompt = st.chat_input("Ask the vLLM model anything...")
    if not user_prompt:
        return

    st.session_state["chat_messages"].append({"role": "user", "content": user_prompt})
    with st.chat_message("user"):
        st.markdown(user_prompt)

    messages_payload = []
    if system_prompt.strip():
        messages_payload.append({"role": "system", "content": system_prompt.strip()})
    messages_payload.extend(st.session_state["chat_messages"])

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "model": model_name,
        "messages": messages_payload,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }

    with st.chat_message("assistant"):
        with st.spinner("Generating response from vLLM..."):
            try:
                resp = requests.post(
                    f"{base_url}/v1/chat/completions",
                    headers=headers,
                    json=payload,
                    timeout=120,
                )
                resp.raise_for_status()
                msg_obj = resp.json()["choices"][0]["message"]
                content = msg_obj.get("content") or ""
                reasoning = msg_obj.get("reasoning") or msg_obj.get("reasoning_content")
                if reasoning and "<think>" not in content:
                    reply = f"<think>{reasoning}</think>\n{content}".strip()
                else:
                    reply = content
            except Exception as exc:
                st.error(
                    f"Could not reach vLLM server at `{base_url}/v1/chat/completions`: {exc}"
                )
                return

        thinking, answer = _split_thinking(reply)
        if thinking:
            with st.expander("Reasoning (<think>)"):
                st.markdown(thinking)
        st.markdown(answer)

    st.session_state["chat_messages"].append({"role": "assistant", "content": reply})


# ---------------------------------------------------------------------------
# Sidebar navigation
# ---------------------------------------------------------------------------
page = st.sidebar.radio(
    "Navigation",
    [
        "Data Dashboard",
        "Iris API (Lab 4)",
        "House Price Model (Lab 6)",
        "vLLM Chatbot (Lab 7)",
    ],
)
theme = st.sidebar.selectbox("Chart theme", ["Dark", "Light"])

if page == "Data Dashboard":
    render_dashboard(theme)
elif page == "Iris API (Lab 4)":
    render_iris_api()
elif page == "House Price Model (Lab 6)":
    render_lab6_house_price()
else:
    render_vllm_chatbot()

