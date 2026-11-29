
import json
import os
from datetime import datetime, timezone, timedelta

RAW_DIR = "data/races"
RECOMMENDATIONS = "data/boat6_recommendations.json"
OUTPUT = "data/boat6_recommendation_backtest.json"

JST = timezone(timedelta(hours=9))


def to_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def load_results():
    results = {}
    errors = []
    files_read = 0

    if not os.path.isdir(RAW_DIR):
        return results, files_read, ["data/races が見つかりません"]

    for filename in sorted(os.listdir(RAW_DIR)):
        if not filename.endswith(".json"):
            continue

        path = os.path.join(RAW_DIR, filename)

        try:
            with open(path, encoding="utf-8") as f:
                wrapper = json.load(f)

            data = wrapper.get("data", wrapper)
            if "programs" not in data:
                data = data.get("data", data)

            stadiums = data.get("programs", {}).get("stadiums", {})
            if not isinstance(stadiums, dict):
                continue

            files_read += 1

            for stadium_key, stadium in stadiums.items():
                stadium_no = (
                    to_int(stadium.get("stadium_number"))
                    or to_int(stadium_key)
                )

                if stadium_no is None:
                    continue

                races = stadium.get("races", {})

                for race_key, race in races.items():
                    result = race.get("result")
                    if not isinstance(result, dict):
                        continue

                    date = race.get("date") or wrapper.get("date")
                    race_no = (
                        to_int(race.get("race_number"))
                        or to_int(race_key)
                    )

                    if not date or race_no is None:
                        continue

                    racers = result.get("racers", [])
                    if isinstance(racers, dict):
                        racers = racers.values()

                    boat6 = next(
                        (
                            r for r in racers
                            if isinstance(r, dict)
                            and to_int(r.get("entry_number")) == 6
                        ),
                        None
                    )

                    if boat6 is None:
                        continue

                    results[(str(date), stadium_no, race_no)] = {
                        "place": to_int(boat6.get("place_number")),
                        "payouts": result.get("payouts", {})
                    }

        except Exception as exc:
            errors.append({
                "file": filename,
                "error": str(exc)
            })

    return results, files_read, errors


def payout_amount(rows, match):
    total = 0

    for row in rows or []:
        if not isinstance(row, dict):
            continue

        combination = str(row.get("combination", "")).strip()
        amount = to_int(row.get("amount")) or 0

        if amount > 0 and match(combination):
            total += amount

    return total


def is_boat6_place(combination):
    return combination == "6"


def is_boat6_quinella_place(combination):
    boats = combination.split("=")
    return len(boats) == 2 and "6" in boats


def summarize(rows, kind):
    stake = 100 if kind == "place" else 500
    total_cost = len(rows) * stake
    payout = 0
    hits = 0

    for row in rows:
        amount = (
            row["place_payout"]
            if kind == "place"
            else row["quinella_place_payout"]
        )

        if amount > 0:
            hits += 1
            payout += amount

    return {
        "races": len(rows),
        "stake_yen_per_race": stake,
        "total_cost_yen": total_cost,
        "hit_races": hits,
        "hit_rate_percent": round(
            hits / len(rows) * 100, 2
        ) if rows else None,
        "payout_yen": payout,
        "net_yen": payout - total_cost,
        "roi_percent": round(
            payout / total_cost * 100, 2
        ) if total_cost else None
    }


def main():
    if not os.path.isfile(RECOMMENDATIONS):
        raise FileNotFoundError(
            "data/boat6_recommendations.json が見つかりません"
        )

    with open(RECOMMENDATIONS, encoding="utf-8") as f:
        recommendation_data = json.load(f)

    results, files_read, errors = load_results()

    grouped = {
        "候補": [],
        "慎重候補": [],
        "見送り": []
    }

    unmatched = 0
    matched = 0

    for rec in recommendation_data.get("recommendations", []):
        key = (
            str(rec.get("date")),
            to_int(rec.get("stadium_number")),
            to_int(rec.get("race_number"))
        )

        result = results.get(key)

        if result is None:
            unmatched += 1
            continue

        matched += 1
        payouts = result["payouts"]

        decision = rec.get("decision", "不明")

        row = {
            "date": key[0],
            "stadium_number": key[1],
            "race_number": key[2],
            "decision": decision,
            "boat6_score": rec.get("boat6_score"),
            "boat6_place": result["place"],
            "place_payout": payout_amount(
                payouts.get("place"),
                is_boat6_place
            ),
            "quinella_place_payout": payout_amount(
                payouts.get("quinella_place"),
                is_boat6_quinella_place
            )
        }

        grouped.setdefault(decision, []).append(row)

    groups = {}

    for decision, rows in grouped.items():
        top3 = sum(
            row["boat6_place"] in (1, 2, 3)
            for row in rows
        )

        groups[decision] = {
            "race_count": len(rows),
            "boat6_top3_count": top3,
            "boat6_top3_rate_percent": round(
                top3 / len(rows) * 100, 2
            ) if rows else None,
            "place": summarize(rows, "place"),
            "quinella_place": summarize(
                rows, "quinella_place"
            )
        }

    output = {
        "generated_at": datetime.now(JST).isoformat(),
        "source_recommendation_generated_at":
            recommendation_data.get("generated_at"),
        "source_files_read": files_read,
        "recommendation_races":
            len(recommendation_data.get("recommendations", [])),
        "matched_races_with_results": matched,
        "unmatched_races": unmatched,
        "groups": groups,
        "errors": errors,
        "limitations": [
            "実際の購入履歴ではなく仮想検証です。",
            "結果データがないレースは集計から除外します。",
            "複勝は6号艇に各100円の購入を想定します。",
            "拡連複は6号艇絡み5点を各100円で購入した想定です。",
            "複数日分のデータを蓄積してから判断してください。"
        ]
    }

    os.makedirs("data", exist_ok=True)

    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print("Backtest completed")
    print("Matched:", matched)
    print("Unmatched:", unmatched)
    print("Errors:", len(errors))

    for decision, stats in groups.items():
        print(
            decision,
            "races:", stats["race_count"],
            "top3:", stats["boat6_top3_rate_percent"],
            "place ROI:", stats["place"]["roi_percent"],
            "quinella-place ROI:",
            stats["quinella_place"]["roi_percent"]
        )


if __name__ == "__main__":
    main()
