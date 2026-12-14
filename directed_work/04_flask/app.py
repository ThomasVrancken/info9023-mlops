import pickle
from pathlib import Path
from flask import Flask, jsonify, render_template, request

app = Flask(__name__)

MODEL_PATH = Path(__file__).parent / "model.pkl"
CLASS_NAMES = ["setosa", "versicolor", "virginica"]
FEATURE_NAMES = ["sepal_length", "sepal_width", "petal_length", "petal_width"]

with MODEL_PATH.open("rb") as f:
    model = pickle.load(f)

past_predictions = []
_next_id = 1


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def parse_features(data: dict) -> tuple[list[float] | None, str | None]:
    """Extract and validate 4 numeric Iris features from request JSON."""
    if not isinstance(data, dict):
        return None, "Request body must be a JSON object."

    if "features" in data:
        raw = data["features"]
        if not isinstance(raw, list) or len(raw) != 4:
            return None, "'features' must be a list of 4 numbers."
        if not all(_is_number(v) for v in raw):
            return None, "All elements in 'features' must be numbers."
        return [float(v) for v in raw], None

    if all(name in data for name in FEATURE_NAMES):
        raw = [data[name] for name in FEATURE_NAMES]
        if not all(_is_number(v) for v in raw):
            return None, "All feature fields must be numbers."
        return [float(v) for v in raw], None

    return (
        None,
        "Provide either 'features': [4 numbers] or all of "
        f"{FEATURE_NAMES}.",
    )


def run_prediction(features: list[float]) -> tuple[int, str, dict[str, float]]:
    """Run model inference and return (class_index, class_name, probabilities)."""
    pred_idx = int(model.predict([features])[0])
    probs = model.predict_proba([features])[0]
    probabilities = {
        name: round(float(prob), 4) for name, prob in zip(CLASS_NAMES, probs)
    }
    return pred_idx, CLASS_NAMES[pred_idx], probabilities


@app.route("/", methods=["GET"])
def index():
    return render_template("index.html")


@app.route("/predict", methods=["POST"])
def predict():
    global _next_id
    data = request.get_json(silent=True)
    if data is None:
        return jsonify({"error": "Invalid or missing JSON payload."}), 400

    features, error = parse_features(data)
    if error:
        return jsonify({"error": error}), 400

    pred_idx, class_name, probabilities = run_prediction(features)
    record = {
        "id": _next_id,
        "features": features,
        "prediction": pred_idx,
        "class_name": class_name,
        "probabilities": probabilities,
    }
    _next_id += 1
    past_predictions.append(record)
    return jsonify(record), 200


@app.route("/past_predictions", methods=["GET"])
def get_past_predictions():
    return jsonify(past_predictions), 200


@app.route("/past_predictions/<int:prediction_id>", methods=["PUT"])
def update_past_prediction(prediction_id: int):
    record = next(
        (item for item in past_predictions if item["id"] == prediction_id),
        None,
    )
    if record is None:
        return jsonify({"error": f"Prediction {prediction_id} not found."}), 404

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid or missing JSON payload."}), 400

    updated = False

    if "features" in data or any(name in data for name in FEATURE_NAMES):
        features, error = parse_features(data)
        if error:
            return jsonify({"error": error}), 400
        pred_idx, class_name, probabilities = run_prediction(features)
        record["features"] = features
        record["prediction"] = pred_idx
        record["class_name"] = class_name
        record["probabilities"] = probabilities
        updated = True

    if "prediction" in data:
        pred = data["prediction"]
        if isinstance(pred, bool) or not isinstance(pred, int) or pred not in range(len(CLASS_NAMES)):
            return jsonify({"error": f"'prediction' must be an integer in 0..{len(CLASS_NAMES) - 1}."}), 400
        record["prediction"] = pred
        record["class_name"] = CLASS_NAMES[pred]
        updated = True

    if "class_name" in data:
        cname = data["class_name"]
        if cname not in CLASS_NAMES:
            return jsonify({"error": f"'class_name' must be one of {CLASS_NAMES}."}), 400
        record["class_name"] = cname
        record["prediction"] = CLASS_NAMES.index(cname)
        updated = True

    if not updated:
        return jsonify({"error": "Provide 'features', 'prediction', or 'class_name' to update."}), 400

    return jsonify(record), 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080, debug=True)

