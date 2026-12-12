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
from backtest_boat6_joint_order import fit_joint_models, predict_joint

OUTPUT = "data/boat6_selective_report.json"
JST = timezone(timedelta(hours=9))

METHODS = ("v2", "joint")
POSITIONS = (1, 2, 3)
CANDIDATE_RATES = (0.01, 0.02, 0.03, 0.05, 0.075, 0.10, 0.15, 0.20)
K_VALUES = (1, 2, 3, 4)
STAKE = 100

MIN_TRAIN_RACES = 1000
MIN_VALIDATION_SELECTED = 100
MIN_VALIDATION_ROI = 100.0
VALIDATION_MONTHS = 2


def month_key(date_text):
    return str(date_text)[:7]


def add_months(month_text, amount):
    year, month = map(int, month_text.split("-"))
    index = year * 12 + (month - 1) + amount
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def make_predictions(races, method, models, feature_names):
    output = {}
    for race in races:
        if method == "v2":
            output[race["key"]] = predict_race(
                race, models, feature_names
            )
        else:
            output[race["key"]] = predict_joint(
                race, models, feature_names
            )
    return output


def boat6_score(prediction, method, position):
    if method == "v2":
        return float(prediction[position]["6"])
    return float(prediction["positions"][position]["6"])


def combinations_for_race(prediction, method, position, k):
    if method == "v2":
        ranked = ranked_combinations(prediction, position)
        return [
            item["combination"]
            for item in ranked[:k]
        ]

    ranked = [
        item for item in prediction["combinations"]
        if item["combination"][position - 1] == "6"
    ]
    return [
        item["combination"]
        for item in ranked[:k]
    ]


def select_validation_cutoff(validation, predictions, method, position, rate):
    ranked = sorted(
        (
            boat6_score(predictions[race["key"]], method, position),
            race["key"],
        )
        for race in validation
    )
    ranked.reverse()
    if not ranked:
        return None
    count = max(1, min(len(ranked), math.ceil(len(ranked) * rate)))
    return ranked[count - 1][0]


def evaluate(races, predictions, method, position, cutoff, k):
    selected = [
        race for race in races
        if boat6_score(
            predictions[race["key"]], method, position
        ) >= cutoff
    ]

    tickets = hits = cost = payout = hit_races = 0
    venue_stats = defaultdict(lambda: {
        "selected_races": 0, "tickets": 0, "hits": 0,
        "cost_yen": 0, "payout_yen": 0
    })

    for race in selected:
        venue = str(race["key"][1])
        venue_stats[venue]["selected_races"] += 1
        race_hit = False

        combos = combinations_for_race(
            predictions[race["key"]], method, position, k
        )
        for combo in combos:
            amount = payout_for_combo(race["payouts"], combo)
            tickets += 1
            cost += STAKE
            venue_stats[venue]["tickets"] += 1
            venue_stats[venue]["cost_yen"] += STAKE

            if amount > 0:
                hits += 1
                payout += amount
                race_hit = True
                venue_stats[venue]["hits"] += 1
                venue_stats[venue]["payout_yen"] += amount

        if race_hit:
            hit_races += 1

    net = payout - cost
    return {
        "selected_races": len(selected),
        "tickets": tickets,
        "hit_tickets": hits,
        "hit_races": hit_races,
        "cost_yen": cost,
        "payout_yen": payout,
        "net_yen": net,
        "roi_percent": round(payout / cost * 100, 2) if cost else None,
        "ticket_hit_rate_percent": round(hits / tickets * 100, 3) if tickets else None,
        "race_hit_rate_percent": round(hit_races / len(selected) * 100, 3) if selected else None,
        "venues": {
            key: {
                **value,
                "net_yen": value["payout_yen"] - value["cost_yen"],
                "roi_percent": round(
                    value["payout_yen"] / value["cost_yen"] * 100, 2
                ) if value["cost_yen"] else None,
            }
            for key, value in sorted(venue_stats.items())
        },
    }


def choose_strategy(validation, predictions, method, position):
    candidates = []

    for rate in CANDIDATE_RATES:
        cutoff = select_validation_cutoff(
            validation, predictions, method, position, rate
        )
        if cutoff is None:
            continue

        for k in K_VALUES:
            result = evaluate(
                validation, predictions, method, position, cutoff, k
            )
            if (
                result["selected_races"] >= MIN_VALIDATION_SELECTED
                and result["roi_percent"] is not None
                and result["roi_percent"] >= MIN_VALIDATION_ROI
                and result["net_yen"] > 0
            ):
                candidates.append({
                    "method": method,
                    "position": position,
                    "rate": rate,
                    "cutoff": cutoff,
                    "k": k,
                    "validation": result,
                })

    if not candidates:
        return None

    # ROIを優先し、次に収支、選択レース数、少ない買い目点数を評価
    candidates.sort(
        key=lambda item: (
            item["validation"]["roi_percent"],
            item["validation"]["net_yen"],
            item["validation"]["selected_races"],
            -item["k"],
        ),
        reverse=True,
    )
    return candidates[0]


def fit_method(train, method, feature_names):
    if method == "v2":
        return fit_position_models(train, feature_names)
    return fit_joint_models(train, feature_names)


