
import os
import json
from collections import defaultdict
from datetime import datetime, timezone, timedelta

import backtest_boat6_all_venues as original
import backtest_boat6_all_venues_fast as fast
import backtest_boat6_all_venues_fast_v2 as optimized


OUTPUT = "data/boat6_model_comparison_report.json"
JST = timezone(timedelta(hours=9))

METHODS = ("v2", "joint")


def new_total():
    return {
        "selected_races": 0,
        "tickets": 0,
        "hit_tickets": 0,
        "hit_races": 0,
        "cost_yen": 0,
        "payout_yen": 0,
        "tested_months": 0,
        "skipped_months": 0,
        "positive_months": 0,
        "negative_months": 0,
        "zero_months": 0,
        "monthly_results": [],
    }


def add_test_result(total, test_month, result, strategy):
    for key in (
        "selected_races",
        "tickets",
        "hit_tickets",
        "hit_races",
        "cost_yen",
        "payout_yen",
    ):
        total[key] += int(result.get(key, 0))

    net = int(result.get("net_yen", 0))
    total["tested_months"] += 1

    if net > 0:
        total["positive_months"] += 1
    elif net < 0:
        total["negative_months"] += 1
    else:
        total["zero_months"] += 1

    total["monthly_results"].append({
        "test_month": test_month,
        "status": "TESTED",
        "candidate_rate": strategy["rate"],
        "tickets_per_race": strategy["k"],
        "selected_races": int(result["selected_races"]),
        "tickets": int(result["tickets"]),
        "hit_tickets": int(result["hit_tickets"]),
        "hit_races": int(result["hit_races"]),
        "cost_yen": int(result["cost_yen"]),
        "payout_yen": int(result["payout_yen"]),
        "net_yen": net,
        "roi_percent": result["roi_percent"],
        "ticket_hit_rate_percent": result["ticket_hit_rate_percent"],
        "race_hit_rate_percent": result["race_hit_rate_percent"],
    })


def finish_total(total):
    cost = total["cost_yen"]
    payout = total["payout_yen"]
    races = total["selected_races"]
    tickets = total["tickets"]

    total["net_yen"] = payout - cost
    total["roi_percent"] = (
        round(payout / cost * 100, 2) if cost else None
    )
    total["ticket_hit_rate_percent"] = (
        round(total["hit_tickets"] / tickets * 100, 3)
        if tickets else None
    )
    total["race_hit_rate_percent"] = (
        round(total["hit_races"] / races * 100, 3)
        if races else None
    )
    total["positive_month_rate_percent"] = (
        round(
            total["positive_months"] / total["tested_months"] * 100,
            2,
        )
        if total["tested_months"] else None
    )

    if races < 30 or total["tested_months"] < 2:
        total["sample_status"] = "INSUFFICIENT_DATA"
    elif races < 100:
        total["sample_status"] = "REFERENCE"
    else:
        total["sample_status"] = "DETAILED"

    return total


def venue_number(race):
    return int(race["key"][1])


def filter_venue(races, number):
    return [
        race for race in races
        if venue_number(race) == number
    ]


