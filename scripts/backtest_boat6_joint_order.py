
import os
import json
import math
import itertools
from collections import defaultdict
from datetime import datetime, timezone, timedelta

import numpy as np
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline
from sklearn.linear_model import LogisticRegression

from backtest_boat6_trifecta import (
    load_races,
    split_by_date,
    payout_for_combo,
)

OUTPUT = "data/boat6_joint_order_report.json"
JST = timezone(timedelta(hours=9))
BOATS = ["1", "2", "3", "4", "5", "6"]
SCENARIOS = {1: 0.05, 2: 0.10, 3: 0.10}
K_VALUES = [1, 2, 3, 4]
STAKE = 100


def context_vector(previous, stage):
    values = [0.0] * 12

    for index, boat in enumerate(previous):
        values[index * 6 + int(boat) - 1] = 1.0

    return values[:(stage - 1) * 6]


def make_model():
    return Pipeline([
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


def fit_joint_models(train, feature_names):
    models = {}

    for stage in (1, 2, 3):
        x = []
        y = []

        for race in train:
            order = {
                int(place): boat
                for boat, place in race["places"].items()
            }

            previous = [
                order[p] for p in range(1, stage)
            ]

            for boat in BOATS:
                if boat in previous:
                    continue

                row = [
                    race["features"][boat][name]
                    for name in feature_names
                ]
                row += context_vector(previous, stage)

                x.append(row)
                y.append(
                    int(race["places"][boat] == stage)
                )

        if len(set(y)) != 2:
            raise ValueError(
                str(stage) + "着モデルの学習ラベル不足"
            )

        model = make_model()
        model.fit(x, y)
        models[stage] = model

    return models


def normalized_scores(model, rows):
    scores = model.predict_proba(rows)[:, 1]
    scores = np.maximum(scores, 1e-12)
    total = float(np.sum(scores))

    if total <= 0:
        return np.full(len(scores), 1.0 / len(scores))

    return scores / total


def predict_joint(race, models, feature_names):
    base = {
        boat: [
            race["features"][boat][name]
            for name in feature_names
        ]
        for boat in BOATS
    }

    first_rows = [base[b] for b in BOATS]
    first_probs = normalized_scores(
        models[1], first_rows
    )

    first_map = {
        boat: float(first_probs[i])
        for i, boat in enumerate(BOATS)
    }

    second_maps = {}
    third_maps = {}

    for first in BOATS:
        remaining = [b for b in BOATS if b != first]

        rows = [
            base[b] + context_vector([first], 2)
            for b in remaining
        ]

        probs = normalized_scores(models[2], rows)

        second_maps[first] = {
            boat: float(probs[i])
            for i, boat in enumerate(remaining)
        }

        for second in remaining:
            last_boats = [
                b for b in BOATS
                if b not in (first, second)
            ]

            rows3 = [
                base[b] + context_vector(
                    [first, second], 3
                )
                for b in last_boats
            ]

            probs3 = normalized_scores(
                models[3], rows3
            )

            third_maps[(first, second)] = {
                boat: float(probs3[i])
                for i, boat in enumerate(last_boats)
            }

    combinations = []

    for first in BOATS:
        for second in BOATS:
            if second == first:
                continue

            for third in BOATS:
                if third in (first, second):
                    continue

                probability = (
                    first_map[first]
                    * second_maps[first][second]
                    * third_maps[(first, second)][third]
                )

                combinations.append({
                    "combination": (
                        first, second, third
                    ),
                    "probability": probability,
                })

    combinations.sort(
        key=lambda item: (
            -item["probability"],
            item["combination"]
        )
    )

    position_probs = {
        1: {b: 0.0 for b in BOATS},
        2: {b: 0.0 for b in BOATS},
        3: {b: 0.0 for b in BOATS},
    }

    for item in combinations:
        for position, boat in enumerate(
            item["combination"], start=1
        ):
            position_probs[position][boat] += (
                item["probability"]
            )

    return {
        "combinations": combinations,
        "positions": position_probs,
    }


def select_races(races, predictions, position, rate):
    ranked = sorted(
        races,
        key=lambda race: (
            -predictions[race["key"]]["positions"][
                position
            ]["6"],
            race["key"],
        )
    )

    count = min(
        len(ranked),
        max(1, math.ceil(len(ranked) * rate))
    )

    return ranked[:count]


def evaluate(selected, predictions, position, k):
    cost = 0
    payout = 0
    hits = 0
    hit_races = 0
    tickets = 0

    for race in selected:
        combinations = predictions[
            race["key"]
        ]["combinations"]

        candidates = [
            item for item in combinations
            if item["combination"][position - 1] == "6"
        ]

        candidates = candidates[:k]
        race_hit = False

        for item in candidates:
            amount = payout_for_combo(
                race["payouts"],
                item["combination"]
            )

            tickets += 1
            cost += STAKE

            if amount > 0:
                hits += 1
                payout += amount
                race_hit = True

        if race_hit:
            hit_races += 1

    return {
        "selected_races": len(selected),
        "tickets": tickets,
        "hit_tickets": hits,
        "hit_races": hit_races,
        "cost_yen": cost,
        "payout_yen": payout,
        "net_yen": payout - cost,
        "roi_percent": round(
            payout / cost * 100, 2
        ) if cost else None,
        "ticket_hit_rate_percent": round(
            hits / tickets * 100, 3
        ) if tickets else None,
        "race_hit_rate_percent": round(
            hit_races / len(selected) * 100, 3
        ) if selected else None,
    }


def choose_k(validation, predictions, position):
    selected = select_races(
        validation,
        predictions,
        position,
        SCENARIOS[position]
    )

    results = {
        str(k): evaluate(
            selected, predictions, position, k
        )
        for k in K_VALUES
    }

    best = max(
        K_VALUES,
        key=lambda k: (
            results[str(k)]["roi_percent"]
            if results[str(k)]["roi_percent"] is not None
            else -1,
            -k,
        )
    )

    return best, results


def grouped_report(
    test, predictions, position, k, group_type
):
    selected = select_races(
        test,
        predictions,
        position,
        SCENARIOS[position]
    )

    groups = defaultdict(list)

    for race in selected:
        if group_type == "month":
            key = race["date"][:7]
        else:
            key = str(race["key"][1])

        groups[key].append(race)

    return {
        "selected_total": len(selected),
        "groups": {
            key: evaluate(
                group, predictions, position, k
            )
            for key, group in sorted(groups.items())
        },
    }


def main():
    races, source_info = load_races()

    if len(races) < 100:
        raise SystemExit("有効レース数が100未満です")

    train, validation, test = split_by_date(races)

    feature_names = sorted(
        races[0]["features"]["1"].keys()
    )

    models = fit_joint_models(
        train, feature_names
    )

    validation_predictions = {
        race["key"]: predict_joint(
            race, models, feature_names
        )
        for race in validation
    }

    test_predictions = {
        race["key"]: predict_joint(
            race, models, feature_names
        )
        for race in test
    }

    results = {}
    tuning = {}

    for position in (1, 2, 3):
        k, candidates = choose_k(
            validation,
            validation_predictions,
            position
        )

        tuning[str(position)] = {
            "selected_k": k,
            "validation_candidates": candidates,
        }

        selected = select_races(
            test,
            test_predictions,
            position,
            SCENARIOS[position]
        )

        results[str(position)] = {
            "fixed_ticket_count": k,
            "final_test": evaluate(
                selected,
                test_predictions,
                position,
                k
            ),
            "monthly": grouped_report(
                test,
                test_predictions,
                position,
                k,
                "month"
            ),
            "stadium": grouped_report(
                test,
                test_predictions,
                position,
                k,
                "stadium"
            ),
        }

    report = {
        "generated_at": datetime.now(JST).isoformat(),
        "purpose": "6号艇固定・条件付き同時着順モデル検証",
        "source": source_info,
        "dataset": {
            "eligible_races": len(races),
            "date_from": races[0]["date"],
            "date_to": races[-1]["date"],
        },
        "split": {
            "method": "chronological",
            "train_races": len(train),
            "validation_races": len(validation),
            "test_races": len(test),
            "train_date_from": train[0]["date"],
            "train_date_to": train[-1]["date"],
            "validation_date_from": validation[0]["date"],
            "validation_date_to": validation[-1]["date"],
            "test_date_from": test[0]["date"],
            "test_date_to": test[-1]["date"],
        },
        "method": {
            "model": "条件付き逐次ロジスティック回帰",
            "sequence": [
                "1着候補を全艇から選択",
                "1着艇を除外して2着候補を選択",
                "1着・2着艇を除外して3着候補を選択",
            ],
            "combination_count_per_race": 120,
            "selection_percent": {
                str(k): v * 100
                for k, v in SCENARIOS.items()
            },
            "ticket_counts_selected_on_validation": tuning,
            "stake_per_ticket_yen": STAKE,
        },
        "models": results,
        "limitations": [
            "条件付き分類モデルによる逐次推定であり、厳密な競艇の生成過程を表すものではない。",
            "検証期間で点数を選び、最終テストでは固定。",
            "月別・競艇場別は最終テスト全体で選んだレースの内訳。",
            "3つの固定着順シナリオは重複する可能性がある。",
            "日次予算・累積資金管理は反映していない。",
            "仮想検証であり本番予想・自動購入には接続しない。",
        ],
    }

    os.makedirs("data", exist_ok=True)

    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump(
            report, f, ensure_ascii=False, indent=2
        )

    print("===== 6号艇 条件付き同時着順モデル =====")
    print("学習:", len(train))
    print("検証:", len(validation))
    print("最終テスト:", len(test))

    for position in (1, 2, 3):
        item = results[str(position)]
        final = item["final_test"]

        print(
            "6号艇", position, "着固定",
            "点数:", item["fixed_ticket_count"],
            "回収率:", final["roi_percent"],
            "収支:", final["net_yen"],
        )

    print("出力:", OUTPUT)


if __name__ == "__main__":
    main()
