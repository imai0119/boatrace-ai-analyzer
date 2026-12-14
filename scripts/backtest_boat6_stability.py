
import json
import os
import statistics
from datetime import datetime

import backtest_boat6_model_comparison as comparison

# 差し替え前の元関数を保存
ORIGINAL_LOAD_RACES = comparison.original.load_races
ORIGINAL_NEW_TOTAL = comparison.new_total

OUTPUT = "data/boat6_stability_report.json"

LATEST_DATE = None
LATEST_MONTH = None
LATEST_DAY = None


def load_races_with_date():
    """既存のデータ読込処理を使い、最終データ日を記録する。"""
    global LATEST_DATE, LATEST_MONTH, LATEST_DAY

    races, source_info = ORIGINAL_LOAD_RACES()
    if races:
        LATEST_DATE = max(race["date"] for race in races)
        LATEST_MONTH = LATEST_DATE[:7]
        LATEST_DAY = int(LATEST_DATE[8:10])

    return races, source_info


def new_total():
    total = ORIGINAL_NEW_TOTAL()

    total.update({
        "complete_tested_months": 0,
        "partial_months": 0,
        "no_selection_months": 0,
        "complete_cost_yen": 0,
        "complete_payout_yen": 0,
        "complete_selected_races": 0,
        "complete_tickets": 0,
    })

    return total


def add_test_result(total, test_month, result, strategy):
    selected = int(result.get("selected_races", 0))

    # 選択レースが0件なら、検証済み月として数えない。
    if selected <= 0:
        total["skipped_months"] += 1
        total["no_selection_months"] += 1

        total["monthly_results"].append({
            "test_month": test_month,
            "status": "NO_SELECTION",
            "selected_races": 0,
            "reason": "テスト期間に選択対象レースなし",
        })
        return

    partial = (
        LATEST_MONTH == test_month
        and LATEST_DAY is not None
        and LATEST_DAY < 28
    )

    keys = (
        "selected_races",
        "tickets",
        "hit_tickets",
        "hit_races",
        "cost_yen",
        "payout_yen",
    )

    for key in keys:
        total[key] += int(result.get(key, 0))

    net = int(result.get("net_yen", 0))
    total["tested_months"] += 1

    if partial:
        total["partial_months"] += 1
    else:
        total["complete_tested_months"] += 1

        total["complete_cost_yen"] += int(result["cost_yen"])
        total["complete_payout_yen"] += int(result["payout_yen"])
        total["complete_selected_races"] += selected
        total["complete_tickets"] += int(result["tickets"])

        if net > 0:
            total["positive_months"] += 1
        elif net < 0:
            total["negative_months"] += 1
        else:
            total["zero_months"] += 1

    total["monthly_results"].append({
        "test_month": test_month,
        "status": "TESTED_PARTIAL_MONTH" if partial else "TESTED",
        "partial_month": partial,
        "candidate_rate": strategy["rate"],
        "tickets_per_race": strategy["k"],
        "selected_races": selected,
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


def calculate_drawdown(monthly_results):
    """完全月だけを対象に累積収支と最大ドローダウンを計算する。"""
    rows = [
        row for row in monthly_results
        if row.get("status") == "TESTED"
    ]

    rows.sort(key=lambda row: row["test_month"])

    cumulative = 0
    peak = 0
    max_drawdown = 0
    consecutive_losses = 0
    max_consecutive_losses = 0

    for row in rows:
        net = int(row["net_yen"])
        cumulative += net
        peak = max(peak, cumulative)

        drawdown = peak - cumulative
        max_drawdown = max(max_drawdown, drawdown)

        if net < 0:
            consecutive_losses += 1
            max_consecutive_losses = max(
                max_consecutive_losses,
                consecutive_losses,
            )
        else:
            consecutive_losses = 0

        row["cumulative_net_yen"] = cumulative
        row["drawdown_yen"] = drawdown

    return {
        "complete_month_cumulative_net_yen": cumulative,
        "max_drawdown_yen": max_drawdown,
        "max_consecutive_negative_months": max_consecutive_losses,
    }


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

    complete_cost = total["complete_cost_yen"]
    complete_payout = total["complete_payout_yen"]
    complete_months = total["complete_tested_months"]

    total["complete_month_net_yen"] = (
        complete_payout - complete_cost
    )

    total["complete_month_roi_percent"] = (
        round(complete_payout / complete_cost * 100, 2)
        if complete_cost else None
    )

    total["positive_month_rate_percent"] = (
        round(
            total["positive_months"] / complete_months * 100,
            2,
        )
        if complete_months else None
    )

    complete_rois = [
        row["roi_percent"]
        for row in total["monthly_results"]
        if (
            row.get("status") == "TESTED"
            and row.get("roi_percent") is not None
        )
    ]

    total["median_complete_month_roi_percent"] = (
        round(statistics.median(complete_rois), 2)
        if complete_rois else None
    )

    total.update(calculate_drawdown(total["monthly_results"]))

    if races < 30 or complete_months < 2:
        total["sample_status"] = "INSUFFICIENT_DATA"
    elif races < 100:
        total["sample_status"] = "REFERENCE"
    else:
        total["sample_status"] = "DETAILED"

    return total


def main():
    global OUTPUT

    # 元プログラムの出力先を研究専用ファイルへ変更
    comparison.OUTPUT = OUTPUT

    # 最終データ日を記録する読込関数に差し替え
    comparison.original.load_races = load_races_with_date

    # 0件月を除外する集計処理に差し替え
    comparison.new_total = new_total
    comparison.add_test_result = add_test_result
    comparison.finish_total = finish_total

    # 既存のV2・Joint比較処理を実行
    comparison.main()

    # 生成済みレポートに安定性検証情報を追加
    with open(OUTPUT, "r", encoding="utf-8") as file:
        report = json.load(file)

    if LATEST_DATE:
        report["stability_rules"] = {
            "latest_source_date": LATEST_DATE,
            "latest_month": LATEST_MONTH,
            "latest_month_is_partial": (
                LATEST_DAY is not None and LATEST_DAY < 28
            ),
            "zero_selection_months_excluded_from_month_rate": True,
            "positive_month_rate_uses_complete_months_only": True,
            "drawdown_uses_complete_months_only": True,
            "candidate_reference_race_count": 100,
            "drawdown_definition": (
                "完全月の月間純収支を時系列で累積し、"
                "累積収支の過去最高値からの最大下落額を計算"
            ),
        }

    for fold in report.get("monthly_results", []):
        fold["partial_month"] = (
            fold.get("test_month") == LATEST_MONTH
            and LATEST_DAY is not None
            and LATEST_DAY < 28
        )

    report.setdefault("limitations", []).extend([
        "選択レース0件の月は検証済み月数・プラス月率の分母から除外。",
        "最終データ月が月途中の場合、その月は部分月として別集計。",
        "完全月の回収率・プラス月率・最大ドローダウンを別途算出。",
        "100レース以上は詳細確認の目安であり、採用や利益を保証しない。",
        "研究専用。既存の本番予想・データ収集・自動購入には接続しない。",
    ])

    with open(OUTPUT, "w", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)

    print("===== 6号艇 安定性検証 完了 =====")
    print("最終データ日:", LATEST_DATE)
    print("出力:", OUTPUT)


if __name__ == "__main__":
    main()