def main():
    # 高速版の予測・評価関数を利用する。
    # 予測モデル自体の学習条件は既存コードと同一。
    original.make_predictions = fast.fast_make_predictions
    original.evaluate = optimized.indexed_evaluate
    original.select_validation_cutoff = optimized.get_cutoff

    races, source_info = original.load_races()

    if len(races) < original.MIN_TRAIN_RACES + 100:
        raise SystemExit("有効レース数が不足しています")

    races.sort(key=lambda race: race["date"])

    feature_names = sorted(races[0]["features"]["1"].keys())
    months = sorted({
        original.month_key(race["date"])
        for race in races
    })

    totals = {
        method: {
            number: {
                str(position): new_total()
                for position in original.POSITIONS
            }
            for number in original.VENUES
        }
        for method in METHODS
    }

    monthly_results = []

    # 元の全国24場バックテストと同じ月分割を使う。
    for test_month in months:
        validation_months = {
            original.add_months(test_month, -offset)
            for offset in range(1, original.VALIDATION_MONTHS + 1)
        }

        validation_start = original.add_months(
            test_month,
            -original.VALIDATION_MONTHS,
        )

        train = [
            race for race in races
            if original.month_key(race["date"]) < validation_start
        ]
        validation_all = [
            race for race in races
            if original.month_key(race["date"]) in validation_months
        ]
        test_all = [
            race for race in races
            if original.month_key(race["date"]) == test_month
        ]

        if (
            len(train) < original.MIN_TRAIN_RACES
            or not validation_all
            or not test_all
        ):
            continue

        predictions_by_method = {}

        # 同じ学習期間・同じ検証月・同じテスト月で両モデルを予測。
        prediction_races = validation_all + test_all

        for method in METHODS:
            models = original.fit_method(
                train,
                method,
                feature_names,
            )
            predictions_by_method[method] = original.make_predictions(
                prediction_races,
                method,
                models,
                feature_names,
            )

        fold = {
            "test_month": test_month,
            "train_races": len(train),
            "validation_races": len(validation_all),
            "test_races": len(test_all),
            "venues": {},
        }

        for number, venue_name in original.VENUES.items():
            validation = filter_venue(validation_all, number)
            test = filter_venue(test_all, number)

            venue_fold = {
                "venue": venue_name,
                "validation_races": len(validation),
                "test_races": len(test),
                "positions": {},
            }

            for position in original.POSITIONS:
                position_fold = {}

                for method in METHODS:
                    total = totals[method][number][str(position)]

                    if not validation or not test:
                        total["skipped_months"] += 1
                        total["monthly_results"].append({
                            "test_month": test_month,
                            "status": "SKIP",
                            "reason": "検証またはテスト対象レースなし",
                        })
                        position_fold[method] = {
                            "status": "SKIP",
                            "reason": "検証またはテスト対象レースなし",
                        }
                        continue

                    predictions = predictions_by_method[method]

                    # モデルごとに独立して検証条件を選ぶ。
                    strategy = original.choose_venue_strategy(
                        validation,
                        predictions,
                        method,
                        position,
                    )

                    if strategy is None:
                        total["skipped_months"] += 1
                        total["monthly_results"].append({
                            "test_month": test_month,
                            "status": "SKIP",
                            "reason": (
                                "検証期間で最低選択数・回収率100%以上・"
                                "収支プラスを満たす戦略なし"
                            ),
                        })
                        position_fold[method] = {
                            "status": "SKIP",
                            "reason": (
                                "検証期間で選別条件を満たす戦略なし"
                            ),
                        }
                        continue

                    # 選んだ条件を変更せず、同じテスト月で評価。
                    test_result = original.evaluate(
                        test,
                        predictions,
                        method,
                        position,
                        strategy["cutoff"],
                        strategy["k"],
                    )

                    add_test_result(
                        total,
                        test_month,
                        test_result,
                        strategy,
                    )

                    position_fold[method] = {
                        "status": "TESTED",
                        "candidate_rate": strategy["rate"],
                        "tickets_per_race": strategy["k"],
                        "validation": strategy["validation"],
                        "test": test_result,
                    }

                venue_fold["positions"][str(position)] = position_fold

            fold["venues"][str(number)] = venue_fold

        monthly_results.append(fold)

    venue_rankings = []

    for number, venue_name in original.VENUES.items():
        method_results = {}

        for method in METHODS:
            position_results = {}

            for position in original.POSITIONS:
                position_results[str(position)] = finish_total(
                    totals[method][number][str(position)]
                )

            method_results[method] = {
                "positions": position_results,
            }

        venue_rankings.append({
            "venue_number": number,
            "venue": venue_name,
            "models": method_results,
        })

    report = {
        "generated_at": datetime.now(JST).isoformat(),
        "purpose": "全国24場・V2とJointの独立比較",
        "source": source_info,
        "dataset": {
            "eligible_races": len(races),
            "date_from": races[0]["date"],
            "date_to": races[-1]["date"],
            "feature_count_per_boat": len(feature_names),
        },
        "comparison_rules": {
            "models": list(METHODS),
            "training_period": "各テスト月の検証開始前まで",
            "validation_months": original.VALIDATION_MONTHS,
            "minimum_validation_selected_races":
                original.MIN_VALIDATION_SELECTED,
            "minimum_validation_roi_percent": original.MIN_TEST_ROI,
            "minimum_validation_net_yen": original.MIN_TEST_NET_YEN,
            "candidate_rates": list(original.CANDIDATE_RATES),
            "k_values": list(original.K_VALUES),
            "stake_per_ticket_yen": original.STAKE,
            "selection": (
                "V2とJointを別々に検証条件選定し、"
                "同じテスト月で独立評価する"
            ),
        },
        "venue_rankings": venue_rankings,
        "monthly_results": monthly_results,
        "limitations": [
            "V2とJointは同じ学習期間・検証期間・テスト期間で比較する。",
            "各モデルの選別条件はそれぞれの検証期間だけで決める。",
            "テスト期間の成績を選別条件の決定には使用しない。",
            "各着順固定は別シナリオであり、資金を共有する単一運用成績ではない。",
            "仮想検証であり、実際の購入・オッズ変動・資金管理は反映しない。",
            "本番予想・自動購入・既存データ収集には接続しない。",
        ],
    }

    os.makedirs("data", exist_ok=True)
    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("===== V2 / Joint 独立比較 =====")
    print("有効レース:", len(races))
    print("テスト月数:", len(monthly_results))

    for item in venue_rankings:
        for method in METHODS:
            print("---", item["venue"], method, "---")
            for position in original.POSITIONS:
                result = item["models"][method]["positions"][str(position)]
                print(
                    position, "着固定",
                    "選択:", result["selected_races"],
                    "的中:", result["hit_races"],
                    "回収率:", result["roi_percent"],
                    "収支:", result["net_yen"],
                    "月別プラス率:", result["positive_month_rate_percent"],
                    "判定:", result["sample_status"],
                )

    print("出力:", OUTPUT)


if __name__ == "__main__":
    main()
