
import math
import numpy as np

import backtest_boat6_selective as selective
import backtest_boat6_all_venues as original
import backtest_boat6_joint_order as joint
from backtest_boat6_trifecta import payout_for_combo


# 高速版専用キャッシュ。既存データ・本番処理には影響しない。
CACHE = {}
BATCH_SIZE = 128


def normalize_groups(values, groups):
    output = {}
    for key, indexes in groups.items():
        selected = np.maximum(values[indexes], 1e-12)
        total = float(np.sum(selected))
        if total <= 0:
            output[key] = np.full(len(indexes), 1.0 / len(indexes))
        else:
            output[key] = selected / total
    return output


def predict_joint_batch(races, models, feature_names):
    """複数レースをまとめて予測するjointモデル。"""
    output = {}

    for start in range(0, len(races), BATCH_SIZE):
        chunk = races[start:start + BATCH_SIZE]
        base = [
            {
                boat: [
                    race["features"][boat][name]
                    for name in feature_names
                ]
                for boat in joint.BOATS
            }
            for race in chunk
        ]

        # 1着予測
        rows1 = []
        groups1 = {}

        for ri in range(len(chunk)):
            indexes = []
            for boat in joint.BOATS:
                indexes.append(len(rows1))
                rows1.append(base[ri][boat])
            groups1[ri] = indexes

        values1 = models[1].predict_proba(
            np.asarray(rows1, dtype=float)
        )[:, 1]
        probs1 = normalize_groups(values1, groups1)

        # 2着予測
        rows2 = []
        groups2 = {}
        desc2 = []

        for ri in range(len(chunk)):
            for first in joint.BOATS:
                indexes = []
                remaining = [
                    b for b in joint.BOATS if b != first
                ]
                for boat in remaining:
                    indexes.append(len(rows2))
                    rows2.append(
                        base[ri][boat]
                        + joint.context_vector([first], 2)
                    )
                    desc2.append((ri, first, boat))
                groups2[(ri, first)] = indexes

        values2 = models[2].predict_proba(
            np.asarray(rows2, dtype=float)
        )[:, 1]
        probs2 = normalize_groups(values2, groups2)

        second_maps = {}
        for key, indexes in groups2.items():
            ri, first = key
            remaining = [
                b for b in joint.BOATS if b != first
            ]
            second_maps[key] = {
                boat: float(probs2[key][i])
                for i, boat in enumerate(remaining)
            }

        # 3着予測
        rows3 = []
        groups3 = {}

        for ri in range(len(chunk)):
            for first in joint.BOATS:
                for second in joint.BOATS:
                    if second == first:
                        continue

                    indexes = []
                    remaining = [
                        b for b in joint.BOATS
                        if b not in (first, second)
                    ]

                    for boat in remaining:
                        indexes.append(len(rows3))
                        rows3.append(
                            base[ri][boat]
                            + joint.context_vector(
                                [first, second], 3
                            )
                        )

                    groups3[(ri, first, second)] = indexes

        values3 = models[3].predict_proba(
            np.asarray(rows3, dtype=float)
        )[:, 1]
        probs3 = normalize_groups(values3, groups3)

        third_maps = {}
        for key, indexes in groups3.items():
            ri, first, second = key
            remaining = [
                b for b in joint.BOATS
                if b not in (first, second)
            ]
            third_maps[key] = {
                boat: float(probs3[key][i])
                for i, boat in enumerate(remaining)
            }

        # 組み合わせ確率と各着順の艇別スコアを作成
        for ri, race in enumerate(chunk):
            first_map = {
                boat: float(probs1[ri][i])
                for i, boat in enumerate(joint.BOATS)
            }

            combinations = []

            for first in joint.BOATS:
                for second in joint.BOATS:
                    if second == first:
                        continue
                    for third in joint.BOATS:
                        if third in (first, second):
                            continue

                        probability = (
                            first_map[first]
                            * second_maps[(ri, first)][second]
                            * third_maps[(ri, first, second)][third]
                        )

                        combinations.append({
                            "combination": (first, second, third),
                            "probability": float(probability),
                        })

            combinations.sort(
                key=lambda item: (
                    -item["probability"],
                    item["combination"],
                )
            )

            position_probs = {
                1: {b: 0.0 for b in joint.BOATS},
                2: {b: 0.0 for b in joint.BOATS},
                3: {b: 0.0 for b in joint.BOATS},
            }

            for item in combinations:
                for position, boat in enumerate(
                    item["combination"], start=1
                ):
                    position_probs[position][boat] += (
                        item["probability"]
                    )

            output[race["key"]] = {
                "combinations": combinations,
                "positions": position_probs,
            }

    return output


def prepare_cache(races, predictions, method):
    """着順スコア、上位買い目、払戻を先に計算する。"""
    for race in races:
        prediction = predictions[race["key"]]

        for position in original.POSITIONS:
            score = selective.boat6_score(
                prediction, method, position
            )

            if method == "v2":
                ranked = original.ranked_combinations(
                    prediction, position
                )
                combinations = [
                    item["combination"] for item in ranked
                ]
            else:
                combinations = [
                    item["combination"]
                    for item in prediction["combinations"]
                    if item["combination"][position - 1] == "6"
                ]

            prepared = []
            for combo in combinations[:max(original.K_VALUES)]:
                prepared.append((
                    combo,
                    payout_for_combo(race["payouts"], combo),
                ))

            CACHE[(method, race["key"], position)] = {
                "score": score,
                "combinations": prepared,
            }


def fast_make_predictions(races, method, models, feature_names):
    if method == "joint":
        predictions = predict_joint_batch(
            races, models, feature_names
        )
    else:
        predictions = selective.make_predictions(
            races, method, models, feature_names
        )

    prepare_cache(races, predictions, method)
    return predictions


def fast_evaluate(
    races, predictions, method, position, cutoff, k
):
    selected = [
        race for race in races
        if CACHE[(method, race["key"], position)]["score"] >= cutoff
    ]

    tickets = hits = cost = payout = hit_races = 0
    venue_stats = {}

    for race in selected:
        venue = str(race["key"][1])
        if venue not in venue_stats:
            venue_stats[venue] = {
                "selected_races": 0,
                "tickets": 0,
                "hits": 0,
                "cost_yen": 0,
                "payout_yen": 0,
            }

        stats = venue_stats[venue]
        stats["selected_races"] += 1
        race_hit = False

        prepared = CACHE[
            (method, race["key"], position)
        ]["combinations"][:k]

        for combo, amount in prepared:
            tickets += 1
            cost += original.STAKE
            stats["tickets"] += 1
            stats["cost_yen"] += original.STAKE

            if amount > 0:
                hits += 1
                payout += amount
                race_hit = True
                stats["hits"] += 1
                stats["payout_yen"] += amount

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
        "roi_percent": round(payout / cost * 100, 2)
            if cost else None,
        "ticket_hit_rate_percent": round(hits / tickets * 100, 3)
            if tickets else None,
        "race_hit_rate_percent": round(
            hit_races / len(selected) * 100, 3
        ) if selected else None,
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


def main():
    # 元の全国24会場スクリプトの処理を再利用し、
    # 予測と評価の関数だけ高速版に差し替える。
    original.make_predictions = fast_make_predictions
    original.evaluate = fast_evaluate

    print("===== 全国24会場 6号艇 高速バックテスト =====")
    print("予測の一括処理・買い目と払戻のキャッシュを有効化")
    original.main()


if __name__ == "__main__":
    main()
