#!/usr/bin/env python3
"""Research-only focused review of four Boat6 V2 venue/position candidates.

Reads data/boat6_stability_report.json and writes
data/boat6_focus_candidates_report.json.
No prediction, production, collection, or betting code is changed.
"""

import json
import os
import statistics
from datetime import datetime, timezone, timedelta

SOURCE = "data/boat6_stability_report.json"
OUTPUT = "data/boat6_focus_candidates_report.json"
JST = timezone(timedelta(hours=9))

CANDIDATES = [
    {"venue": "津", "position": "2", "priority": 1},
    {"venue": "鳴門", "position": "3", "priority": 2},
    {"venue": "住之江", "position": "3", "priority": 3},
    {"venue": "津", "position": "3", "priority": 4},
]


def yen(value):
    return int(value or 0)


def analyze_candidate(venue_row, candidate):
    model = venue_row.get("models", {}).get("v2")
    if not model:
        raise ValueError(f"V2 result missing: {venue_row.get('venue')}")

    position_result = model.get("positions", {}).get(candidate["position"])
    if not position_result:
        raise ValueError(
            f"Position {candidate['position']} missing: {venue_row.get('venue')}"
        )

    monthly = position_result.get("monthly_results", [])
    complete = [
        row for row in monthly
        if row.get("status") == "TESTED"
        and not row.get("partial_month", False)
        and int(row.get("selected_races", 0)) > 0
    ]
    partial = [
        row for row in monthly
        if row.get("status") == "TESTED_PARTIAL_MONTH"
    ]
    complete.sort(key=lambda row: row["test_month"])

    races = sum(int(row.get("selected_races", 0)) for row in complete)
    tickets = sum(int(row.get("tickets", 0)) for row in complete)
    hits = sum(int(row.get("hit_tickets", 0)) for row in complete)
    hit_races = sum(int(row.get("hit_races", 0)) for row in complete)
    cost = sum(yen(row.get("cost_yen")) for row in complete)
    payout = sum(yen(row.get("payout_yen")) for row in complete)
    net = payout - cost

    positive_months = sum(1 for row in complete if yen(row.get("net_yen")) > 0)
    negative_months = sum(1 for row in complete if yen(row.get("net_yen")) < 0)
    zero_months = len(complete) - positive_months - negative_months

    cumulative = 0
    peak = 0
    max_drawdown = 0
    loss_streak = 0
    max_loss_streak = 0
    monthly_output = []

    for row in complete:
        month_net = yen(row.get("net_yen"))
        cumulative += month_net
        peak = max(peak, cumulative)
        drawdown = peak - cumulative
        max_drawdown = max(max_drawdown, drawdown)

        if month_net < 0:
            loss_streak += 1
            max_loss_streak = max(max_loss_streak, loss_streak)
        else:
            loss_streak = 0

        month_cost = yen(row.get("cost_yen"))
        month_payout = yen(row.get("payout_yen"))
        monthly_output.append({
            "month": row["test_month"],
            "selected_races": int(row.get("selected_races", 0)),
            "tickets": int(row.get("tickets", 0)),
            "hit_tickets": int(row.get("hit_tickets", 0)),
            "hit_races": int(row.get("hit_races", 0)),
            "cost_yen": month_cost,
            "payout_yen": month_payout,
            "net_yen": month_net,
            "roi_percent": round(month_payout / month_cost * 100, 2)
                if month_cost else None,
            "cumulative_net_yen": cumulative,
            "drawdown_yen": drawdown,
            "candidate_rate": row.get("candidate_rate"),
            "tickets_per_race": row.get("tickets_per_race"),
        })

    month_rois = [
        row["roi_percent"] for row in monthly_output
        if row["roi_percent"] is not None
    ]

    if races >= 100 and len(complete) >= 4:
        sample_status = "DETAILED"
    elif races >= 30 and len(complete) >= 2:
        sample_status = "REFERENCE"
    else:
        sample_status = "INSUFFICIENT_DATA"

    return {
        "venue": candidate["venue"],
        "position": candidate["position"],
        "priority": candidate["priority"],
        "model": "v2",
        "complete_month_metrics": {
            "selected_races": races,
            "tickets": tickets,
            "hit_tickets": hits,
            "hit_races": hit_races,
            "cost_yen": cost,
            "payout_yen": payout,
            "net_yen": net,
            "roi_percent": round(payout / cost * 100, 2) if cost else None,
            "ticket_hit_rate_percent": round(hits / tickets * 100, 3)
                if tickets else None,
            "race_hit_rate_percent": round(hit_races / races * 100, 3)
                if races else None,
            "complete_tested_months": len(complete),
            "positive_months": positive_months,
            "negative_months": negative_months,
            "zero_months": zero_months,
            "positive_month_rate_percent": round(
                positive_months / len(complete) * 100, 2
            ) if complete else None,
            "median_month_roi_percent": round(
                statistics.median(month_rois), 2
            ) if month_rois else None,
            "max_drawdown_yen": max_drawdown,
            "max_consecutive_negative_months": max_loss_streak,
            "sample_status": sample_status,
        },
        "complete_month_results": monthly_output,
        "partial_month_results": [
            {
                "month": row.get("test_month"),
                "status": row.get("status"),
                "selected_races": int(row.get("selected_races", 0)),
                "cost_yen": yen(row.get("cost_yen")),
                "payout_yen": yen(row.get("payout_yen")),
                "net_yen": yen(row.get("net_yen")),
                "roi_percent": row.get("roi_percent"),
                "excluded_from_complete_month_metrics": True,
            }
            for row in partial
        ],
        "research_priority_note": (
            "追加検証の優先順位であり、本番採用・購入推奨ではない。"
        ),
    }


