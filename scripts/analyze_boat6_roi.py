import json, os
from collections import defaultdict
from datetime import datetime, timezone, timedelta

RAW_DIR = "data/races"
OUTPUT = "data/boat6_roi_analysis.json"
JST = timezone(timedelta(hours=9))

def as_int(v):
    try: return int(v)
    except (TypeError, ValueError): return None

def load_races():
    races, errors, files_read = {}, [], 0
    if not os.path.isdir(RAW_DIR):
        return [], 0, ["data/races directory not found"]
    for filename in sorted(os.listdir(RAW_DIR)):
        if not filename.endswith(".json"): continue
        try:
            with open(os.path.join(RAW_DIR, filename), encoding="utf-8") as f:
                wrapper = json.load(f)
            data = wrapper.get("data", wrapper)
            if isinstance(data, dict) and "programs" not in data:
                data = data.get("data", data)
            stadiums = data.get("programs", {}).get("stadiums", {})
            if not isinstance(stadiums, dict): continue
            files_read += 1
            for sk, stadium in stadiums.items():
                if not isinstance(stadium, dict): continue
                sn = as_int(stadium.get("stadium_number")) or as_int(sk)
                for rk, race in (stadium.get("races") or {}).items():
                    if not isinstance(race, dict): continue
                    result = race.get("result")
                    if not isinstance(result, dict): continue
                    date = race.get("date") or wrapper.get("date")
                    rn = as_int(race.get("race_number")) or as_int(rk)
                    if not date or sn is None or rn is None: continue
                    rr = result.get("racers") or {}
                    rows = rr.values() if isinstance(rr, dict) else rr
                    boat6 = next((x for x in rows if isinstance(x, dict) and
                                  as_int(x.get("entry_number")) == 6), None)
                    if not boat6: continue
                    races[(str(date), sn, rn)] = {
                        "place": as_int(boat6.get("place_number")),
                        "course": as_int(boat6.get("course_number")),
                        "payouts": result.get("payouts") or {}
                    }
        except (OSError, json.JSONDecodeError, AttributeError, TypeError) as e:
            errors.append({"file": filename, "error": str(e)})
    return list(races.values()), files_read, errors

def payout(race, kind, predicate):
    return sum(as_int(x.get("amount")) or 0 for x in (race["payouts"].get(kind) or [])
               if isinstance(x, dict) and predicate(str(x.get("combination", ""))))

def scenario(races, stake, kind, predicate, label):
    cost, returned, hits = stake * len(races), 0, 0
    for race in races:
        amount = payout(race, kind, predicate)
        if amount > 0: hits += 1; returned += amount
    return {"strategy": label, "races": len(races), "stake_yen_per_race": stake,
            "total_cost_yen": cost, "hit_races": hits,
            "hit_rate_percent": round(hits / len(races) * 100, 2) if races else None,
            "payout_yen": returned, "net_yen": returned - cost,
            "roi_percent": round(returned / cost * 100, 2) if cost else None}

def main():
    races, files_read, errors = load_races()
    baselines = {
        "place": scenario(races, 100, "place", lambda c: c == "6", "6号艇複勝・毎レース100円"),
        "quinella_place": scenario(races, 500, "quinella_place",
            lambda c: "6" in c.split("="), "6号艇絡み拡連複5点・各100円"),
        "trifecta": scenario(races, 6000, "trifecta",
            lambda c: "6" in c.split("-"), "6号艇絡み3連単全60点・各100円"),
        "win": scenario(races, 100, "win", lambda c: c == "6", "6号艇単勝・毎レース100円")
    }
    courses = defaultdict(list)
    for r in races:
        if r["course"] in range(1, 7): courses[str(r["course"])].append(r)
    course_summary = {}
    for course, rows in sorted(courses.items()):
        top2 = sum(r["place"] in (1, 2) for r in rows)
        top3 = sum(r["place"] in (1, 2, 3) for r in rows)
        course_summary[course] = {"starts": len(rows), "top2_count": top2,
            "top3_count": top3, "top3_rate_percent": round(top3 / len(rows) * 100, 2)}
    output = {"generated_at": datetime.now(JST).isoformat(), "files_read": files_read,
        "race_count": len(races), "boat_number": 6, "baseline_scenarios": baselines,
        "boat6_by_actual_course": course_summary, "errors": errors,
        "notes": ["保存済み結果に対する仮想購入検証で、実購入履歴ではありません。",
        "払戻金はデータのamount値を使用。", "拡連複は6号艇絡み5点各100円、3連単は6号艇絡み全60点各100円。",
        "返還・欠場等の個別調整や予測による買い目絞り込みは未対応。",
        "6号艇（枠番）と実際の進入コースは別集計。"]}
    os.makedirs("data", exist_ok=True)
    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print("ROI analysis completed", "races:", len(races), "files:", files_read, "errors:", len(errors))
    for key, value in baselines.items():
        print(key, "ROI:", value["roi_percent"], "net:", value["net_yen"])

if __name__ == "__main__": main()
