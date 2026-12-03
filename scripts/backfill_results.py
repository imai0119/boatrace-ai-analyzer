
import copy
import json
import os
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone, timedelta

JST = timezone(timedelta(hours=9))
OUTPUT_DIR = "data/races"
BASE_URL = "https://boatraceopenapi.github.io/api/v1"


def fetch_json(url):
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "BoatraceAIAnalyzer/1.0"}
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def racer_rows(result):
    if not isinstance(result, dict):
        return []

    racers = result.get("racers", [])
    if isinstance(racers, dict):
        return [r for r in racers.values() if isinstance(r, dict)]
    if isinstance(racers, list):
        return [r for r in racers if isinstance(r, dict)]
    return []


def has_complete_result(race):
    result = race.get("result") if isinstance(race, dict) else None
    racers = racer_rows(result)

    entries = {
        str(r.get("entry_number", "")): r
        for r in racers
    }

    if not all(str(n) in entries for n in range(1, 7)):
        return False

    return all(
        r.get("place_number") is not None
        and str(r.get("place_number")).strip() != ""
        for r in entries.values()
    )


def merge_old_results(new_payload, old_payload):
    old_data = old_payload.get("data", old_payload)
    new_stadiums = new_payload["programs"]["stadiums"]
    old_stadiums = old_data.get("programs", {}).get("stadiums", {})
    preserved = 0

    for stadium_key, old_stadium in old_stadiums.items():
        new_stadium = new_stadiums.get(stadium_key)
        if not isinstance(old_stadium, dict) or not isinstance(new_stadium, dict):
            continue

        old_races = old_stadium.get("races", {})
        new_races = new_stadium.get("races", {})

        for race_key, old_race in old_races.items():
            new_race = new_races.get(race_key)

            if not isinstance(old_race, dict) or not isinstance(new_race, dict):
                continue

            if has_complete_result(old_race) and not has_complete_result(new_race):
                new_race["result"] = copy.deepcopy(old_race["result"])
                preserved += 1

    return preserved


def save_json(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, temp_path = tempfile.mkstemp(
        prefix=".tmp_",
        suffix=".json",
        dir=os.path.dirname(path)
    )

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(payload, file, ensure_ascii=False, indent=2)
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


def process_date(date_text):
    date = datetime.strptime(date_text, "%Y%m%d")
    year = date.strftime("%Y")
    url = f"{BASE_URL}/{year}/{date_text}.json"

    print("取得開始:", date_text)
    payload = fetch_json(url)

    stadiums = payload.get("programs", {}).get("stadiums", {})
    if not isinstance(stadiums, dict) or not stadiums:
        raise ValueError("レースデータが見つかりません")

    race_count = sum(
        len(s.get("races", {}))
        for s in stadiums.values()
        if isinstance(s, dict) and isinstance(s.get("races"), dict)
    )

    if race_count == 0:
        raise ValueError("レース件数が0件です")

    path = os.path.join(OUTPUT_DIR, date_text + ".json")
    preserved = 0

    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as file:
            old_payload = json.load(file)
        preserved = merge_old_results(payload, old_payload)

    completed = sum(
        1
        for stadium in stadiums.values()
        if isinstance(stadium, dict)
        for race in stadium.get("races", {}).values()
        if isinstance(race, dict) and has_complete_result(race)
    )

    boat6_places = sum(
        1
        for stadium in stadiums.values()
        if isinstance(stadium, dict)
        for race in stadium.get("races", {}).values()
        if isinstance(race, dict)
        for racer in racer_rows(race.get("result"))
        if str(racer.get("entry_number", "")) == "6"
        and str(racer.get("place_number", "")).isdigit()
        and 1 <= int(racer["place_number"]) <= 6
    )

    output = {
        "collected_at": datetime.now(JST).isoformat(),
        "source": url,
        "date": date.strftime("%Y-%m-%d"),
        "race_count": race_count,
        "races_with_results": completed,
        "races_with_boat6_numeric_place": boat6_places,
        "preserved_completed_results": preserved,
        "data": payload
    }

    save_json(path, output)

    print(
        "完了:", date_text,
        "レース:", race_count,
        "確定結果:", completed,
        "6号艇着順:", boat6_places,
        "旧結果の保護:", preserved
    )


def main():
    dates = sys.argv[1:] or ["20261130"]

    for date_text in dates:
        process_date(date_text)


if __name__ == "__main__":
    main()
