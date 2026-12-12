
import os
import json
import math
from collections import defaultdict
from datetime import datetime, timezone, timedelta

from backtest_boat6_trifecta import (
    load_races,
    fit_position_models,
    predict_race,
    payout_for_combo,
)
from backtest_boat6_trifecta_v2 import ranked_combinations
from backtest_boat6_joint_order import (
    fit_joint_models,
    predict_joint,
)

OUTPUT = "data/boat6_walk_forward_report.json"
JST = timezone(timedelta(hours=9))

SCENARIOS = {1: 0.05, 2: 0.10, 3: 0.10}
K_VALUES = [1, 2, 3, 4]
STAKE = 100
MIN_TRAIN_RACES = 1000


def month_key(date):
    return date[:7]


def month_races(races, months):
    return [
        race for race in races
        if month_key(race["date"]) in months
    ]


def select_races(races, predictions, position, rate, method):
    def probability(race):
        pred = predictions[race["key"]]

        if method == "joint":
            return pred["positions"][position]["6"]

        return pred[position]["6"]

    ranked = sorted(
        races,
        key=lambda race: (
            -probability(race),
            race["key"],
        )
    )

    count = min(
        len(ranked),
        max(1, math.ceil(len(ranked) * rate))
    )

    return ranked[:count]


def ranked_tickets(race, prediction, position, method):
    if method == "joint":
        rows = [
            item for item in prediction["combinations"]
            if item["combination"][position - 1] == "6"
        ]
        return rows

    return ranked_combinations(
        prediction, position
    )


