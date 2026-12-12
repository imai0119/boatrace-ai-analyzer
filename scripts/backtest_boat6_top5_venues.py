
import os
import json
from datetime import datetime, timezone, timedelta

from backtest_boat6_trifecta import load_races

from backtest_boat6_selective import (
    METHODS,
    POSITIONS,
    MIN_TRAIN_RACES,
    VALIDATION_MONTHS,
    make_predictions,
    choose_strategy,
    fit_method,
    evaluate,
    month_key,
    add_months,
)

JST = timezone(timedelta(hours=9))
OUTPUT = "data/boat6_top5_venues_report.json"

VENUES = {
    "03": "江戸川",
    "04": "平和島",
    "15": "丸亀",
    "14": "鳴門",
    "02": "戸田",
}

METRIC_KEYS = (
    "selected_races",
    "tickets",
    "hit_tickets",
    "hit_races",
    "cost_yen",
    "payout_yen",
)


def venue_code(race):
    return str(race["key"][1]).zfill(2)


def empty_total():
    return {
        "selected_races": 0,
        "tickets": 0,
        "hit_tickets": 0,
        "hit_races": 0,
        "cost_yen": 0,
        "payout_yen": 0,
        "skipped_months": 0,
        "method_counts": {"v2": 0, "joint": 0},
    }


def add_result(total, result, method):
    for key in METRIC_KEYS:
        total[key] += result[key]
    total["method_counts"][method] += 1


def finish_total(total):
    total["net_yen"] = total["payout_yen"] - total["cost_yen"]

    total["roi_percent"] = (
        round(total["payout_yen"] / total["cost_yen"] * 100, 2)
        if total["cost_yen"] else None
    )

    total["ticket_hit_rate_percent"] = (
        round(total["hit_tickets"] / total["tickets"] * 100, 3)
        if total["tickets"] else None
    )

    total["race_hit_rate_percent"] = (
        round(total["hit_races"] / total["selected_races"] * 100, 3)
        if total["selected_races"] else None
    )

    return total


def main():
    races, source_info = load_races()

    if len(races) < MIN_TRAIN_RACES + 100:
        raise SystemExit("学習に必要なレース数が不足しています")

    feature_names = sorted(races[0]["features"]["1"].keys())

    target_races = [
        race for race in races
        if venue_code(race) in VENUES
    ]

    months = sorted({
        month_key(race["date"])
        for race in races
    })

    totals = {
        venue: {
            str(position): empty_total()
            for position in POSITIONS
        }
        for venue in VENUES
    }

    overall = {
        str(position): empty_total()
        for position in POSITIONS
    }

    monthly_results = []

    for test_month in months:
        validation_months = {
            add_months(test_month, -2),
            add_months(test_month, -1),
        }

        validation_start = add_months(test_month, -2)

        train = [
            race for race in races
            if month_key(race["date"]) < validation_start
        ]

        validation = [
            race for race in target_races
            if month_key(race["date"]) in validation_months
        ]

        test = [
            race for race in target_races
            if month_key(race["date"]) == test_month
        ]

        if (
            len(train) < MIN_TRAIN_RACES
            or not validation
            or not test
        ):
            continue

        fold = {
            "test_month": test_month,
            "train_races_national": len(train),
            "validation_races_top5": len(validation),
            "test_races_top5": len(test),
            "positions": {},
        }

        predictions_by_method = {}

        for method in METHODS:
            models = fit_method(train, method, feature_names)

            predictions_by_method[method] = make_predictions(
                validation + test,
                method,
                models,
                feature_names,
            )

        for position in POSITIONS:
            candidates = []

            for method in METHODS:
                strategy = choose_strategy(
                    validation,
                    predictions_by_method[method],
                    method,
                    position,
                )

                if strategy is not None:
                    candidates.append(strategy)

            if not candidates:
                fold["positions"][str(position)] = {
                    "status": "SKIP",
                    "reason": "上位5場の検証期間で採用条件を満たす戦略なし",
                }

                for venue in VENUES:
                    totals[venue][str(position)]["skipped_months"] += 1

                overall[str(position)]["skipped_months"] += 1
                continue

            candidates.sort(
                key=lambda item: (
                    item["validation"]["roi_percent"],
                    item["validation"]["net_yen"],
                    -item["k"],
                ),
                reverse=True,
            )

            chosen = candidates[0]
            method = chosen["method"]
            prediction_map = predictions_by_method[method]

            position_result = {
                "status": "BET_CANDIDATE",
                "chosen_method": method,
                "candidate_rate": chosen["rate"],
                "score_cutoff": chosen["cutoff"],
                "tickets_per_race": chosen["k"],
                "validation": chosen["validation"],
                "venues": {},
            }

            for venue, venue_name in VENUES.items():
                venue_test = [
                    race for race in test
                    if venue_code(race) == venue
                ]

                result = evaluate(
                    venue_test,
                    prediction_map,
                    method,
                    position,
                    chosen["cutoff"],
                    chosen["k"],
                )

                position_result["venues"][venue] = {
                    "name": venue_name,
                    **result,
                }

                add_result(
                    totals[venue][str(position)],
                    result,
                    method,
                )

                add_result(
                    overall[str(position)],
                    result,
                    method,
                )

            fold["positions"][str(position)] = position_result

        monthly_results.append(fold)

    for venue in VENUES:
        for position in POSITIONS:
            finish_total(totals[venue][str(position)])

    for position in POSITIONS:
        finish_total(overall[str(position)])

    report = {
        "generated_at": datetime.now(JST).isoformat(),
        "title": "6号艇・上位5競艇場比較バックテスト",
        "source": source_info,
        "dataset": {
            "national_races": len(races),
            "top5_races": len(target_races),
            "venues": VENUES,
            "date_from": races[0]["date"],
            "date_to": races[-1]["date"],
        },
        "conditions": {
            "training_data": "全国データ",
            "validation_and_test": "上位5競艇場のみ",
            "walk_forward": "過去データで学習・直近2か月で選別・翌月でテスト",
            "models": list(METHODS),
            "positions": list(POSITIONS),
            "selection_rule": "前回の選別バックテストと同一条件",
            "venue_comparison": "同じ月・同じ着順で選んだ戦略を5場に適用",
            "stake_per_ticket_yen": 100,
            "automatic_betting": False,
        },
        "overall_by_position": overall,
        "venue_totals": totals,
        "monthly_results": monthly_results,
        "limitations": [
            "上位5場の順位は提供画像の数値を使用。",
            "全国データでモデルを学習し、上位5場の検証データで戦略を選ぶ。",
            "各月の選別条件はテスト月の結果を使わない。",
            "5場全体で選んだ戦略を各場に適用するため、場ごとに最適化した結果ではない。",
            "1着固定・2着固定・3着固定は別シナリオであり、単一資金の運用成績ではない。",
            "公表払戻を使用した仮想検証であり、実際のオッズ変動や購入可能性は未反映。",
            "実運用や自動購入には接続しない。",
        ],
    }

    os.makedirs("data", exist_ok=True)

    with open(OUTPUT, "w", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)

    print("===== 6号艇 上位5競艇場 比較 =====")
    print("全国レース:", len(races))
    print("上位5場レース:", len(target_races))

    for venue, name in VENUES.items():
        print("---", name, "---")

        for position in POSITIONS:
            item = totals[venue][str(position)]

            print(
                position, "着固定",
                "選択:", item["selected_races"],
                "回収率:", item["roi_percent"],
                "収支:", item["net_yen"],
                "見送り月:", item["skipped_months"],
            )

    print("出力:", OUTPUT)


if __name__ == "__main__":
    main()
