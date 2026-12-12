
import os
import json
from collections import defaultdict
from datetime import datetime, timezone, timedelta

from backtest_boat6_trifecta import load_races
from backtest_boat6_selective import (
    METHODS,
    POSITIONS,
    CANDIDATE_RATES,
    K_VALUES,
    STAKE,
    MIN_TRAIN_RACES,
    make_predictions,
    boat6_score,
    select_validation_cutoff,
    evaluate,
    fit_method,
    month_key,
    add_months,
)

OUTPUT = "data/boat6_all_venues_report.json"
JST = timezone(timedelta(hours=9))

VENUES = {
    1: "桐生", 2: "戸田", 3: "江戸川", 4: "平和島",
    5: "多摩川", 6: "浜名湖", 7: "蒲郡", 8: "常滑",
    9: "津", 10: "三国", 11: "びわこ", 12: "住之江",
    13: "尼崎", 14: "鳴門", 15: "丸亀", 16: "児島",
    17: "宮島", 18: "徳山", 19: "下関", 20: "若松",
    21: "芦屋", 22: "福岡", 23: "唐津", 24: "大村",
}

# 会場別の検証条件
VALIDATION_MONTHS = 6
MIN_VALIDATION_SELECTED = 40

# テスト期間を通じた評価条件
MIN_TEST_SELECTED = 30
MIN_TEST_NET_YEN = 0
MIN_TEST_ROI = 100.0


def venue_number(race):
    return int(race["key"][1])


def filter_venue(races, number):
    return [
        race for race in races
        if venue_number(race) == number
    ]


