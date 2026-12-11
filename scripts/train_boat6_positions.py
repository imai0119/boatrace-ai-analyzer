import os
import json
import glob
import math
from datetime import datetime, timezone, timedelta
from collections import defaultdict

import numpy as np
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    roc_auc_score,
    average_precision_score,
    brier_score_loss,
    log_loss,
    precision_score,
    recall_score,
    f1_score,
    confusion_matrix,
)

RAW_DIR = "data/races"
OUTPUT = "data/boat6_position_model_report.json"
JST = timezone(timedelta(hours=9))

BOATS = ["1", "2", "3", "4", "5", "6"]

# 予測時点で取得できる情報だけを使用する
ENTRY_FIELDS = [
    "national_top_3_percent",
    "local_top_3_percent",
    "motor_top_3_percent",
    "boat_top_3_percent",
    "average_start_timing",
]

PREVIEW_FIELDS = [
    "course_number",
    "start_timing",
    "exhibition_time",
]

WEATHER_FIELDS = [
    "wind_speed",
    "wind_direction_number",
    "wave_height",
    "weather_number",
    "air_temperature",
    "water_temperature",
]

TARGETS = {
    "first": 1,
    "second": 2,
    "third": 3,
}


def number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        x = float(value)
        if math.isfinite(x):
            return x
    except (TypeError, ValueError):
        pass
    return None


def place_number(value):
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if text in {"1", "2", "3", "4", "5", "6"}:
        return int(text)
    return None


def normalize_date(value):
    if not value:
        return None

    text = str(value).strip().replace("/", "-")

    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass

    return None


def rows_by_boat(container):
    result = {}

    if isinstance(container, dict):
        items = container.items()
    elif isinstance(container, list):
        items = enumerate(container, start=1)
    else:
        return result

    for key, row in items:
        if not isinstance(row, dict):
            continue

        boat = str(row.get("entry_number", key)).strip()

        if boat in BOATS and boat not in result:
            result[boat] = row

    return result


def get_features(race):
    entries = race.get("racers")
    if not isinstance(entries, dict):
        return None

    entry_rows = rows_by_boat(entries)
    preview = race.get("preview")
    if not isinstance(preview, dict):
        preview = {}

    preview_rows = rows_by_boat(preview.get("racers"))

    if set(entry_rows) != set(BOATS):
        return None

    if set(preview_rows) != set(BOATS):
        return None

    features = {}

    # 6号艇自身の出走表・展示情報
    for field in ENTRY_FIELDS:
        features["boat6_" + field] = number(
            entry_rows["6"].get(field)
        )

    for field in PREVIEW_FIELDS:
        features["boat6_" + field] = number(
            preview_rows["6"].get(field)
        )

    # 相手5艇の平均・最高・最低値
    # 着順などのレース後情報は一切使わない
    opponent_sources = {
        **{
            field: [
                number(entry_rows[b].get(field))
                for b in BOATS if b != "6"
            ]
            for field in ENTRY_FIELDS
        },
        **{
            field: [
                number(preview_rows[b].get(field))
                for b in BOATS if b != "6"
            ]
            for field in PREVIEW_FIELDS
        },
    }

    for field, values in opponent_sources.items():
        valid = [v for v in values if v is not None]

        features["opponents_" + field + "_mean"] = (
            float(np.mean(valid)) if valid else None
        )
        features["opponents_" + field + "_max"] = (
            float(np.max(valid)) if valid else None
        )
        features["opponents_" + field + "_min"] = (
            float(np.min(valid)) if valid else None
        )

    # レース全体の気象情報
    for field in WEATHER_FIELDS:
        features["weather_" + field] = number(
            preview.get(field)
        )

    return features


