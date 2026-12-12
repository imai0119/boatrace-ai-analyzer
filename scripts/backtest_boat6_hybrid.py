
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

OUTPUT = "data/boat6_hybrid_report.json"
JST = timezone(timedelta(hours=9))
SCENARIOS = {1: 0.05, 2: 0.10, 3: 0.10}
K_VALUES = [1, 2, 3, 4]
METHODS = ("v2", "joint")
STAKE = 100
MIN_TRAIN = 1000


def month_of(race):
    return race["date"][:7]


def subset_months(races, months):
    return [r for r in races if month_of(r) in months]


def fit_models(races, features, method):
    if method == "joint":
        return fit_joint_models(races, features)
    return fit_position_models(races, features)


def predict_all(races, models, features, method):
    result = {}
    for race in races:
        if method == "joint":
            result[race["key"]] = predict_joint(
                race, models, features
            )
        else:
            result[race["key"]] = predict_race(
                race, models, features
            )
    return result


def score_for_position(prediction, position, method):
    if method == "joint":
        return prediction["positions"][position]["6"]
    return prediction[position]["6"]


def select_races(races, predictions, position, method):
    ranked = sorted(
        races,
        key=lambda r: (
            -score_for_position(
                predictions[r["key"]], position, method
            ),
            r["key"],
        )
    )
    count = max(
        1,
        min(
            len(ranked),
            math.ceil(len(ranked) * SCENARIOS[position])
        )
    )
    return ranked[:count]


def ticket_list(prediction, position, method):
    if method == "joint":
        return [
            item for item in prediction["combinations"]
            if item["combination"][position - 1] == "6"
        ]
    return ranked_combinations(prediction, position)


def evaluate_selected(selected, predictions, position, k, method):
    cost = payout = hits = hit_races = tickets = 0

    for race in selected:
        prediction = predictions[race["key"]]
        candidates = ticket_list(
            prediction, position, method
        )[:k]

        race_hit = False

        for item in candidates:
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
        "roi_percent": round(payout / cost * 100, 2)
            if cost else None,
        "ticket_hit_rate_percent": round(hits / tickets * 100, 3)
            if tickets else None,
        "race_hit_rate_percent": round(
            hit_races / len(selected) * 100, 3
        ) if selected else None,
    }


def choose_strategy(validation, predictions_by_method, position):
    candidates = {}

    for method in METHODS:
        selected = select_races(
            validation,
            predictions_by_method[method],
            position,
            method
        )

        for k in K_VALUES:
            metrics = evaluate_selected(
                selected,
                predictions_by_method[method],
                position,
                k,
                method
            )
            candidates[f"{method}_k{k}"] = {
                "method": method,
                "k": k,
                **metrics,
            }

    # 直前の検証期間だけで方式と点数を選択
    best_key = max(
        candidates,
        key=lambda key: (
            candidates[key]["roi_percent"]
            if candidates[key]["roi_percent"] is not None
            else -1,
            -candidates[key]["k"],
            candidates[key]["method"] == "v2",
        )
    )

    best = candidates[best_key]

    return {
        "method": best["method"],
        "k": best["k"],
        "validation_candidates": candidates,
        "selected_candidate": best_key,
    }


def add(total, metrics):
    for key in (
        "selected_races", "tickets", "hit_tickets",
        "hit_races", "cost_yen", "payout_yen", "net_yen"
    ):
        total[key] += metrics[key]


def empty_total():
    return {
        "selected_races": 0,
        "tickets": 0,
        "hit_tickets": 0,
        "hit_races": 0,
        "cost_yen": 0,
        "payout_yen": 0,
        "net_yen": 0,
    }


def finish(total):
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