def choose_venue_strategy(validation, predictions, method, position):
    candidates = []

    for rate in CANDIDATE_RATES:
        cutoff = select_validation_cutoff(
            validation,
            predictions,
            method,
            position,
            rate,
        )

        if cutoff is None:
            continue

        for k in K_VALUES:
            result = evaluate(
                validation,
                predictions,
                method,
                position,
                cutoff,
                k,
            )

            if (
                result["selected_races"] >= MIN_VALIDATION_SELECTED
                and result["roi_percent"] is not None
                and result["roi_percent"] >= MIN_TEST_ROI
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


def new_total():
    return {
        "selected_races": 0,
        "tickets": 0,
        "hit_tickets": 0,
        "hit_races": 0,
        "cost_yen": 0,
        "payout_yen": 0,
        "test_months": 0,
        "skipped_months": 0,
    }


def add_result(total, result):
    for key in (
        "selected_races",
        "tickets",
        "hit_tickets",
        "hit_races",
        "cost_yen",
        "payout_yen",
    ):
        total[key] += result[key]

    total["test_months"] += 1


def finish_total(total):
    total["net_yen"] = (
        total["payout_yen"] - total["cost_yen"]
    )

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
        raise SystemExit("有効レース数が不足しています")

    races.sort(key=lambda race: race["date"])

    feature_names = sorted(
        races[0]["features"]["1"].keys()
    )

    months = sorted({
        month_key(race["date"])
        for race in races
    })

    totals = {
        number: {
            str(position): new_total()
            for position in POSITIONS
        }
        for number in VENUES
    }

    monthly_results = []

    # 各テスト月について、直前6か月を検証期間にする
    for test_month in months:
        validation_months = {
            add_months(test_month, -offset)
            for offset in range(1, VALIDATION_MONTHS + 1)
        }

        validation_start = add_months(
            test_month,
            -VALIDATION_MONTHS,
        )

        train = [
            race for race in races
            if month_key(race["date"]) < validation_start
        ]

        validation_all = [
            race for race in races
            if month_key(race["date"]) in validation_months
        ]

        test_all = [
            race for race in races
            if month_key(race["date"]) == test_month
        ]

        if (
            len(train) < MIN_TRAIN_RACES
            or not validation_all
            or not test_all
        ):
            continue

        # 全国分の予測は1回だけ実施し、24会場で共通利用
        predictions_by_method = {}

        prediction_races = validation_all + test_all

        for method in METHODS:
            models = fit_method(
                train,
                method,
                feature_names,
            )

            predictions_by_method[method] = make_predictions(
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

        for number, venue_name in VENUES.items():
            validation = filter_venue(
                validation_all,
                number,
            )

            test = filter_venue(
                test_all,
                number,
            )

            venue_result = {
                "venue": venue_name,
                "validation_races": len(validation),
                "test_races": len(test),
                "positions": {},
            }

            if not validation or not test:
                for position in POSITIONS:
                    totals[number][str(position)]["skipped_months"] += 1

                venue_result["status"] = "INSUFFICIENT_DATA"
                fold["venues"][str(number)] = venue_result
                continue

            for position in POSITIONS:
                candidates = []

                for method in METHODS:
                    predictions = predictions_by_method[method]

                    strategy = choose_venue_strategy(
                        validation,
                        predictions,
                        method,
                        position,
                    )

                    if strategy is not None:
                        candidates.append(strategy)

                if not candidates:
                    venue_result["positions"][str(position)] = {
                        "status": "SKIP",
                        "reason": (
                            "検証期間で最低選択数・回収率100%以上・"
                            "収支プラスを満たす戦略なし"
                        ),
                    }

                    totals[number][str(position)]["skipped_months"] += 1
                    continue

                candidates.sort(
                    key=lambda item: (
                        item["validation"]["roi_percent"],
                        item["validation"]["net_yen"],
                        item["validation"]["selected_races"],
                        -item["k"],
                    ),
                    reverse=True,
                )

                chosen = candidates[0]
                method = chosen["method"]

                test_result = evaluate(
                    test,
                    predictions_by_method[method],
                    method,
                    position,
                    chosen["cutoff"],
                    chosen["k"],
                )

                add_result(
                    totals[number][str(position)],
                    test_result,
                )

                venue_result["positions"][str(position)] = {
                    "status": "TESTED",
                    "chosen_method": method,
                    "candidate_rate": chosen["rate"],
                    "tickets_per_race": chosen["k"],
                    "validation": chosen["validation"],
                    "test": test_result,
                }

            fold["venues"][str(number)] = venue_result

        monthly_results.append(fold)

    rankings = []

    for number, venue_name in VENUES.items():
        position_results = {}

        for position in POSITIONS:
            result = finish_total(
                totals[number][str(position)]
            )
            position_results[str(position)] = result

        # 3着順シナリオの単純合算ではなく、
        # 各着順の成績を個別に表示する
        qualified_positions = [
            result
            for result in position_results.values()
            if (
                result["selected_races"] >= MIN_TEST_SELECTED
                and result["roi_percent"] is not None
            )
        ]

        positive_positions = [
            result
            for result in qualified_positions
            if (
                result["roi_percent"] >= MIN_TEST_ROI
                and result["net_yen"] > MIN_TEST_NET_YEN
            )
        ]

        if positive_positions:
            status = "WATCH"
        elif qualified_positions:
            status = "NOT_RECOMMENDED"
        else:
            status = "INSUFFICIENT_DATA"

        rankings.append({
            "venue_number": number,
            "venue": venue_name,
            "status": status,
            "positions": position_results,
            "qualified_position_count": len(qualified_positions),
            "positive_position_count": len(positive_positions),
        })

    # WATCHを先に表示。順位は各着順別の結果を見て判断する
    rankings.sort(
        key=lambda item: (
            item["status"] != "WATCH",
            -item["positive_position_count"],
            -item["qualified_position_count"],
            item["venue_number"],
        )
    )

    report = {
        "generated_at": datetime.now(JST).isoformat(),
        "purpose": "全国24会場・6号艇固定着順別ウォークフォワード検証",
        "source": source_info,
        "dataset": {
            "eligible_races": len(races),
            "date_from": races[0]["date"],
            "date_to": races[-1]["date"],
            "feature_count_per_boat": len(feature_names),
        },
        "settings": {
            "venues": VENUES,
            "validation_months": VALIDATION_MONTHS,
            "minimum_validation_selected_races": MIN_VALIDATION_SELECTED,
            "minimum_test_selected_races": MIN_TEST_SELECTED,
            "minimum_test_roi_percent": MIN_TEST_ROI,
            "minimum_test_net_yen": MIN_TEST_NET_YEN,
            "methods": list(METHODS),
            "candidate_rates": list(CANDIDATE_RATES),
            "k_values": list(K_VALUES),
            "stake_per_ticket_yen": STAKE,
        },
        "venue_rankings": rankings,
        "monthly_results": monthly_results,
        "limitations": [
            "各テスト月の学習は直前6か月の検証期間より前のデータだけを使用。",
            "同一月の全国予測を24会場で共通利用し、会場別に戦略を選定。",
            "検証期間で選んだ閾値と候補数をテスト月に固定。",
            "会場別・着順別の仮想成績であり、実際の購入成績ではない。",
            "1着固定・2着固定・3着固定は別シナリオで、単一資金の成績ではない。",
            "WATCHは追加検証候補であり、本番推奨を意味しない。",
            "本番予想・自動購入・既存データ収集には接続しない。",
        ],
    }

    os.makedirs("data", exist_ok=True)

    with open(OUTPUT, "w", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)

    print("===== 全国24会場 6号艇バックテスト =====")
    print("有効レース:", len(races))
    print("検証フォールド:", len(monthly_results))
    print()

    for item in rankings:
        print(
            item["venue_number"],
            item["venue"],
            item["status"],
            "条件達成着順:",
            item["positive_position_count"],
        )

    print()
    print("出力:", OUTPUT)


if __name__ == "__main__":
    main()