def load_dataset():
    records = {}
    errors = []
    files = sorted(glob.glob(os.path.join(RAW_DIR, "*.json")))

    for path in files:
        try:
            with open(path, encoding="utf-8") as f:
                wrapper = json.load(f)

            data = wrapper.get("data", wrapper)
            if not isinstance(data, dict):
                continue

            stadiums = (
                data.get("programs", {})
                .get("stadiums", {})
            )

            if not isinstance(stadiums, dict):
                continue

            for stadium_key, stadium in stadiums.items():
                if not isinstance(stadium, dict):
                    continue

                stadium_no = number(
                    stadium.get("stadium_number", stadium_key)
                )
                if stadium_no is None:
                    continue

                races = stadium.get("races", {})
                if not isinstance(races, dict):
                    continue

                for race_key, race in races.items():
                    if not isinstance(race, dict):
                        continue

                    date = normalize_date(
                        race.get("date") or wrapper.get("date")
                    )
                    race_no = number(
                        race.get("race_number", race_key)
                    )

                    if date is None or race_no is None:
                        continue

                    key = (
                        date,
                        int(stadium_no),
                        int(race_no),
                    )

                    # 重複レースは後で全て除外する
                    records.setdefault(key, []).append(race)

        except Exception as exc:
            errors.append({
                "file": os.path.basename(path),
                "error": str(exc),
            })

    dataset = []
    duplicate_count = 0
    excluded_count = 0

    for key, race_versions in records.items():
        if len(race_versions) != 1:
            duplicate_count += 1
            continue

        race = race_versions[0]
        features = get_features(race)

        if features is None:
            excluded_count += 1
            continue

        # resultは正解ラベルの取得にだけ使用する
        result = race.get("result")
        if not isinstance(result, dict):
            excluded_count += 1
            continue

        result_rows = rows_by_boat(result.get("racers"))

        if set(result_rows) != set(BOATS):
            excluded_count += 1
            continue

        places = {
            boat: place_number(
                result_rows[boat].get("place_number")
            )
            for boat in BOATS
        }

        valid_places = list(places.values())

        # 1〜6着が重複なく揃ったレースだけを採用
        if (
            any(p is None for p in valid_places)
            or sorted(valid_places) != [1, 2, 3, 4, 5, 6]
        ):
            excluded_count += 1
            continue

        dataset.append({
            "date": key[0],
            "features": features,
            "labels": {
                name: int(places["6"] == target)
                for name, target in TARGETS.items()
            },
        })

    dataset.sort(key=lambda x: x["date"])

    return {
        "rows": dataset,
        "file_count": len(files),
        "duplicate_races": duplicate_count,
        "excluded_races": excluded_count,
        "errors": errors,
    }


def chronological_split(rows):
    dates = sorted(set(row["date"] for row in rows))

    if len(dates) < 3:
        raise ValueError("時系列分割に必要な開催日数が不足しています")

    train_end = max(1, int(len(dates) * 0.70))
    valid_end = max(train_end + 1, int(len(dates) * 0.85))
    valid_end = min(valid_end, len(dates) - 1)

    train_dates = set(dates[:train_end])
    valid_dates = set(dates[train_end:valid_end])
    test_dates = set(dates[valid_end:])

    train = [r for r in rows if r["date"] in train_dates]
    valid = [r for r in rows if r["date"] in valid_dates]
    test = [r for r in rows if r["date"] in test_dates]

    return train, valid, test


def evaluate_model(model, x, y):
    probabilities = model.predict_proba(x)[:, 1]
    predictions = (probabilities >= 0.5).astype(int)

    tn, fp, fn, tp = confusion_matrix(
        y, predictions, labels=[0, 1]
    ).ravel()

    return {
        "samples": len(y),
        "positive_samples": int(sum(y)),
        "positive_rate_percent": round(
            float(np.mean(y) * 100), 3
        ),
        "roc_auc": (
            round(float(roc_auc_score(y, probabilities)), 5)
            if len(set(y)) == 2 else None
        ),
        "pr_auc": (
            round(float(average_precision_score(y, probabilities)), 5)
            if len(set(y)) == 2 else None
        ),
        "brier_score": round(
            float(brier_score_loss(y, probabilities)), 5
        ),
        "log_loss": round(
            float(log_loss(y, probabilities, labels=[0, 1])), 5
        ),
        "precision_at_0_5": round(
            float(precision_score(y, predictions, zero_division=0)), 5
        ),
        "recall_at_0_5": round(
            float(recall_score(y, predictions, zero_division=0)), 5
        ),
        "f1_at_0_5": round(
            float(f1_score(y, predictions, zero_division=0)), 5
        ),
        "confusion_matrix": {
            "true_negative": int(tn),
            "false_positive": int(fp),
            "false_negative": int(fn),
            "true_positive": int(tp),
        },
        "mean_predicted_probability_percent": round(
            float(np.mean(probabilities) * 100), 3
        ),
    }


