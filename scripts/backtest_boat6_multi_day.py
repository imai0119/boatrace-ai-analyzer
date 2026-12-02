
import json
from pathlib import Path
from datetime import datetime, timezone, timedelta

RAW = Path("data/races")
HISTORY = Path("data/recommendation_history")
OUTPUT = Path("data/boat6_multi_day_backtest.json")
JST = timezone(timedelta(hours=9))


def num(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def payout(rows, mode, partner_boats=None):
    total = 0
    partners = {
        str(num(boat))
        for boat in (partner_boats or [])
        if num(boat) is not None
    }

    for row in rows or []:
        if not isinstance(row, dict):
            continue

        combination = str(row.get("combination", "")).strip()
        amount = num(row.get("amount")) or 0

        if mode == "place" and combination == "6":
            total += amount
        elif mode == "quinella_place":
            boats = combination.split("=")
            if len(boats) == 2 and "6" in boats:
                other_boat = next(
                    (boat for boat in boats if boat != "6"),
                    None
                )
                if other_boat in partners:
                    total += amount

    return total

def summarize(rows, mode):
    if mode == "place":
        cost = len(rows) * 100
    else:
        cost = sum(r.get("quinella_place_cost", 0) for r in rows)

    paid = sum(r[mode + "_payout"] for r in rows)
    hits = sum(r[mode + "_payout"] > 0 for r in rows)

    return {
        "races": len(rows),
        "cost_yen": cost,
        "hit_races": hits,
        "hit_rate_percent": round(hits / len(rows) * 100, 2) if rows else None,
        "payout_yen": paid,
        "net_yen": paid - cost,
        "roi_percent": round(paid / cost * 100, 2) if cost else None
    }


def stats(rows):
    valid = [r for r in rows if r["boat6_place"] is not None]
    top3 = sum(r["boat6_place"] in (1, 2, 3) for r in valid)

    return {
        "race_count": len(rows),
        "boat6_top3_count": top3,
        "boat6_top3_rate_percent": round(top3 / len(valid) * 100, 2) if valid else None,
        "place": summarize(rows, "place"),
        "quinella_place": summarize(rows, "quinella_place")
    }


def grouped_stats(rows, field):
    groups = {}
    for row in rows:
        value = row.get(field)
        if value is None:
            continue
        groups.setdefault(str(value), []).append(row)

    return {
        name: stats(items)
        for name, items in sorted(groups.items())
    }


def partner_analysis(rows):
    boats = {}

    for row in rows:
        for boat, paid in row.get("partner_payouts", {}).items():
            item = boats.setdefault(boat, {
                "races": 0,
                "hits": 0,
                "cost_yen": 0,
                "payout_yen": 0
            })
            item["races"] += 1
            item["cost_yen"] += 100
            item["payout_yen"] += paid
            if paid > 0:
                item["hits"] += 1

    for item in boats.values():
        item["hit_rate_percent"] = round(
            item["hits"] / item["races"] * 100, 2
        ) if item["races"] else None
        item["net_yen"] = item["payout_yen"] - item["cost_yen"]
        item["roi_percent"] = round(
            item["payout_yen"] / item["cost_yen"] * 100, 2
        ) if item["cost_yen"] else None

    return boats

def partner_scenario_stats(rows, max_partners):
    """上位1・2・3艇を各100円で買った場合の成績"""
    cost = 0
    paid = 0
    hits = 0

    for row in rows:
        partner_payouts = row.get("partner_payouts", {})
        selected = list(partner_payouts.items())[:max_partners]

        cost += len(selected) * 100
        race_paid = sum(value for _, value in selected)
        paid += race_paid

        if race_paid > 0:
            hits += 1

    races = len(rows)

    return {
        "races": races,
        "cost_yen": cost,
        "hit_races": hits,
        "hit_rate_percent": round(
            hits / races * 100, 2
        ) if races else None,
        "payout_yen": paid,
        "net_yen": paid - cost,
        "roi_percent": round(
            paid / cost * 100, 2
        ) if cost else None
    }


def partner_scenario_comparison(rows):
    return {
        f"{count}点": partner_scenario_stats(rows, count)
        for count in (1, 2, 3)
    }

def load_results():
    results = {}
    errors = []

    for path in sorted(RAW.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            wrapper = data
            data = data.get("data", data)
            if "programs" not in data:
                data = data.get("data", data)

            stadiums = data.get("programs", {}).get("stadiums", {})

            for sk, stadium in stadiums.items():
                sn = num(stadium.get("stadium_number")) or num(sk)
                if sn is None:
                    continue

                for rk, race in stadium.get("races", {}).items():
                    result = race.get("result")
                    if not isinstance(result, dict):
                        continue

                    date = race.get("date") or wrapper.get("date")
                    rn = num(race.get("race_number")) or num(rk)
                    if not date or rn is None:
                        continue

                    racers = result.get("racers", [])
                    if isinstance(racers, dict):
                        racers = racers.values()

                    boat6 = next((
                        r for r in racers
                        if isinstance(r, dict) and num(r.get("entry_number")) == 6
                    ), None)

                    if boat6:
                        results[(str(date), sn, rn)] = {
                            "place": num(boat6.get("place_number")),
                            "payouts": result.get("payouts", {})
                        }

        except Exception as e:
            errors.append({"file": path.name, "error": str(e)})

    return results, errors


def main():
    if not HISTORY.is_dir():
        raise FileNotFoundError("履歴フォルダがありません")

    files = sorted(HISTORY.glob("*.json"))
    if not files:
        raise FileNotFoundError("履歴JSONがありません")

    # 同一レースは最初に保存された判定だけを採用
    recommendations = {}
    errors = []

    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))

            for rec in data.get("recommendations", []):
                key = (
                    str(rec.get("date")),
                    num(rec.get("stadium_number")),
                    num(rec.get("race_number"))
                )

                if key[0] == "None" or None in key:
                    continue

                if key not in recommendations:
                    recommendations[key] = rec

        except Exception as e:
            errors.append({"file": path.name, "error": str(e)})

    results, result_errors = load_results()
    errors.extend(result_errors)

    groups = {
        "候補": [],
        "慎重候補": [],
        "見送り": []
    }
    daily = {}
    unmatched = 0

    for key, rec in recommendations.items():
        result = results.get(key)

        if result is None or result.get("place") not in range(1, 7):
            unmatched += 1
            continue

        payouts = result["payouts"] or {}

        ranked = (
            rec.get("ranked_boats")
            or rec.get("boat_scores")
            or rec.get("partner_candidates")
            or []
        )

        ranked = sorted(
            ranked,
            key=lambda item: float(item.get("score", 0) or 0),
            reverse=True
        )

        partner_boats = [
            num(item.get("boat", item.get("entry")))
            for item in ranked
            if num(item.get("boat", item.get("entry"))) in range(1, 7)
            and num(item.get("boat", item.get("entry"))) != 6
        ][:3]

        
        row = {
                "date": key[0],
                "decision": rec.get("decision", "不明"),
                "boat6_place": result["place"],
                "boat6_score": rec.get("boat6_score"),
                "boat6_rank": rec.get("boat6_rank_among_six"),
                "grade": rec.get("grade"),
                "partner_payouts": {
                str(boat): payout(
                payouts.get("quinella_place"),
                    "quinella_place",
                    [boat]
                )
                for boat in partner_boats
            },
                "place_payout": payout(payouts.get("place"), "place"),
                "quinella_place_cost": len(partner_boats) * 100,
                "quinella_place_payout": payout(
                payouts.get("quinella_place"),
                "quinella_place",
                partner_boats
            )
        }

        groups.setdefault(row["decision"], []).append(row)
        daily.setdefault(key[0], []).append(row)

    group_stats = {name: stats(rows) for name, rows in groups.items()}
    all_rows = [r for rows in groups.values() for r in rows]
    group_stats["全体"] = stats(all_rows)

    daily_stats = {
        date: stats(rows)
        for date, rows in sorted(daily.items())
    }

    output = {
        "generated_at": datetime.now(JST).isoformat(),
        "history_files": len(files),
        "unique_recommendation_races": len(recommendations),
        "matched_races": len(all_rows),
        "unmatched_races": unmatched,
        "groups": group_stats,
        "partner_analysis": partner_analysis(all_rows),
        "partner_analysis_by_group": {
            name: partner_analysis(rows)
            for name, rows in groups.items()
        },
        "partner_scenario_comparison": partner_scenario_comparison(all_rows),
        "partner_scenario_comparison_by_group": {
            name: partner_scenario_comparison(rows)
            for name, rows in groups.items()
        },
        "daily": daily_stats,        
        "errors": errors,
        "limitations": [
            "実際の購入履歴ではなく仮想検証です。",
            "同一レースは最初に保存された判定を採用します。",
            "履歴保存前の過去判定は復元できません。",
            "複勝は6号艇100円、拡連複は相手上位3艇まで各100円の想定です。",
            "相手艇別分析は、そのレースで選定された相手艇のみを各100円で集計します。",            
            "結果がないレースは集計対象外です。",
            "6号艇の着順を集計し、6コース進入とは区別します。"
        ]
    }

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(output, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    print("Multi-day backtest completed")
    print("History files:", len(files))
    print("Matched:", len(all_rows))
    print("Unmatched:", unmatched)

    for name, value in group_stats.items():
        print(
            name,
            "Races:", value["race_count"],
            "Top3:", value["boat6_top3_rate_percent"],
            "Place ROI:", value["place"]["roi_percent"],
            "拡連複 ROI:", value["quinella_place"]["roi_percent"]
        )


if __name__ == "__main__":
    main()