def evaluate(races, predictions, position, k, method):
    selected = select_races(
        races,
        predictions,
        position,
        SCENARIOS[position],
        method
    )

    cost = 0
    payout = 0
    hits = 0
    hit_races = 0
    tickets = 0

    for race in selected:
        rows = ranked_tickets(
            race,
            predictions[race["key"]],
            position,
            method
        )

        race_hit = False

        for item in rows[:k]:
            combo = item["combination"]
            amount = payout_for_combo(
                race["payouts"], combo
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


def predict_all(races, models, feature_names, method):
    output = {}

    for race in races:
        if method == "joint":
            output[race["key"]] = predict_joint(
                race, models, feature_names
            )
        else:
            output[race["key"]] = predict_race(
                race, models, feature_names
            )

    return output


def fit_models(races, feature_names, method):
    if method == "joint":
        return fit_joint_models(races, feature_names)

    return fit_position_models(races, feature_names)


def choose_k(validation, predictions, position, method):
    candidates = {
        str(k): evaluate(
            validation,
            predictions,
            position,
            k,
            method
        )
        for k in K_VALUES
    }

    best = max(
        K_VALUES,
        key=lambda k: (
            candidates[str(k)]["roi_percent"]
            if candidates[str(k)]["roi_percent"] is not None
            else -1,
            -k,
        )
    )

    return best, candidates


def add_metrics(total, metrics):
    for key in (
        "selected_races",
        "tickets",
        "hit_tickets",
        "hit_races",
        "cost_yen",
        "payout_yen",
        "net_yen",
    ):
        total[key] += metrics[key]


def finish_metrics(total):
    cost = total["cost_yen"]
    tickets = total["tickets"]
    races = total["selected_races"]

    total["roi_percent"] = round(
        total["payout_yen"] / cost * 100, 2
    ) if cost else None

    total["ticket_hit_rate_percent"] = round(
        total["hit_tickets"] / tickets * 100, 3
    ) if tickets else None

    total["race_hit_rate_percent"] = round(
        total["hit_races"] / races * 100, 3
    ) if races else None

    return total


def empty_metrics():
    return {
        "selected_races": 0,
        "tickets": 0,
        "hit_tickets": 0,
        "hit_races": 0,
        "cost_yen": 0,
        "payout_yen": 0,
        "net_yen": 0,
    }


def main():
    races, source_info = load_races()

    if len(races) < MIN_TRAIN_RACES:
        raise SystemExit("学習データが不足しています")

    feature_names = sorted(
        races[0]["features"]["1"].keys()
    )

    months = sorted(set(
        month_key(race["date"]) for race in races
    ))

    if len(months) < 4:
        raise SystemExit("月別検証に必要な期間が不足しています")

    methods = ("v2", "joint")
    totals = {
        method: {
            position: empty_metrics()
            for position in (1, 2, 3)
        }
        for method in methods
    }

    monthly_results = {
        method: {
            str(position): {}
            for position in (1, 2, 3)
        }
        for method in methods
    }

    venue_totals = {
        method: {
            position: defaultdict(empty_metrics)
            for position in (1, 2, 3)
        }
        for method in methods
    }

    tuning_log = []

    # 直前2か月を検証期間、次の1か月をテスト期間にする
    for index in range(3, len(months)):
        validation_months = months[index - 2:index]
        test_month = months[index]

        validation = month_races(
            races, validation_months
        )
        test = month_races(
            races, [test_month]
        )

        train = [
            race for race in races
            if month_key(race["date"]) < validation_months[0]
        ]

        before_test = [
            race for race in races
            if month_key(race["date"]) < test_month
        ]

        if len(train) < MIN_TRAIN_RACES:
            continue

        if not validation or not test:
            continue

        month_log = {
            "test_month": test_month,
            "training_races": len(train),
            "validation_races": len(validation),
            "test_races": len(test),
            "validation_months": validation_months,
            "methods": {},
        }

        for method in methods:
            # 検証期間の予測は、その前のデータだけで学習
            validation_models = fit_models(
                train, feature_names, method
            )

            validation_predictions = predict_all(
                validation,
                validation_models,
                feature_names,
                method
            )

            selected_k = {}
            validation_tuning = {}

            for position in (1, 2, 3):
                k, candidates = choose_k(
                    validation,
                    validation_predictions,
                    position,
                    method
                )
                selected_k[position] = k
                validation_tuning[str(position)] = {
                    "selected_k": k,
                    "candidates": candidates,
                }

            # テスト月の予測には、直前月までの全データを使用
            final_models = fit_models(
                before_test, feature_names, method
            )

            test_predictions = predict_all(
                test,
                final_models,
                feature_names,
                method
            )

            method_log = {
                "selected_k_from_previous_validation": {
                    str(k): v for k, v in selected_k.items()
                },
                "validation_tuning": validation_tuning,
                "positions": {},
            }

            for position in (1, 2, 3):
                k = selected_k[position]

                metrics = evaluate(
                    test,
                    test_predictions,
                    position,
                    k,
                    method
                )

                monthly_results[method][str(position)][
                    test_month
                ] = {
                    "selected_k": k,
                    **metrics,
                }

                add_metrics(
                    totals[method][position],
                    metrics
                )

                selected = select_races(
                    test,
                    test_predictions,
                    position,
                    SCENARIOS[position],
                    method
                )

                for race in selected:
                    stadium = str(race["key"][1])
                    venue_metrics = evaluate(
                        [race],
                        test_predictions,
                        position,
                        k,
                        method
                    )
                    add_metrics(
                        venue_totals[method][position][stadium],
                        venue_metrics
                    )

                method_log["positions"][str(position)] = metrics

            month_log["methods"][method] = method_log

        tuning_log.append(month_log)

    final_totals = {}

    for method in methods:
        final_totals[method] = {}

        for position in (1, 2, 3):
            final_totals[method][str(position)] = finish_metrics(
                totals[method][position]
            )

    final_venues = {}

    for method in methods:
        final_venues[method] = {}

        for position in (1, 2, 3):
            final_venues[method][str(position)] = {
                stadium: finish_metrics(metrics)
                for stadium, metrics in sorted(
                    venue_totals[method][position].items()
                )
            }

    report = {
        "generated_at": datetime.now(JST).isoformat(),
        "purpose": "6号艇V2・同時着順モデルの月次ウォークフォワード比較",
        "source": source_info,
        "dataset": {
            "eligible_races": len(races),
            "date_from": races[0]["date"],
            "date_to": races[-1]["date"],
            "months": months,
        },
        "method": {
            "validation_window_months": 2,
            "test_window_months": 1,
            "training": "各テスト月の開始前までのデータで再学習",
            "ticket_count": "直前2か月の検証期間で1〜4点から選択",
            "selection_percent": {
                str(k): v * 100
                for k, v in SCENARIOS.items()
            },
            "stake_per_ticket_yen": STAKE,
            "no_future_data": True,
        },
        "monthly_results": monthly_results,
        "walk_forward_totals": final_totals,
        "venue_results": final_venues,
        "fold_details": tuning_log,
        "limitations": [
            "各月の買い目点数は直前2か月の回収率で選ぶため、検証期間の偶然に影響される。",
            "月ごとに選定したレース割合は各月内の上位割合。",
            "競艇場別集計は選定されたレースのみで、母数が少ない場は不安定。",
            "3つの固定着順シナリオは同一レースで重複する可能性がある。",
            "日次予算・累積資金管理・実購入履歴は反映していない。",
            "仮想検証であり、本番予想・自動購入には接続しない。",
        ],
    }

    os.makedirs("data", exist_ok=True)

    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump(
            report, f, ensure_ascii=False, indent=2
        )

    print("===== 6号艇 月次ウォークフォワード比較 =====")

    for method in methods:
        print("\n方式:", method)

        for position in (1, 2, 3):
            result = final_totals[method][str(position)]
            print(
                position, "着固定",
                "回収率:", result["roi_percent"],
                "収支:", result["net_yen"],
                "対象:", result["selected_races"],
            )

    print("検証月数:", len(tuning_log))
    print("出力:", OUTPUT)


if __name__ == "__main__":
    main()