def main():
    if not os.path.exists(SOURCE):
        raise FileNotFoundError(
            f"{SOURCE} がありません。先に安定性バックテストを実行してください。"
        )

    with open(SOURCE, "r", encoding="utf-8") as file:
        source_report = json.load(file)

    venue_lookup = {
        row.get("venue"): row
        for row in source_report.get("venue_rankings", [])
    }

    results = []
    for candidate in CANDIDATES:
        venue_row = venue_lookup.get(candidate["venue"])
        if venue_row is None:
            raise ValueError(f"Venue missing: {candidate['venue']}")
        results.append(analyze_candidate(venue_row, candidate))

    report = {
        "generated_at": datetime.now(JST).isoformat(),
        "purpose": "6号艇V2重点4候補の完全月安定性・月別収支分析",
        "source_report": SOURCE,
        "source_generated_at": source_report.get("generated_at"),
        "dataset": source_report.get("dataset", {}),
        "rules": {
            "model": "v2",
            "candidates": CANDIDATES,
            "complete_month_status": "TESTED",
            "partial_months_excluded_from_complete_metrics": True,
            "drawdown_unit": "monthly",
            "reference_races": 30,
            "detailed_races": 100,
            "no_production_or_betting_integration": True,
        },
        "candidate_results": results,
        "limitations": [
            "分析元の安定性レポートに記録された数値のみを再集計。",
            "途中月は完全月の回収率・プラス月率・ドローダウンから除外。",
            "月別ドローダウンであり、レース単位の最大連敗や資金曲線ではない。",
            "候補は過去の検証結果から選ばれており、選択バイアスが残る。",
            "4か月の完全月成績だけでは長期的な優位性を証明できない。",
            "研究専用。実際の購入・自動購入・本番予想には接続しない。",
        ],
    }

    os.makedirs("data", exist_ok=True)
    with open(OUTPUT, "w", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)

    print("===== 6号艇 V2 重点候補分析 完了 =====")
    for result in results:
        metrics = result["complete_month_metrics"]
        print(
            result["venue"],
            result["position"] + "着固定",
            "レース:", metrics["selected_races"],
            "回収率:", metrics["roi_percent"],
            "プラス月率:", metrics["positive_month_rate_percent"],
            "最大下落:", metrics["max_drawdown_yen"],
            "判定:", metrics["sample_status"],
        )
    print("出力:", OUTPUT)


if __name__ == "__main__":
    main()
