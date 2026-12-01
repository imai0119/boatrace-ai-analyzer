
import copy
import json
import os
import tempfile
import urllib.request
from datetime import datetime, timezone, timedelta

JST = timezone(timedelta(hours=9))
API_URL = "https://boatraceopenapi.github.io/api/v1/today.json"
OUTPUT_DIR = "data/races"


def fetch_json(url):
    request = urllib.request.Request(
        url, headers={"User-Agent": "BoatraceAIAnalyzer/1.0"}
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def atomic_save(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, temp_path = tempfile.mkstemp(
        prefix=".tmp_", suffix=".json", dir=os.path.dirname(path)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(payload, file, ensure_ascii=False, indent=2)
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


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
    if len(racers) < 6:
        return False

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


def boat6_has_numeric_place(race):
    result = race.get("result") if isinstance(race, dict) else None
    for racer in racer_rows(result):
        if str(racer.get("entry_number", "")) == "6":
            try:
                place = int(racer.get("place_number"))
                return 1 <= place <= 6
            except (TypeError, ValueError):
                return False
    return False


def merge_completed_results(new_payload, old_payload):
    new_stadiums = new_payload.get("programs", {}).get("stadiums", {})
    old_data = old_payload.get("data", old_payload)
    old_stadiums = old_data.get("programs", {}).get("stadiums", {})

    preserved = 0
    for stadium_key, old_stadium in old_stadiums.items():
        new_stadium = new_stadiums.get(stadium_key)
        if not isinstance(old_stadium, dict) or not isinstance(new_stadium, dict):
            continue

        old_races = old_stadium.get("races", {})
        new_races = new_stadium.get("races", {})
        if not isinstance(old_races, dict) or not isinstance(new_races, dict):
            continue

        for race_key, old_race in old_races.items():
            new_race = new_races.get(race_key)
            if not isinstance(old_race, dict) or not isinstance(new_race, dict):
                continue

            if has_complete_result(old_race) and not has_complete_result(new_race):
                new_race["result"] = copy.deepcopy(old_race.get("result"))
                preserved += 1

    return preserved


def main():
    now = datetime.now(JST)
    payload = fetch_json(API_URL)
    programs = payload.get("programs")
    stadiums = programs.get("stadiums") if isinstance(programs, dict) else None

    if not isinstance(stadiums, dict) or not stadiums:
        raise ValueError("API response has no programs.stadiums data")

    race_count = sum(
        len(stadium.get("races", {}))
        for stadium in stadiums.values()
        if isinstance(stadium, dict)
        and isinstance(stadium.get("races"), dict)
    )

    if race_count == 0:
        raise ValueError("No race records found in API response")

    path = os.path.join(OUTPUT_DIR, now.strftime("%Y%m%d") + ".json")
    preserved = 0

    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as file:
                old_payload = json.load(file)
            preserved = merge_completed_results(payload, old_payload)
        except (OSError, json.JSONDecodeError, AttributeError):
            print("Warning: previous archive could not be merged")

    races_with_results = 0
    races_with_boat6_place = 0

    for stadium in stadiums.values():
        if not isinstance(stadium, dict):
            continue
        races = stadium.get("races", {})
        if not isinstance(races, dict):
            continue

        for race in races.values():
            if has_complete_result(race):
                races_with_results += 1
            if boat6_has_numeric_place(race):
                races_with_boat6_place += 1

    output = {
        "collected_at": now.isoformat(),
        "source": API_URL,
        "date": now.strftime("%Y-%m-%d"),
        "race_count": race_count,
        "races_with_results": races_with_results,
        "races_with_boat6_numeric_place": races_with_boat6_place,
        "preserved_completed_results": preserved,
        "data": payload
    }

    atomic_save(path, output)

    print(
        "Date:", output["date"],
        "Stadiums:", len(stadiums),
        "Races:", race_count,
        "Completed results:", races_with_results,
        "Boat 6 numeric places:", races_with_boat6_place,
        "Preserved previous results:", preserved
    )


if __name__ == "__main__":
    main()
