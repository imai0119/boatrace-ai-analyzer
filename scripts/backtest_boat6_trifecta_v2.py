
import os
import json
import math
import itertools
from datetime import datetime, timezone, timedelta

import numpy as np

from backtest_boat6_trifecta import (
    load_races,
    split_by_date,
    fit_position_models,
    predict_race,
    payout_for_combo,
)

OUTPUT = "data/boat6_trifecta_backtest_v2.json"
JST = timezone(timedelta(hours=9))

SCENARIOS = {
    1: 0.05,
    2: 0.10,
    3: 0.10,
}

# 1レース・1シナリオあたり最大4点
K_VALUES = [1, 2, 3, 4]
MAX_TICKETS_PER_RACE = 4
STAKE_PER_TICKET = 100


def combo_score(combo, probabilities):
    """3着までの艇が重複しない組み合わせをスコア化"""
    score = 0.0

    for position, boat in enumerate(combo, start=1):
        probability = probabilities[position][boat]
        score += math.log(max(probability, 1e-12))

    return score


def ranked_combinations(probabilities, fixed_position):
    """6号艇を指定着順に固定した有効な3連単候補を全列挙"""
    remaining = [b for b in "12345"]

    combinations = []

    for others in itertools.permutations(remaining, 2):
        combo = [None, None, None]
        combo[fixed_position - 1] = "6"

        other_positions = [
            p for p in (1, 2, 3)
            if p != fixed_position
        ]

        for position, boat in zip(other_positions, others):
            combo[position - 1] = boat

        combo = tuple(combo)

        combinations.append({
            "combination": combo,
            "score": combo_score(combo, probabilities),
        })

    combinations.sort(
        key=lambda item: (
            -item["score"],
            item["combination"]
        )
    )

    return combinations


def exact_top_races(races, probabilities, position, rate):
    """同率でも採用数が増えないよう、上位件数を厳密に固定"""
    ranked = []

    for race in races:
        probability = probabilities[race["key"]][position]["6"]
        ranked.append((probability, race["key"], race))

    ranked.sort(
        key=lambda item: (
            -item[0],
            item[1]
        )
    )

    count = min(
        len(ranked),
        max(1, int(math.ceil(len(ranked) * rate)))
    )

    return [item[2] for item in ranked[:count]]


def evaluate_scenario(
    selected_races,
    probabilities,
    position,
    ticket_count,
):
    total_cost = 0
    total_payout = 0
    total_hits = 0
    total_tickets = 0
    race_hits = 0

    for race in selected_races:
        probs = probabilities[race["key"]]

        ranked = ranked_combinations(probs, position)
        tickets = ranked[:min(ticket_count, MAX_TICKETS_PER_RACE)]

        race_hit = False

        for item in tickets:
            combo = item["combination"]
            payout = payout_for_combo(
                race["payouts"],
                combo
            )

            total_tickets += 1
            total_cost += STAKE_PER_TICKET

            if payout > 0:
                total_hits += 1
                total_payout += payout
                race_hit = True

        if race_hit:
            race_hits += 1

    return {
        "selected_races": len(selected_races),
        "tickets": total_tickets,
        "hit_tickets": total_hits,
        "hit_races": race_hits,
        "cost_yen": total_cost,
        "payout_yen": total_payout,
        "net_yen": total_payout - total_cost,
        "roi_percent": round(
            total_payout / total_cost * 100, 2
        ) if total_cost else None,
        "ticket_hit_rate_percent": round(
            total_hits / total_tickets * 100, 3
        ) if total_tickets else None,
        "race_hit_rate_percent": round(
            race_hits / len(selected_races) * 100, 3
        ) if selected_races else None,
        "max_tickets_per_race": min(
            ticket_count, MAX_TICKETS_PER_RACE
        ),
    }


def evaluate_period(races, probabilities, position, rate, k):
    selected = exact_top_races(
        races, probabilities, position, rate
    )

    return evaluate_scenario(
        selected,
        probabilities,
        position,
        k
    )


def main():
    races, source_info = load_races()

    if len(races) < 100:
        raise SystemExit("有効レース数が100未満のため中止")

    train, validation, test = split_by_date(races)

    feature_names = sorted(
        races[0]["features"]["1"].keys()
    )

    models = fit_position_models(train, feature_names)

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

    tuning = {}
    selected_k = {}
    validation_results = {}
    test_results = {}

    for position, rate in SCENARIOS.items():
        candidates = {}

        for k in K_VALUES:
            candidates[str(k)] = evaluate_period(
                validation,
                validation_probabilities,
                position,
                rate,
                k
            )

        # 検証期間だけで点数を決定する
        best_k = max(
            K_VALUES,
            key=lambda k: (
                candidates[str(k)]["roi_percent"]
                if candidates[str(k)]["roi_percent"] is not None
                else -1,
                -k,
            )
        )

        selected_k[position] = best_k

        tuning[str(position)] = {
            "tested_ticket_counts": candidates,
            "selected_ticket_count": best_k,
        }

        validation_results[str(position)] = candidates[str(best_k)]

        # 最終テストでは検証期間で決めた点数を固定
        test_results[str(position)] = evaluate_period(
            test,
            test_probabilities,
            position,
            rate,
            best_k
        )

    report = {
        "generated_at": datetime.now(JST).isoformat(),
        "purpose": "6号艇固定3連単・組み合わせランキング改善版",
        "source": source_info,
        "dataset": {
            "eligible_races": len(races),
            "date_from": races[0]["date"],
            "date_to": races[-1]["date"],
        },
        "split": {
            "method": "chronological",
            "train_races": len(train),
            "validation_races": len(validation),
            "final_test_races": len(test),
            "train_date_from": train[0]["date"],
            "train_date_to": train[-1]["date"],
            "validation_date_from": validation[0]["date"],
            "validation_date_to": validation[-1]["date"],
            "test_date_from": test[0]["date"],
            "test_date_to": test[-1]["date"],
        },
        "strategy": {
            "selection_percent": {
                str(k): v * 100
                for k, v in SCENARIOS.items()
            },
            "ticket_counts_tested": K_VALUES,
            "max_tickets_per_race_per_scenario":
                MAX_TICKETS_PER_RACE,
            "stake_per_ticket_yen": STAKE_PER_TICKET,
            "combination_method": (
                "6号艇を固定位置に置き、残り2着順に"
                "異なる艇を割り当てた全組み合わせを"
                "各着順モデルの対数スコア合計で順位付け"
            ),
        },
        "validation_tuning": tuning,
        "validation_results": validation_results,
        "final_test_results": test_results,
        "limitations": [
            "各艇の着順確率は独立モデルの出力であり、"
            "厳密な同時確率ではない。",
            "組み合わせは艇の重複を禁止している。",
            "上位候補割合は各評価期間内で厳密な件数に固定。",
            "買い目点数は検証期間で選び、最終テストでは固定。",
            "各シナリオは個別集計で、同一レースに複数シナリオが成立し得る。",
            "日次予算・累積資金管理はまだ反映していない。",
            "仮想検証であり、本番予想・自動購入には接続しない。",
        ],
    }

    os.makedirs("data", exist_ok=True)

    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("===== 6号艇 3連単ランキング改善版 =====")
    print("学習:", len(train))
    print("検証:", len(validation))
    print("最終テスト:", len(test))

    for position in (1, 2, 3):
        result = test_results[str(position)]
        print(
            "6号艇", position, "着固定",
            "点数:", result["tickets"],
            "回収率:", result["roi_percent"],
            "収支:", result["net_yen"],
        )

    print("出力:", OUTPUT)


if __name__ == "__main__":
    main()
