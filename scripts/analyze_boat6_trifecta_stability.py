
import os
import json
import math
from collections import defaultdict
from datetime import datetime, timezone, timedelta

from backtest_boat6_trifecta import (
    load_races,
    split_by_date,
    fit_position_models,
    predict_race,
    payout_for_combo,
)
from backtest_boat6_trifecta_v2 import (
    ranked_combinations,
    evaluate_period,
    K_VALUES,
)

OUTPUT = "data/boat6_trifecta_stability_report.json"
JST = timezone(timedelta(hours=9))

SCENARIOS = {
    1: 0.05,
    2: 0.10,
    3: 0.10,
}
STAKE = 100


def exact_selected(races, probabilities, position, rate):
    ranked = []

    for race in races:
        p = probabilities[race["key"]][position]["6"]
        ranked.append((p, race["key"], race))

    ranked.sort(key=lambda x: (-x[0], x[1]))

    count = min(
        len(ranked),
        max(1, math.ceil(len(ranked) * rate))
    )
    return [x[2] for x in ranked[:count]]


def choose_k(validation, probabilities, position, rate):
    candidates = {}

    for k in K_VALUES:
        candidates[str(k)] = evaluate_period(
            validation,
            probabilities,
            position,
            rate,
            k
        )

    best_k = max(
        K_VALUES,
        key=lambda k: (
            candidates[str(k)]["roi_percent"]
            if candidates[str(k)]["roi_percent"] is not None
            else -1,
            -k,
        )
    )

    return best_k, candidates


def summarize_group(races, probabilities, position, k):
    cost = 0
    payout = 0
    hits = 0
    hit_races = 0
    tickets = 0

    for race in races:
        probs = probabilities[race["key"]]
        ranked = ranked_combinations(probs, position)
        race_hit = False

        for item in ranked[:k]:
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
        "selected_races": len(races),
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
            hit_races / len(races) * 100, 3
        ) if races else None,
    }


def grouped_report(
    test, probabilities, position, k, group_type
):
    selected = exact_selected(
        test,
        probabilities,
        position,
        SCENARIOS[position]
    )

    groups = defaultdict(list)

    for race in selected:
        date = race["date"]
        stadium_number = race["key"][1]

        if group_type == "month":
            group_key = date[:7]
        else:
            group_key = str(stadium_number)

        groups[group_key].append(race)

    output = {}

    for group_key in sorted(groups):
        output[group_key] = summarize_group(
            groups[group_key],
            probabilities,
            position,
            k
        )

    return {
        "group_type": group_type,
        "selected_total": len(selected),
        "groups": output,
    }


def main():
    races, source_info = load_races()

    if len(races) < 100:
        raise SystemExit(
            "有効レース数が100未満のため中止"
        )

    train, validation, test = split_by_date(races)

    feature_names = sorted(
        races[0]["features"]["1"].keys()
    )

    models = fit_position_models(
        train, feature_names
    )

    validation_probabilities = {
        race["key"]: predict_race(
            race, models, feature_names
        )
        for race in validation
    }

    test_probabilities = {
        race["key"]: predict_race(
            race, models, feature_names
        )
        for race in test
    }

    results = {}
    selected_k_report = {}

    for position in (1, 2, 3):
        rate = SCENARIOS[position]

        k, candidates = choose_k(
            validation,
            validation_probabilities,
            position,
            rate
        )

        selected_k_report[str(position)] = {
            "selected_k": k,
            "validation_candidates": candidates,
        }

        results[str(position)] = {
            "fixed_ticket_count": k,
            "monthly": grouped_report(
                test,
                test_probabilities,
                position,
                k,
                "month"
            ),
            "stadium": grouped_report(
                test,
                test_probabilities,
                position,
                k,
                "stadium"
            ),
        }

    report = {
        "generated_at": datetime.now(JST).isoformat(),
        "purpose": "6号艇V2方式の月別・競艇場別安定性分析",
        "source": source_info,
        "method": {
            "model": "V2と同じ独立着順モデル",
            "training_period": [
                train[0]["date"], train[-1]["date"]
            ],
            "validation_period": [
                validation[0]["date"],
                validation[-1]["date"]
            ],
            "final_test_period": [
                test[0]["date"], test[-1]["date"]
            ],
            "selection_percent": {
                str(k): v * 100
                for k, v in SCENARIOS.items()
            },
            "ticket_counts_selected_on_validation":
                selected_k_report,
            "stake_per_ticket_yen": STAKE,
            "selection_rule": (
                "検証期間で点数を選び、最終テスト全体で"
                "固定割合のレースを選定して月別・競艇場別に集計"
            ),
        },
        "models": results,
        "limitations": [
            "各艇の着順確率は独立モデルの出力であり、厳密な同時確率ではない。",
            "月別・競艇場別は最終テスト全体で選んだレースの内訳。",
            "開催場ごとの母数が少ない場合、回収率は不安定。",
            "3つの着順シナリオは同一レースで重複する可能性がある。",
            "日次予算・累積資金管理は反映していない。",
            "仮想検証であり、本番予想・自動購入には接続しない。",
        ],
    }

    os.makedirs("data", exist_ok=True)

    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump(
            report, f, ensure_ascii=False, indent=2
        )

    print("===== 6号艇 V2 安定性分析 =====")
    print("学習:", len(train))
    print("検証:", len(validation))
    print("最終テスト:", len(test))

    for position in (1, 2, 3):
        item = results[str(position)]
        print(
            "\n6号艇", position, "着固定",
            "採用点数:", item["fixed_ticket_count"]
        )

        print("月別:")
        for month, metrics in item["monthly"]["groups"].items():
            print(
                month,
                "回収率:", metrics["roi_percent"],
                "対象:", metrics["selected_races"]
            )

        print("競艇場別:")
        for stadium, metrics in item["stadium"]["groups"].items():
            print(
                stadium,
                "回収率:", metrics["roi_percent"],
                "対象:", metrics["selected_races"]
            )

    print("出力:", OUTPUT)


if __name__ == "__main__":
    main()
