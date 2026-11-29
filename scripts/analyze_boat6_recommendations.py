import json
import os
from datetime import datetime, timezone, timedelta

RAW_DIR = "data/races"
OUTPUT = "data/boat6_recommendations.json"
JST = timezone(timedelta(hours=9))

# Heuristic weights. These are ranking weights, not calibrated probabilities.
METRICS = [
    ("national_top_3_percent", True, 0.20),
    ("local_top_3_percent", True, 0.20),
    ("motor_top_3_percent", True, 0.20),
    ("boat_top_3_percent", True, 0.10),
    ("average_start_timing", False, 0.15),
    ("exhibition_time", False, 0.15),
]


def number(value):
    try:
        result = float(value)
        return result if result == result else None
    except (TypeError, ValueError):
        return None


def load_files():
    races = {}
    errors = []
    for filename in sorted(os.listdir(RAW_DIR)) if os.path.isdir(RAW_DIR) else []:
        if not filename.endswith(".json"):
            continue
        try:
            with open(os.path.join(RAW_DIR, filename), encoding="utf-8") as f:
                wrapper = json.load(f)
            data = wrapper.get("data", wrapper)
            if "programs" not in data and isinstance(data.get("data"), dict):
                data = data["data"]
            stadiums = data.get("programs", {}).get("stadiums", {})
            for stadium_key, stadium in stadiums.items():
                for race_key, race in (stadium.get("races") or {}).items():
                    racers = race.get("racers") or {}
                    preview = race.get("preview") or {}
                    preview_racers = preview.get("racers") or {}
                    entries = []
                    for entry in range(1, 7):
                        base = racers.get(str(entry), {})
                        pre = preview_racers.get(str(entry), {})
                        if not base:
                            continue
                        item = dict(base)
                        item["preview"] = pre
                        entries.append(item)
                    if len(entries) != 6:
                        continue
                    date = race.get("date") or wrapper.get("date")
                    stadium_no = race.get("stadium_number") or stadium.get("stadium_number") or int(stadium_key)
                    race_no = race.get("race_number") or int(race_key)
                    key = (str(date), int(stadium_no), int(race_no))
                    races[key] = {
                        "date": str(date),
                        "stadium_number": int(stadium_no),
                        "race_number": int(race_no),
                        "title": race.get("title"),
                        "subtitle": race.get("subtitle"),
                        "racers": entries,
                    }
        except Exception as exc:
            errors.append({"file": filename, "error": str(exc)})
    return list(races.values()), errors


def percentile_scores(racers):
    scores = {int(r["entry_number"]): [] for r in racers}
    metric_coverage = {}
    for field, higher_is_better, weight in METRICS:
        values = {}
        for racer in racers:
            value = number(racer.get(field))
            if field == "average_start_timing":
                pass
            elif field == "exhibition_time":
                value = number((racer.get("preview") or {}).get("exhibition_time"))
            if value is not None and (field != "boat_top_3_percent" or value > 0):
                values[int(racer["entry_number"])] = value
        metric_coverage[field] = len(values)
        if len(values) < 2:
            continue
        ordered = sorted(values.items(), key=lambda pair: pair[1], reverse=higher_is_better)
        count = len(ordered)
        for rank, (entry, _) in enumerate(ordered):
            # Best value receives 100; lowest receives 0.
            pct = 100.0 if count == 1 else 100.0 * (count - 1 - rank) / (count - 1)
            scores[entry].append((pct, weight))
    final = {}
    for entry, parts in scores.items():
        weight_sum = sum(weight for _, weight in parts)
        final[entry] = round(sum(value * weight for value, weight in parts) / weight_sum, 1) if weight_sum else None
    return final, metric_coverage


def main():
    races, errors = load_files()
    output_rows = []
    for race in races:
        scores, coverage = percentile_scores(race["racers"])
        ranked = sorted(
            [{"entry": entry, "score": score} for entry, score in scores.items() if score is not None],
            key=lambda x: (-x["score"], x["entry"])
        )
        rank_map = {row["entry"]: i + 1 for i, row in enumerate(ranked)}
        boat6 = next((r for r in race["racers"] if int(r["entry_number"]) == 6), None)
        if not boat6 or 6 not in rank_map:
            continue
        score6 = scores[6]
        rank6 = rank_map[6]
        if rank6 == 1 and score6 >= 75:
            decision, grade = "候補", "A"
        elif rank6 <= 2 and score6 >= 60:
            decision, grade = "候補", "B"
        elif rank6 <= 3 and score6 >= 50:
            decision, grade = "慎重候補", "C"
        else:
            decision, grade = "見送り", "見送り"

        partners = [
            {"boat": row["entry"], "score": row["score"]}
            for row in ranked if row["entry"] != 6
        ][:2]
        ranked_boats = [
            {
                "boat": row["entry"],
                "score": row["score"],
                "rank": i + 1
            }
            for i, row in enumerate(ranked)
        ]        
        preview6 = boat6.get("preview") or {}
        output_rows.append({
            "date": race["date"],
            "stadium_number": race["stadium_number"],
            "race_number": race["race_number"],
            "title": race["title"],
            "subtitle": race["subtitle"],
            "boat6_course_number": preview6.get("course_number"),
            "boat6_score": score6,
            "boat6_rank_among_six": rank6,
            "decision": decision,
            "grade": grade,
            "partner_candidates": partners,
            "ranked_boats": ranked_boats,
            "metric_coverage": coverage,
        })

    output_rows.sort(key=lambda x: (x["date"], x["stadium_number"], x["race_number"]))
    summary = {
        "generated_at": datetime.now(JST).isoformat(),
        "source_files": len([f for f in os.listdir(RAW_DIR) if f.endswith(".json")]) if os.path.isdir(RAW_DIR) else 0,
        "races_scored": len(output_rows),
        "candidate_count": sum(x["decision"] == "候補" for x in output_rows),
        "cautious_candidate_count": sum(x["decision"] == "慎重候補" for x in output_rows),
        "skip_count": sum(x["decision"] == "見送り" for x in output_rows),
        "method": "各レース内で6艇を比較する相対スコア。全国/当地/モーター/ボート3連対率、平均ST、展示タイムを重み付け。",
        "important_limitations": [
            "スコアは的中確率ではなく、過去データで学習・校正されていない暫定ランキングです。",
            "結果データが含まれるファイルでも、判定にはレース前の選手成績と展示情報のみを使用し、着順・払戻金は参照しません。",
            "展示情報がない場合はその項目を除外し、残りの重みを自動的に再正規化します。",
            "買い目や賭け金は自動決定しません。実運用前に複数日分で時系列検証が必要です。"
        ],
        "errors": errors,
        "recommendations": output_rows,
    }
    os.makedirs("data", exist_ok=True)
    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print("Boat 6 recommendation analysis completed")
    print("Races:", len(output_rows))
    print("A/B candidates:", summary["candidate_count"])
    print("Cautious candidates:", summary["cautious_candidate_count"])
    print("Skip:", summary["skip_count"])
    print("Errors:", len(errors))


if __name__ == "__main__":
    main()