def main():
    races, source_info = load_races()

    if len(races) < MIN_TRAIN:
        raise SystemExit("学習レース数が不足しています")

    features = sorted(
        races[0]["features"]["1"].keys()
    )
    months = sorted(set(month_of(r) for r in races))

    if len(months) < 4:
        raise SystemExit("月別検証期間が不足しています")

    totals = {
        str(p): empty_total() for p in (1, 2, 3)
    }
    monthly = {
        str(p): {} for p in (1, 2, 3)
    }
    venues = {
        str(p): defaultdict(empty_total)
        for p in (1, 2, 3)
    }
    folds = []

    # 直前2か月で選択し、次の1か月をテスト
    for index in range(3, len(months)):
        validation_months = months[index - 2:index]
        test_month = months[index]

        validation = subset_months(
            races, validation_months
        )
        test = subset_months(races, [test_month])

        train = [
            r for r in races
            if month_of(r) < validation_months[0]
        ]
        before_test = [
            r for r in races
            if month_of(r) < test_month
        ]

        if len(train) < MIN_TRAIN or not validation or not test:
            continue

        # 検証期間の予測
        validation_predictions = {}
        for method in METHODS:
            models = fit_models(train, features, method)
            validation_predictions[method] = predict_all(
                validation, models, features, method
            )

        chosen = {}
        for position in (1, 2, 3):
            chosen[str(position)] = choose_strategy(
                validation,
                validation_predictions,
                position
            )

        # テスト月は直前までのデータで再学習
        test_predictions = {}
        for method in METHODS:
            models = fit_models(
                before_test, features, method
            )
            test_predictions[method] = predict_all(
                test, models, features, method
            )

        fold = {
            "test_month": test_month,
            "training_races": len(before_test),
            "validation_races": len(validation),
            "test_races": len(test),
            "selected_strategies": {},
        }

        for position in (1, 2, 3):
            config = chosen[str(position)]
            method = config["method"]
            k = config["k"]
            predictions = test_predictions[method]

            selected = select_races(
                test, predictions, position, method
            )

            metrics = evaluate_selected(
                selected, predictions, position, k, method
            )

            monthly[str(position)][test_month] = {
                "method": method,
                "selected_k": k,
                **metrics,
            }
            add(totals[str(position)], metrics)

            # 競艇場別は選定済みレースをそのまま集計
            for race in selected:
                stadium = str(race["key"][1])
                one_race = evaluate_selected(
                    [race], predictions, position, k, method
                )
                add(venues[str(position)][stadium], one_race)

            fold["selected_strategies"][str(position)] = {
                "method": method,
                "k": k,
                "test_metrics": metrics,
                "validation_selected_candidate":
                    config["selected_candidate"],
                "validation_candidates":
                    config["validation_candidates"],
            }

        folds.append(fold)

    report = {
        "generated_at": datetime.now(JST).isoformat(),
        "purpose": "6号艇着順別V2・同時着順ハイブリッド検証",
        "source": source_info,
        "dataset": {
            "eligible_races": len(races),
            "date_from": races[0]["date"],
            "date_to": races[-1]["date"],
            "months": months,
        },
        "method": {
            "validation_months": 2,
            "test_months": 1,
            "selection_rates": {
                str(k): v * 100 for k, v in SCENARIOS.items()
            },
            "ticket_counts_tested": K_VALUES,
            "stake_per_ticket_yen": STAKE,
            "selection_rule":
                "着順ごとに直前2か月の検証ROIで方式と点数を選択",
            "future_data_used_for_selection": False,
        },
        "walk_forward_totals": {
            key: finish(value)
            for key, value in totals.items()
        },
        "monthly_results": monthly,
        "venue_results": {
            position: {
                stadium: finish(metrics)
                for stadium, metrics in sorted(groups.items())
            }
            for position, groups in venues.items()
        },
        "fold_details": folds,
        "limitations": [
            "検証期間のROIで方式と点数を選ぶため、検証期間の偶然に影響される。",
            "各月内で上位割合のレースを選定する。",
            "競艇場別成績は選定レースのみの集計で、母数が少ない場は不安定。",
            "3つの固定着順シナリオは同じレースで重複する可能性がある。",
            "日次予算・累積資金管理・実購入履歴は反映していない。",
            "仮想検証であり、本番予想・自動購入には接続しない。",
        ],
    }

    os.makedirs("data", exist_ok=True)
    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("===== 6号艇 ハイブリッド検証 =====")
    print("検証月数:", len(folds))

    for position in (1, 2, 3):
        result = report["walk_forward_totals"][str(position)]
        print(
            position, "着固定",
            "回収率:", result["roi_percent"],
            "収支:", result["net_yen"],
            "対象:", result["selected_races"],
        )

    print("出力:", OUTPUT)


if __name__ == "__main__":
    main()