def train_one(name, train, valid, test, feature_names):
    x_train = [[r["features"][f] for f in feature_names] for r in train]
    x_valid = [[r["features"][f] for f in feature_names] for r in valid]
    x_test = [[r["features"][f] for f in feature_names] for r in test]

    y_train = [r["labels"][name] for r in train]
    y_valid = [r["labels"][name] for r in valid]
    y_test = [r["labels"][name] for r in test]

    if len(set(y_train)) != 2:
        raise ValueError(name + ": 学習データに正例・負例の両方が必要です")

    model = Pipeline([
        ("imputer", SimpleImputer(
            strategy="median",
            add_indicator=True
        )),
        ("scaler", StandardScaler()),
        ("classifier", LogisticRegression(
            max_iter=3000,
            random_state=42
        )),
    ])

    model.fit(x_train, y_train)

    return {
        "target": name,
        "target_definition": "6号艇が" + str(TARGETS[name]) + "着",
        "feature_count": len(feature_names),
        "train": evaluate_model(model, x_train, y_train),
        "validation": evaluate_model(model, x_valid, y_valid),
        "test": evaluate_model(model, x_test, y_test),
        "baseline_test_positive_rate_percent": round(
            float(np.mean(y_test) * 100), 3
        ),
        "model_type": "LogisticRegression",
        "threshold": 0.5,
    }


def main():
    loaded = load_dataset()
    rows = loaded["rows"]

    if len(rows) < 100:
        raise SystemExit(
            "学習対象レースが100件未満のため中止しました"
        )

    train, valid, test = chronological_split(rows)

    feature_names = sorted(rows[0]["features"].keys())

    reports = {}

    for name in TARGETS:
        reports[name] = train_one(
            name, train, valid, test, feature_names
        )

    report = {
        "generated_at": datetime.now(JST).isoformat(),
        "read_only_source": RAW_DIR,
        "model_purpose": "6号艇の1着・2着・3着を個別に予測する初期モデル",
        "dataset": {
            "source_file_count": loaded["file_count"],
            "eligible_races": len(rows),
            "duplicate_races_excluded": loaded["duplicate_races"],
            "other_races_excluded": loaded["excluded_races"],
            "date_from": rows[0]["date"],
            "date_to": rows[-1]["date"],
            "feature_count": len(feature_names),
            "feature_names": feature_names,
        },
        "split": {
            "method": "chronological",
            "train_races": len(train),
            "validation_races": len(valid),
            "test_races": len(test),
            "train_date_from": train[0]["date"],
            "train_date_to": train[-1]["date"],
            "validation_date_from": valid[0]["date"],
            "validation_date_to": valid[-1]["date"],
            "test_date_from": test[0]["date"],
            "test_date_to": test[-1]["date"],
        },
        "models": reports,
        "errors": loaded["errors"],
        "safety_notes": [
            "確定結果と払戻金は正解ラベルにのみ使用。",
            "予測特徴量にレース後情報は使用していない。",
            "重複レースは学習対象から除外。",
            "本レポートは検証用であり本番予想には未接続。",
            "確率の校正や実運用の有効性は別途検証が必要。",
        ],
    }

    os.makedirs("data", exist_ok=True)

    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("===== 6号艇ポジション別モデル学習 =====")
    print("対象レース:", len(rows))
    print("学習:", len(train))
    print("検証:", len(valid))
    print("最終テスト:", len(test))

    for name, result in reports.items():
        print(
            name,
            "ROC-AUC:", result["test"]["roc_auc"],
            "PR-AUC:", result["test"]["pr_auc"],
            "Brier:", result["test"]["brier_score"],
        )

    print("出力:", OUTPUT)


if __name__ == "__main__":
    main()
