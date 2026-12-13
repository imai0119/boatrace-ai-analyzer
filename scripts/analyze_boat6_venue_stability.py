
import json
import os
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta

INPUT = "data/boat6_all_venues_report.json"
OUTPUT = "data/boat6_all_venues_detailed_report.json"

JST = timezone(timedelta(hours=9))

VENUES = {
    1: "桐生", 2: "戸田", 3: "江戸川", 4: "平和島",
    5: "多摩川", 6: "浜名湖", 7: "蒲郡", 8: "常滑",
    9: "津", 10: "三国", 11: "びわこ", 12: "住之江",
    13: "尼崎", 14: "鳴門", 15: "丸亀", 16: "児島",
    17: "宮島", 18: "徳山", 19: "下関", 20: "若松",
    21: "芦屋", 22: "福岡", 23: "唐津", 24: "大村",
}

POSITIONS = (1, 2, 3)

MIN_REFERENCE_RACES = 30
MIN_DETAILED_RACES = 100
MIN_RECOMMENDATION_MONTHS = 3
MIN_POSITIVE_MONTH_RATE = 0.60
MIN_RECOMMENDATION_ROI = 100.0


def empty_total():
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
        "chosen_methods": Counter(),
    }


def safe_int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def finish_total(total):
    cost = total["cost_yen"]
    payout = total["payout_yen"]
    selected = total["selected_races"]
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
        round(total["hit_races"] / selected * 100, 3)
        if selected else None
    )
    total["positive_month_rate_percent"] = (
        round(
            total["positive_months"]
            / total["tested_months"] * 100,
            2,
        )
        if total["tested_months"] else None
    )

    total["chosen_methods"] = dict(total["chosen_methods"])
    return total


def classify(total):
    races = total["selected_races"]
    months = total["tested_months"]
    roi = total["roi_percent"]
    net = total["net_yen"]
    positive_rate = total["positive_month_rate_percent"]

    if races < MIN_REFERENCE_RACES or months < 2:
        return {
            "status": "INSUFFICIENT_DATA",
            "reason": "検証レース数または検証月数が不足",
        }

    if (
        races >= MIN_DETAILED_RACES
        and months >= MIN_RECOMMENDATION_MONTHS
        and roi is not None
        and roi >= MIN_RECOMMENDATION_ROI
        and net > 0
        and positive_rate is not None
        and positive_rate >= MIN_POSITIVE_MONTH_RATE * 100
    ):
        return {
            "status": "RECOMMENDED_CANDIDATE",
            "reason": "レース数・回収率・収支・月別安定性の基準を満たす",
        }

    if roi is not None and roi >= MIN_RECOMMENDATION_ROI and net > 0:
        return {
            "status": "WATCH",
            "reason": "成績はプラスだが、検証数または月別安定性の追加確認が必要",
        }

    return {
        "status": "NOT_RECOMMENDED",
        "reason": "現在の検証条件ではおすすめ基準を満たさない",
    }


