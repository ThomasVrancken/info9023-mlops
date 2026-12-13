import io
import os
import boto3
import matplotlib.pyplot as plt
import pandas as pd
import seaborn as sns
import streamlit as st
from sklearn.preprocessing import MinMaxScaler

# BUCKET = "https://storage.googleapis.com/YOUR_PROJECT_ID-streamlit-data"

# housing = pd.read_csv(f"{BUCKET}/housing.csv")
# iris = pd.read_csv(f"{BUCKET}/iris.csv")
# stocks = pd.read_csv(f"{BUCKET}/all_stocks_5yr.csv")
# wine = pd.read_csv(f"{BUCKET}/winequality-red.csv")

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

dataset = st.sidebar.selectbox(
    "Select dataset",
    [
        "California House Price",
        "S&P 500 stock data",
        "Iris dataset",
        "Wine Quality",
    ],
)
theme = st.sidebar.selectbox("Select theme", ["Dark", "Light"])

if theme == "Dark":
    sns.set(style="ticks", context="talk")
    plt.style.use("dark_background")
else:
    sns.set_style("whitegrid")
    plt.style.use("default")

color_map = {
    "NEAR BAY": "#a6cee3",
    "INLAND": "#b2df8a",
    "NEAR OCEAN": "#fb9a99",
    "ISLAND": "#fdbf6f",
    "<1H OCEAN": "#cab2d6",
}
scaler = MinMaxScaler(feature_range=(1, 100))
housing["size"] = scaler.fit_transform(housing[["median_house_value"]])
housing["color"] = housing["ocean_proximity"].map(color_map)

if dataset == "California House Price":
    st.write(housing)
    fig, ax = plt.subplots()
    sns.histplot(housing["median_house_value"], bins=50, ax=ax, edgecolor="black")
    ax.set_xlabel("Median House Value")
    ax.set_ylabel("Number of Houses")
    ax.set_title("Histogram of Median House Values")
    st.pyplot(fig)
    st.map(
        housing,
        latitude="latitude",
        longitude="longitude",
        size="size",
        color="color",
    )

elif dataset == "S&P 500 stock data":
    stock_symbol = st.selectbox("Select a stock symbol", stocks["Name"].unique())
    stock_data = stocks[stocks["Name"] == stock_symbol]
    st.write(stock_data)
    st.line_chart(stock_data["close"])
    st.scatter_chart(stock_data[["close", "volume"]])

elif dataset == "Iris dataset":
    st.write(iris)

    species_col = "species" if "species" in iris.columns else iris.columns[-1]
    pair_fig = sns.pairplot(iris, hue=species_col)
    pair_fig.fig.suptitle("Iris Feature Pair Plot by Species", y=1.02)
    st.pyplot(pair_fig.fig)

    numeric_cols = iris.select_dtypes(include="number").columns.tolist()
    selected_feature = st.selectbox("Select feature for distribution", numeric_cols)
    fig, ax = plt.subplots()
    sns.violinplot(data=iris, x=species_col, y=selected_feature, ax=ax)
    ax.set_title(f"{selected_feature} Distribution by Species")
    st.pyplot(fig)

elif dataset == "Wine Quality":
    st.write(wine)

    fig_count, ax_count = plt.subplots()
    sns.countplot(data=wine, x="quality", ax=ax_count)
    ax_count.set_xlabel("Wine Quality")
    ax_count.set_ylabel("Count")
    ax_count.set_title("Distribution of Wine Quality Ratings")
    st.pyplot(fig_count)

    fig_corr, ax_corr = plt.subplots(figsize=(10, 8))
    sns.heatmap(
        wine.corr(numeric_only=True),
        annot=True,
        fmt=".2f",
        cmap="coolwarm",
        ax=ax_corr,
    )
    ax_corr.set_title("Wine Quality Feature Correlation Heatmap")
    st.pyplot(fig_corr)