def main():
    races, source_info = load_races()
    if len(races) < MIN_TRAIN_RACES + 100:
        raise SystemExit("有効レース数が不足しているため検証を中止します")

    feature_names = sorted(races[0]["features"]["1"].keys())
    months = sorted({month_key(race["date"]) for race in races})

    monthly_results = []
    totals = {
        method: {
            str(position): {
                "selected_races": 0, "tickets": 0, "hit_tickets": 0,
                "hit_races": 0, "cost_yen": 0, "payout_yen": 0,
                "skipped_test_months": 0,
            }
            for position in POSITIONS
        }
        for method in METHODS
    }

    # 2か月の検証期間の次の1か月をテスト。学習には検証開始前のデータだけを使う。
    for test_month in months:
        validation_start = add_months(test_month, -VALIDATION_MONTHS)
        validation_month_set = {
            add_months(test_month, -2),
            add_months(test_month, -1),
        }

        train = [
            race for race in races
            if month_key(race["date"]) < validation_start
        ]
        validation = [
            race for race in races
            if month_key(race["date"]) in validation_month_set
        ]
        test = [
            race for race in races
            if month_key(race["date"]) == test_month
        ]

        if (
            len(train) < MIN_TRAIN_RACES
            or len(validation) < MIN_VALIDATION_SELECTED
            or not test
        ):
            continue

        fold = {
            "test_month": test_month,
            "train_races": len(train),
            "validation_races": len(validation),
            "test_races": len(test),
            "strategies": {},
        }

        predictions_by_method = {}
        for method in METHODS:
            models = fit_method(train, method, feature_names)
            combined = validation + test
            predictions_by_method[method] = make_predictions(
                combined, method, models, feature_names
            )

        for position in POSITIONS:
            method_candidates = []
            for method in METHODS:
                prediction_map = predictions_by_method[method]
                strategy = choose_strategy(
                    validation, prediction_map, method, position
                )
                if strategy is not None:
                    method_candidates.append(strategy)

            if not method_candidates:
                fold["strategies"][str(position)] = {
                    "status": "SKIP",
                    "reason": (
                        "検証期間で回収率100%以上・収支プラス・"
                        "選択100レース以上を満たす戦略なし"
                    ),
                }
                for method in METHODS:
                    totals[method][str(position)]["skipped_test_months"] += 1
                continue

            method_candidates.sort(
                key=lambda item: (
                    item["validation"]["roi_percent"],
                    item["validation"]["net_yen"],
                    -item["k"],
                ),
                reverse=True,
            )
            chosen = method_candidates[0]
            method = chosen["method"]
            test_result = evaluate(
                test,
                predictions_by_method[method],
                method,
                position,
                chosen["cutoff"],
                chosen["k"],
            )

            fold["strategies"][str(position)] = {
                "status": "BET_CANDIDATE",
                "chosen_method": method,
                "candidate_rate": chosen["rate"],
                "score_cutoff": chosen["cutoff"],
                "tickets_per_race": chosen["k"],
                "validation": chosen["validation"],
                "test": test_result,
            }

            total = totals[method][str(position)]
            for key in (
                "selected_races", "tickets", "hit_tickets",
                "hit_races", "cost_yen", "payout_yen",
            ):
                total[key] += test_result[key]

            # 選ばれなかった手法は比較対象に留め、合算成績には加えない。

        monthly_results.append(fold)

    for method in METHODS:
        for position in POSITIONS:
            item = totals[method][str(position)]
            item["net_yen"] = item["payout_yen"] - item["cost_yen"]
            item["roi_percent"] = round(
                item["payout_yen"] / item["cost_yen"] * 100, 2
            ) if item["cost_yen"] else None
            item["ticket_hit_rate_percent"] = round(
                item["hit_tickets"] / item["tickets"] * 100, 3
            ) if item["tickets"] else None

    report = {
        "generated_at": datetime.now(JST).isoformat(),
        "purpose": "6号艇固定位置別・選別見送り型ウォークフォワード検証",
        "source": source_info,
        "dataset": {
            "eligible_races": len(races),
            "date_from": races[0]["date"],
            "date_to": races[-1]["date"],
            "feature_count_per_boat": len(feature_names),
        },
        "method": {
            "walk_forward": "学習は検証開始前、直近2か月で戦略選定、翌月をテスト",
            "models_compared": list(METHODS),
            "candidate_rates": list(CANDIDATE_RATES),
            "ticket_counts": list(K_VALUES),
            "stake_per_ticket_yen": STAKE,
            "minimum_train_races": MIN_TRAIN_RACES,
            "minimum_validation_selected_races": MIN_VALIDATION_SELECTED,
            "minimum_validation_roi_percent": MIN_VALIDATION_ROI,
            "skip_rule": "条件を満たす戦略がなければ当該着順の当該月は見送り",
        },
        "totals_by_model_and_position": totals,
        "monthly_folds": monthly_results,
        "limitations": [
            "各月のモデルは検証開始前のデータだけで学習し、検証月とテスト月に同じモデルを使う。",
            "検証期間で選んだスコア閾値を翌月にも固定するため、翌月の選択レース数は候補率と一致しない場合がある。",
            "V2と条件付き同時着順モデルの成績は別集計。月ごとに選ばれた手法のみ該当手法の合計へ加算する。",
            "1着固定・2着固定・3着固定は別シナリオで、資金を共有する単一運用成績ではない。",
            "払戻は100円購入時の公表払戻を使用。資金管理、オッズ変動、締切前の購入可能性は未反映。",
            "仮想検証専用。本番予想・自動購入・既存データ収集には接続しない。",
        ],
    }

    os.makedirs("data", exist_ok=True)
    with open(OUTPUT, "w", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)

    print("===== 6号艇 選別・見送り型バックテスト =====")
    print("有効レース:", len(races))
    print("検証フォールド:", len(monthly_results))
    for method in METHODS:
        print("---", method, "---")
        for position in POSITIONS:
            item = totals[method][str(position)]
            print(
                position, "着固定",
                "選択:", item["selected_races"],
                "点数:", item["tickets"],
                "回収率:", item["roi_percent"],
                "収支:", item["net_yen"],
                "見送り月:", item["skipped_test_months"],
            )
    print("出力:", OUTPUT)


if __name__ == "__main__":
    main()
