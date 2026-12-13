
import math
import bisect
import numpy as np

import backtest_boat6_all_venues as original
import backtest_boat6_all_venues_fast as fast


# リストのIDだけでなく元リストも保持し、IDの再利用を防ぐ
INDEX_CACHE = {}
CUTOFF_CACHE = {}


def get_cutoff(validation, predictions, method, position, rate):
    """候補率ごとのスコア並べ替えを一度だけ実施する。"""
    key = (method, id(validation), position)

    cached = CUTOFF_CACHE.get(key)
    if cached is None or cached[0] is not validation:
        scores = sorted(
            (
                fast.CACHE[(method, race["key"], position)]["score"]
                for race in validation
            ),
            reverse=True,
        )
        CUTOFF_CACHE[key] = (validation, scores)
    else:
        scores = cached[1]

    if not scores:
        return None

    count = max(
        1,
        min(len(scores), math.ceil(len(scores) * rate)),
    )
    return scores[count - 1]


def build_indexes(races, method, position):
    """対象レース一覧に限定した会場別・K別の累積集計を作る。"""
    cache_key = (method, id(races), position)

    cached = INDEX_CACHE.get(cache_key)
    if cached is not None and cached[0] is races:
        return cached[1]

    grouped = {}

    for race in races:
        venue = str(race["key"][1])
        item = fast.CACHE[(method, race["key"], position)]
        score = float(item["score"])

        for k in original.K_VALUES:
            combos = item["combinations"][:k]

            tickets = len(combos)
            hits = sum(
                1 for _, amount in combos if amount > 0
            )
            hit_races = int(hits > 0)
            cost = tickets * original.STAKE
            payout = sum(
                amount for _, amount in combos if amount > 0
            )

            grouped.setdefault((venue, k), []).append((
                score,
                1,
                tickets,
                hits,
                hit_races,
                cost,
                payout,
            ))

    indexes = {}

    for group_key, rows in grouped.items():
        rows.sort(key=lambda row: row[0])

        scores = [row[0] for row in rows]
        metrics = np.asarray(
            [row[1:] for row in rows],
            dtype=np.int64,
        )

        prefix = np.zeros(
            (len(rows) + 1, metrics.shape[1]),
            dtype=np.int64,
        )
        prefix[1:] = np.cumsum(metrics, axis=0)

        indexes[group_key] = (scores, prefix)

    INDEX_CACHE[cache_key] = (races, indexes)
    return indexes


def indexed_evaluate(
    races,
    predictions,
    method,
    position,
    cutoff,
    k,
):
    """累積集計と二分探索で、指定条件の結果を取得する。"""
    indexes = build_indexes(races, method, position)

    total = np.zeros(6, dtype=np.int64)
    venue_stats = {}

    for venue in sorted({
        str(race["key"][1]) for race in races
    }):
        entry = indexes.get((venue, k))
        if entry is None:
            continue

        scores, prefix = entry
        split = bisect.bisect_left(scores, cutoff)

        # 指定cutoff以上のレースだけを集計
        values = prefix[-1] - prefix[split]

        (
            selected_races,
            tickets,
            hit_tickets,
            hit_races,
            cost,
            payout,
        ) = (int(value) for value in values)

        if selected_races == 0:
            continue

        venue_stats[venue] = {
            "selected_races": selected_races,
            "tickets": tickets,
            "hits": hit_tickets,
            "cost_yen": cost,
            "payout_yen": payout,
            "net_yen": payout - cost,
            "roi_percent": round(
                payout / cost * 100, 2
            ) if cost else None,
        }

        total += values

    (
        selected_races,
        tickets,
        hit_tickets,
        hit_races,
        cost,
        payout,
    ) = (int(value) for value in total)

    net = payout - cost

    return {
        "selected_races": selected_races,
        "tickets": tickets,
        "hit_tickets": hit_tickets,
        "hit_races": hit_races,
        "cost_yen": cost,
        "payout_yen": payout,
        "net_yen": net,
        "roi_percent": round(
            payout / cost * 100, 2
        ) if cost else None,
        "ticket_hit_rate_percent": round(
            hit_tickets / tickets * 100, 3
        ) if tickets else None,
        "race_hit_rate_percent": round(
            hit_races / selected_races * 100, 3
        ) if selected_races else None,
        "venues": dict(sorted(venue_stats.items())),
    }


def main():
    # 予測処理は検証済み高速版をそのまま利用する
    original.make_predictions = fast.fast_make_predictions

    # 集計・候補率選定だけを累積方式に差し替える
    original.evaluate = indexed_evaluate
    original.select_validation_cutoff = get_cutoff

    print("===== 全国24会場 6号艇 第2高速バックテスト =====")
    print("予測モデル：従来高速版と同一")
    print("集計方式：会場別・K別の累積集計")
    print("候補率選定：スコア順位を一度だけ計算")
    print("検証・テスト対象：元のレース一覧を厳守")

    original.main()


if __name__ == "__main__":
    main()
