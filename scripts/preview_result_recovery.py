
#!/usr/bin/env python3
"""Read-only recovery preview. Never modifies source race JSON files."""

import csv
import json
import sys
import urllib.request
from pathlib import Path
from datetime import datetime

BASE_URL = "https://boatraceopenapi.github.io/api/v1"
DATA_DIR = Path("data/races")
OUT_DIR = Path("audit-output")

STATUS_CODES = {
    7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 99
}

FIELDS = [
    "date",
    "stadium_id",
    "stadium_name",
    "race_no",
    "classification",
    "old_resolved",
    "new_resolved",
    "old_values",
    "new_values",
    "missing_boats",
    "conflict_boats",
    "detail",
]


def fetch_json(url):
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "BoatraceAIAnalyzer/1.0"}
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def load_archive(path):
    if not path.exists():
        return None

    with path.open("r", encoding="utf-8") as file:
        return json.load(file)


def unwrap(payload):
    if not isinstance(payload, dict):
        return {}

    data = payload.get("data", payload)
    if not isinstance(data, dict):
        return {}

    programs = data.get("programs", {})
    if not isinstance(programs, dict):
        return {}

    stadiums = programs.get("stadiums", {})
    return stadiums if isinstance(stadiums, dict) else {}


def racer_rows(race):
    if not isinstance(race, dict):
        return {}

    result = race.get("result")
    if not isinstance(result, dict):
        return {}

    racers = result.get("racers", [])
    rows = {}

    if isinstance(racers, dict):
        for key, value in racers.items():
            if isinstance(value, dict):
                boat = str(
                    value.get("entry_number", key)
                ).strip()
                if boat:
                    rows[boat] = value

    elif isinstance(racers, list):
        for value in racers:
            if isinstance(value, dict):
                boat = str(
                    value.get("entry_number", "")
                ).strip()
                if boat:
                    rows[boat] = value

    return rows


def normalize(value):
    if value is None or isinstance(value, bool):
        return None

    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None

    if 1 <= number <= 6 or number in STATUS_CODES:
        return number

    return None


def get_values(race):
    rows = racer_rows(race)
    return {
        str(boat): normalize(
            rows.get(str(boat), {}).get("place_number")
        )
        for boat in range(1, 7)
    }


def resolved(values):
    return all(values[str(n)] is not None for n in range(1, 7))


def json_values(values):
    return json.dumps(
        values,
        ensure_ascii=False,
        sort_keys=True
    )


def compare_race(date_text, stadium_id, stadium,
                 race_no, old_race, new_race):

    old_values = get_values(old_race)
    new_values = get_values(new_race)

    old_ok = resolved(old_values)
    new_ok = resolved(new_values)

    missing = []
    conflicts = []

    for boat in range(1, 7):
        key = str(boat)
        old_value = old_values[key]
        new_value = new_values[key]

        if old_value is None and new_value is not None:
            missing.append(key)

        elif (
            old_value is not None
            and new_value is not None
            and old_value != new_value
        ):
            conflicts.append(key)

    if old_ok:
        classification = "ALREADY_COMPLETE"
        detail = "既存データは6艇分解決済み"

    elif not new_ok:
        classification = "SOURCE_INCOMPLETE"
        detail = "新APIにも未確定または欠損があります"

    elif conflicts:
        classification = "CONFLICT_REVIEW"
        detail = "既存データとAPIの値が一致しません"

    elif missing:
        classification = "SAFE_MERGE_CANDIDATE"
        detail = "既存の確定値と矛盾せず補完候補があります"

    else:
        classification = "SOURCE_INCOMPLETE"
        detail = "補完可能な差分がありません"

    stadium_name = str(
        stadium.get("name", "")
    ) if isinstance(stadium, dict) else ""

    return {
        "date": date_text,
        "stadium_id": stadium_id,
        "stadium_name": stadium_name,
        "race_no": race_no,
        "classification": classification,
        "old_resolved": old_ok,
        "new_resolved": new_ok,
        "old_values": json_values(old_values),
        "new_values": json_values(new_values),
        "missing_boats": ",".join(missing),
        "conflict_boats": ",".join(conflicts),
        "detail": detail,
    }


def process_date(date_text):
    datetime.strptime(date_text, "%Y%m%d")

    url = (
        f"{BASE_URL}/{date_text[:4]}/"
        f"{date_text}.json"
    )

    print("確認開始:", date_text)

    new_payload = fetch_json(url)
    new_stadiums = unwrap(new_payload)

    if not new_stadiums:
        raise ValueError(
            f"{date_text}: APIに競走場データがありません"
        )

    old_path = DATA_DIR / f"{date_text}.json"
    old_payload = load_archive(old_path)

    if old_payload is None:
        raise FileNotFoundError(
            f"既存ファイルがありません: {old_path}"
        )

    old_stadiums = unwrap(old_payload)
    rows = []

    for stadium_id, new_stadium in new_stadiums.items():
        if not isinstance(new_stadium, dict):
            continue

        new_races = new_stadium.get("races", {})
        old_stadium = old_stadiums.get(stadium_id, {})
        old_races = (
            old_stadium.get("races", {})
            if isinstance(old_stadium, dict)
            else {}
        )

        if not isinstance(new_races, dict):
            continue

        for race_no, new_race in new_races.items():
            old_race = old_races.get(race_no)

            if not isinstance(new_race, dict):
                continue

            if not isinstance(old_race, dict):
                rows.append({
                    "date": date_text,
                    "stadium_id": stadium_id,
                    "stadium_name": str(
                        new_stadium.get("name", "")
                    ),
                    "race_no": race_no,
                    "classification": "NO_MATCH",
                    "old_resolved": False,
                    "new_resolved": resolved(
                        get_values(new_race)
                    ),
                    "old_values": "",
                    "new_values": json_values(
                        get_values(new_race)
                    ),
                    "missing_boats": "",
                    "conflict_boats": "",
                    "detail": "既存JSONに同じレースがありません",
                })
                continue

            rows.append(
                compare_race(
                    date_text,
                    stadium_id,
                    new_stadium,
                    race_no,
                    old_race,
                    new_race,
                )
            )

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    output_path = (
        OUT_DIR / f"recovery_preview_{date_text}.csv"
    )

    with output_path.open(
        "w", encoding="utf-8-sig", newline=""
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=FIELDS
        )
        writer.writeheader()
        writer.writerows(rows)

    counts = {}
    for row in rows:
        key = row["classification"]
        counts[key] = counts.get(key, 0) + 1

    print("確認完了:", date_text)
    print("対象レース:", len(rows))
    print("判定:", json.dumps(
        counts, ensure_ascii=False
    ))
    print("出力:", output_path)


def main():
    dates = sys.argv[1:]

    if not dates:
        raise SystemExit(
            "使用方法: python scripts/preview_result_recovery.py YYYYMMDD [YYYYMMDD ...]"
        )

    for date_text in dates:
        process_date(date_text)


if __name__ == "__main__":
    main()