def main():
    if not os.path.exists(INPUT):
        raise SystemExit(f"入力レポートがありません: {INPUT}")

    with open(INPUT, "r", encoding="utf-8") as f:
        report = json.load(f)

    if "monthly_results" not in report:
        raise SystemExit("monthly_results がありません。元レポートを確認してください。")

    totals = {
        number: {
            position: empty_total()
            for position in POSITIONS
        }
        for number in VENUES
    }

    for fold in report["monthly_results"]:
        test_month = fold.get("test_month", "unknown")
        venues = fold.get("venues", {})

        for number in VENUES:
            venue_data = venues.get(str(number), {})
            positions = venue_data.get("positions", {})

            for position in POSITIONS:
                total = totals[number][position]
                result = positions.get(str(position), {})

                if result.get("status") != "TESTED":
                    total["skipped_months"] += 1
                    total["monthly_results"].append({
                        "test_month": test_month,
                        "status": result.get(
                            "status",
                            venue_data.get("status", "SKIP"),
                        ),
                        "reason": result.get("reason"),
                    })
                    continue

                test = result.get("test", {})

                for key in (
                    "selected_races",
                    "tickets",
                    "hit_tickets",
                    "hit_races",
                    "cost_yen",
                    "payout_yen",
                ):
                    total[key] += safe_int(test.get(key))

                total["tested_months"] += 1

                net = safe_int(test.get("net_yen"))
                if net > 0:
                    total["positive_months"] += 1
                elif net < 0:
                    total["negative_months"] += 1
                else:
                    total["zero_months"] += 1

                method = result.get("chosen_method")
                if method:
                    total["chosen_methods"][method] += 1

                total["monthly_results"].append({
                    "test_month": test_month,
                    "status": "TESTED",
                    "chosen_method": method,
                    "candidate_rate": result.get("candidate_rate"),
                    "tickets_per_race": result.get("tickets_per_race"),
                    "selected_races": safe_int(test.get("selected_races")),
                    "tickets": safe_int(test.get("tickets")),
                    "hit_tickets": safe_int(test.get("hit_tickets")),
                    "hit_races": safe_int(test.get("hit_races")),
                    "cost_yen": safe_int(test.get("cost_yen")),
                    "payout_yen": safe_int(test.get("payout_yen")),
                    "net_yen": net,
                    "roi_percent": test.get("roi_percent"),
                    "race_hit_rate_percent": test.get(
                        "race_hit_rate_percent"
                    ),
                })

    rankings = []

    for number, venue_name in VENUES.items():
        position_results = {}

        for position in POSITIONS:
            total = finish_total(totals[number][position])
            decision = classify(total)

            position_results[str(position)] = {
                **total,
                **decision,
                "sample_tier": (
                    "DETAILED"
                    if total["selected_races"] >= MIN_DETAILED_RACES
                    else "REFERENCE"
                    if total["selected_races"] >= MIN_REFERENCE_RACES
                    else "INSUFFICIENT",
                ),
            }

        recommended_count = sum(
            1 for item in position_results.values()
            if item["status"] == "RECOMMENDED_CANDIDATE"
        )
        watch_count = sum(
            1 for item in position_results.values()
            if item["status"] == "WATCH"
        )

        if recommended_count:
            venue_status = "RECOMMENDED_CANDIDATE"
        elif watch_count:
            venue_status = "WATCH"
        elif all(
            item["status"] == "INSUFFICIENT_DATA"
            for item in position_results.values()
        ):
            venue_status = "INSUFFICIENT_DATA"
        else:
            venue_status = "NOT_RECOMMENDED"

        rankings.append({
            "venue_number": number,
            "venue": venue_name,
            "status": venue_status,
            "recommended_position_count": recommended_count,
            "watch_position_count": watch_count,
            "positions": position_results,
        })

    status_order = {
        "RECOMMENDED_CANDIDATE": 0,
        "WATCH": 1,
        "NOT_RECOMMENDED": 2,
        "INSUFFICIENT_DATA": 3,
    }

    rankings.sort(
        key=lambda item: (
            status_order[item["status"]],
            -item["recommended_position_count"],
            -item["watch_position_count"],
            item["venue_number"],
        )
    )

    output = {
        "generated_at": datetime.now(JST).isoformat(),
        "purpose": "全国24場・6号艇固定着順別・月別安定性評価",
        "source_report": INPUT,
        "source_generated_at": report.get("generated_at"),
        "dataset": report.get("dataset", {}),
        "settings": {
            "reference_races": MIN_REFERENCE_RACES,
            "detailed_evaluation_races": MIN_DETAILED_RACES,
            "recommendation_minimum_test_months": MIN_RECOMMENDATION_MONTHS,
            "recommendation_minimum_positive_month_rate_percent":
                MIN_POSITIVE_MONTH_RATE * 100,
            "recommendation_minimum_roi_percent":
                MIN_RECOMMENDATION_ROI,
            "note": "100レース未満も集計し、サンプル段階を分けて表示する。",
        },
        "model_selection_note": (
            "各月・会場・着順で検証期間の成績から選ばれた手法を記録。"
            "両手法の独立したテスト成績比較ではない。"
        ),
        "venue_rankings": rankings,
        "limitations": [
            "元レポートのテスト結果を再集計したもので、予測モデルは再学習しない。",
            "月別のTESTED結果のみを成績集計し、SKIPは見送り月として数える。",
            "100レース未満も除外せず、30未満はサンプル不足として扱う。",
            "RECOMMENDED_CANDIDATEは追加検証候補であり、利益を保証しない。",
            "V2とJointの独立した同条件テスト比較は、この集計だけでは行わない。",
            "仮想成績であり、実際の購入・オッズ変動・資金管理は反映しない。",
        ],
    }

    os.makedirs("data", exist_ok=True)
    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print("===== 全国24場・月別安定性レポート =====")
    for item in rankings:
        print(
            item["venue_number"],
            item["venue"],
            item["status"],
            "おすすめ着順:",
            item["recommended_position_count"],
            "保留着順:",
            item["watch_position_count"],
        )

    print("出力:", OUTPUT)


if __name__ == "__main__":
    main()
