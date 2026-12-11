
import os
import json
import math
from datetime import datetime, timezone, timedelta

import numpy as np
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline
from sklearn.linear_model import LogisticRegression

from train_boat6_positions import (
    TARGETS,
    load_dataset,
    chronological_split,
)

OUTPUT = "data/boat6_position_ranking_backtest.json"
JST = timezone(timedelta(hours=9))
TOP_RATES = (0.05, 0.10, 0.20)


def make_model():
    return Pipeline([
        ("imputer", SimpleImputer(strategy="median", add_indicator=True)),
        ("scaler", StandardScaler()),
        ("classifier", LogisticRegression(
            max_iter=3000,
            random_state=42
        )),
    ])


def matrix(rows, feature_names):
    return [
        [row["features"][field] for field in feature_names]
        for row in rows
    ]


def ranking_metrics(rows, probabilities, target, rate):
    count = len(rows)
    if count == 0:
        return {"selected_races": 0, "error": "対象データなし"}

    selected_count = max(1, int(math.ceil(count * rate)))
    order = sorted(
        range(count),
        key=lambda index: (-float(probabilities[index]), index)
    )
    selected = order[:selected_count]

    positives = sum(
        rows[index]["labels"][target]
        for index in selected
    )
    total_positives = sum(
        row["labels"][target] for row in rows
    )

    baseline_rate = total_positives / count
    selected_rate = positives / selected_count

    return {
        "selection_percent": round(rate * 100, 1),
        "selected_races": selected_count,
        "positive_races_in_selected": int(positives),
        "actual_hit_rate_percent": round(
            selected_rate * 100, 3
        ),
        "overall_hit_rate_percent": round(
            baseline_rate * 100, 3
        ),
        "lift_vs_overall": (
            round(selected_rate / baseline_rate, 3)
            if baseline_rate > 0 else None
        ),
        "recall_of_all_positive_races_percent": round(
            positives / total_positives * 100, 3
        ) if total_positives else None,
        "mean_predicted_probability_percent": round(
            float(np.mean([
                probabilities[index] for index in selected
            ])) * 100,
            3
        ),
    }


def evaluate_partition(model, rows, feature_names, target):
    x = matrix(rows, feature_names)
    probabilities = model.predict_proba(x)[:, 1]

    return {
        "samples": len(rows),
        "date_from": rows[0]["date"] if rows else None,
        "date_to": rows[-1]["date"] if rows else None,
        "overall_positive_rate_percent": round(
            float(np.mean([
                row["labels"][target] for row in rows
            ])) * 100,
            3
        ) if rows else None,
        "top_groups": {
            str(int(rate * 100)) + "_percent":
                ranking_metrics(rows, probabilities, target, rate)
            for rate in TOP_RATES
        },
    }


def main():
    loaded = load_dataset()
    rows = loaded["rows"]

    if len(rows) < 100:
        raise SystemExit(
            "学習対象レースが100件未満のため中止しました"
        )

    train, validation, test = chronological_split(rows)
    feature_names = sorted(rows[0]["features"].keys())
    x_train = matrix(train, feature_names)

    results = {}

    for target in TARGETS:
        y_train = [
            row["labels"][target] for row in train
        ]

        if len(set(y_train)) != 2:
            raise SystemExit(
                target + ": 学習データに正例・負例の両方が必要です"
            )

        model = make_model()
        model.fit(x_train, y_train)

        results[target] = {
            "target_definition": (
                "6号艇が" + str(TARGETS[target]) + "着"
            ),
            "validation": evaluate_partition(
                model, validation, feature_names, target
            ),
            "final_test": evaluate_partition(
                model, test, feature_names, target
            ),
        }

    report = {
        "generated_at": datetime.now(JST).isoformat(),
        "purpose": (
            "予測確率上位5・10・20%の候補抽出性能を時系列で検証"
        ),
        "dataset": {
            "source_file_count": loaded["file_count"],
            "eligible_races": len(rows),
            "duplicate_races_excluded": loaded["duplicate_races"],
            "other_races_excluded": loaded["excluded_races"],
            "date_from": rows[0]["date"],
            "date_to": rows[-1]["date"],
            "feature_count": len(feature_names),
        },
        "split": {
            "method": "chronological",
            "train_races": len(train),
            "validation_races": len(validation),
            "final_test_races": len(test),
            "train_date_from": train[0]["date"],
            "train_date_to": train[-1]["date"],
            "validation_date_from": validation[0]["date"],
            "validation_date_to": validation[-1]["date"],
            "final_test_date_from": test[0]["date"],
            "final_test_date_to": test[-1]["date"],
        },
        "selection_method": (
            "各期間内で予測確率を降順に並べ、"
            "上位ceil(N×割合)レースを選択。"
            "同率は元データ順で決定。"
            "validationの結果でfinal_testを調整しない。"
        ),
        "models": results,
        "errors": loaded["errors"],
        "limitations": [
            "上位割合は検証前に固定し、最終テストで変更しない。",
            "的中率は6号艇の対象着順の発生率であり、舟券の的中率ではない。",
            "払戻金・購入費・回収率はこの検証では計算しない。",
            "確率の校正や実運用の有効性は別途検証が必要。",
            "本番予想には接続しない。",
        ],
    }

    os.makedirs("data", exist_ok=True)

    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("===== 6号艇 上位候補ランキング検証 =====")
    print("対象:", len(rows))
    print("学習:", len(train))
    print("検証:", len(validation))
    print("最終テスト:", len(test))

    for target, result in results.items():
        print("\n", target, result["target_definition"])

        for partition_name in ("validation", "final_test"):
            print(partition_name)

            for rate, metrics in result[
                partition_name
            ]["top_groups"].items():
                print(
                    rate,
                    "候補:", metrics["selected_races"],
                    "実際の発生率:",
                    metrics["actual_hit_rate_percent"],
                    "全体比:", metrics["lift_vs_overall"]
                )

    print("出力:", OUTPUT)


if __name__ == "__main__":
    main()
