
#!/usr/bin/env python3
"""Read-only, conservative result recovery preview for BoatRace archives.

This script NEVER modifies data/races/*.json.
It preserves raw place_number values in the report and refuses to classify
unknown values as safe merge candidates.
"""
from __future__ import annotations

import csv
import json
import sys
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

BASE_URL = "https://boatraceopenapi.github.io/api/v1"
DATA_DIR = Path("data/races")
OUT_DIR = Path("audit-output")

STATUS_CODES = {7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 99}
VALID_CODES = set(range(1, 7)) | STATUS_CODES

FIELDS = [
    "date", "stadium_id", "stadium_name", "race_no", "classification",
    "old_resolved", "new_resolved", "old_raw_values", "new_raw_values",
    "old_states", "new_states", "missing_boats", "conflict_boats",
    "unknown_old_boats", "unknown_new_boats", "detail",
]


def fetch_json(url: str) -> Any:
    request = urllib.request.Request(
        url, headers={"User-Agent": "BoatraceAIAnalyzer/1.0"}
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as file:
        return json.load(file)


def unwrap(payload: Any) -> dict:
    if not isinstance(payload, dict):
        raise TypeError("JSONルートがobjectではありません")
    data = payload.get("data", payload)
    if not isinstance(data, dict):
        raise TypeError("dataがobjectではありません")
    programs = data.get("programs")
    if not isinstance(programs, dict):
        raise KeyError("data.programs がありません")
    stadiums = programs.get("stadiums")
    if not isinstance(stadiums, dict):
        raise KeyError("data.programs.stadiums がありません")
    return stadiums


def racer_rows(race: Any) -> dict[str, dict]:
    if not isinstance(race, dict):
        return {}
    result = race.get("result")
    if not isinstance(result, dict):
        return {}
    racers = result.get("racers", [])
    rows: dict[str, dict] = {}
    if isinstance(racers, dict):
        iterable = racers.items()
        for key, value in iterable:
            if isinstance(value, dict):
                boat = str(value.get("entry_number", key)).strip()
                if boat:
                    rows[boat] = value
    elif isinstance(racers, list):
        for value in racers:
            if isinstance(value, dict):
                boat = str(value.get("entry_number", "")).strip()
                if boat:
                    rows[boat] = value
    return rows


def classify_raw(row: dict | None) -> tuple[str, Any, int | None]:
    if row is None:
        return "boat_missing", None, None
    if "place_number" not in row:
        return "key_missing", None, None

    raw = row.get("place_number")
    if raw is None:
        return "null", raw, None
    if isinstance(raw, bool):
        return "unknown", raw, None

    if isinstance(raw, int):
        number = raw
    elif isinstance(raw, float):
        if not raw.is_integer():
            return "unknown", raw, None
        number = int(raw)
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            return "blank", raw, None
        if not text.lstrip("-").isdigit():
            return "unknown", raw, None
        number = int(text)
    else:
        return "unknown", raw, None

    if number in range(1, 7):
        return "numeric_finish", raw, number
    if number in STATUS_CODES:
        return "official_status_code", raw, number
    return "unknown_numeric_code", raw, number


def get_values(race: Any) -> dict[str, dict]:
    rows = racer_rows(race)
    output = {}
    for boat in range(1, 7):
        state, raw, code = classify_raw(rows.get(str(boat)))
        output[str(boat)] = {"state": state, "raw": raw, "code": code}
    return output


def resolved(values: dict[str, dict]) -> bool:
    return all(values[str(n)]["state"] in
               ("numeric_finish", "official_status_code")
               for n in range(1, 7))


def compact(values: dict[str, dict], field: str) -> str:
    return json.dumps(
        {boat: item[field] for boat, item in values.items()},
        ensure_ascii=False, sort_keys=True
    )


def compare_race(date_text: str, stadium_id: str, stadium: Any,
                 race_no: str, old_race: Any, new_race: Any) -> dict:
    old = get_values(old_race)
    new = get_values(new_race)
    old_ok, new_ok = resolved(old), resolved(new)

    missing, conflicts, unknown_old, unknown_new = [], [], [], []
    unresolved_old_states = {"boat_missing", "key_missing", "null", "blank"}
    valid_states = {"numeric_finish", "official_status_code"}

    for boat in map(str, range(1, 7)):
        os, ns = old[boat]["state"], new[boat]["state"]
        oc, nc = old[boat]["code"], new[boat]["code"]

        if os in unresolved_old_states and ns in valid_states:
            missing.append(boat)
        if os in valid_states and ns in valid_states and oc != nc:
            conflicts.append(boat)
        if os not in valid_states and os not in unresolved_old_states:
            unknown_old.append(boat)
        if ns not in valid_states:
            if ns not in ("boat_missing", "key_missing", "null", "blank"):
                unknown_new.append(boat)

    if old_ok:
        classification, detail = "ALREADY_COMPLETE", "既存データは6艇分解決済み"
    elif unknown_old:
        classification, detail = "OLD_UNKNOWN_REVIEW", "既存データに未定義値があり自動補完禁止"
    elif unknown_new:
        classification, detail = "SOURCE_UNKNOWN_REVIEW", "APIに未定義値があり自動補完禁止"
    elif not new_ok:
        classification, detail = "SOURCE_INCOMPLETE", "API側にも欠損または未確定があります"
    elif conflicts:
        classification, detail = "CONFLICT_REVIEW", "既存確定値とAPI値が一致しません"
    elif missing:
        classification, detail = "SAFE_MERGE_CANDIDATE", "既存値と矛盾せず補完候補があります"
    else:
        classification, detail = "MANUAL_REVIEW", "自動判定できないため目視確認が必要です"

    stadium_name = stadium.get("name", "") if isinstance(stadium, dict) else ""
    return {
        "date": date_text, "stadium_id": stadium_id,
        "stadium_name": str(stadium_name), "race_no": race_no,
        "classification": classification, "old_resolved": old_ok,
        "new_resolved": new_ok,
        "old_raw_values": compact(old, "raw"),
        "new_raw_values": compact(new, "raw"),
        "old_states": compact(old, "state"),
        "new_states": compact(new, "state"),
        "missing_boats": ",".join(missing),
        "conflict_boats": ",".join(conflicts),
        "unknown_old_boats": ",".join(unknown_old),
        "unknown_new_boats": ",".join(unknown_new),
        "detail": detail,
    }


def simple_row(date_text: str, stadium_id: str, stadium: Any,
               race_no: str, classification: str, detail: str,
               old_race: Any = None, new_race: Any = None) -> dict:
    old = get_values(old_race) if old_race is not None else None
    new = get_values(new_race) if new_race is not None else None
    name = stadium.get("name", "") if isinstance(stadium, dict) else ""
    return {
        "date": date_text, "stadium_id": stadium_id,
        "stadium_name": str(name), "race_no": race_no,
        "classification": classification,
        "old_resolved": resolved(old) if old is not None else False,
        "new_resolved": resolved(new) if new is not None else False,
        "old_raw_values": compact(old, "raw") if old is not None else "",
        "new_raw_values": compact(new, "raw") if new is not None else "",
        "old_states": compact(old, "state") if old is not None else "",
        "new_states": compact(new, "state") if new is not None else "",
        "missing_boats": "", "conflict_boats": "",
        "unknown_old_boats": "", "unknown_new_boats": "",
        "detail": detail,
    }


def process_date(date_text: str) -> None:
    datetime.strptime(date_text, "%Y%m%d")
    url = f"{BASE_URL}/{date_text[:4]}/{date_text}.json"
    print("確認開始:", date_text)

    new_stadiums = unwrap(fetch_json(url))
    old_path = DATA_DIR / f"{date_text}.json"
    if not old_path.exists():
        raise FileNotFoundError(f"既存ファイルがありません: {old_path}")
    old_stadiums = unwrap(load_json(old_path))

    rows = []
    stadium_ids = sorted(set(old_stadiums) | set(new_stadiums))
    for stadium_id in stadium_ids:
        old_stadium = old_stadiums.get(stadium_id)
        new_stadium = new_stadiums.get(stadium_id)
        old_races = old_stadium.get("races", {}) if isinstance(old_stadium, dict) else {}
        new_races = new_stadium.get("races", {}) if isinstance(new_stadium, dict) else {}
        if not isinstance(old_races, dict):
            old_races = {}
        if not isinstance(new_races, dict):
            new_races = {}
        stadium_for_name = new_stadium if isinstance(new_stadium, dict) else old_stadium
        for race_no in sorted(set(old_races) | set(new_races), key=str):
            old_race = old_races.get(race_no)
            new_race = new_races.get(race_no)
            if not isinstance(old_race, dict):
                rows.append(simple_row(
                    date_text, stadium_id, stadium_for_name, str(race_no),
                    "OLD_RACE_MISSING", "APIにはありますが既存JSONにレースがありません",
                    new_race=new_race
                ))
            elif not isinstance(new_race, dict):
                rows.append(simple_row(
                    date_text, stadium_id, stadium_for_name, str(race_no),
                    "SOURCE_RACE_MISSING", "既存JSONにはありますがAPIにレースがありません",
                    old_race=old_race
                ))
            else:
                rows.append(compare_race(
                    date_text, stadium_id, stadium_for_name,
                    str(race_no), old_race, new_race
                ))

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    output_path = OUT_DIR / f"recovery_preview_{date_text}.csv"
    with output_path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    counts: dict[str, int] = {}
    for row in rows:
        key = row["classification"]
        counts[key] = counts.get(key, 0) + 1
    print("確認完了:", date_text)
    print("対象レース:", len(rows))
    print("判定:", json.dumps(counts, ensure_ascii=False))
    print("出力:", output_path)


def main() -> None:
    dates = sys.argv[1:]
    if not dates:
        raise SystemExit(
            "使用方法: python scripts/preview_result_recovery.py YYYYMMDD [YYYYMMDD ...]"
        )
    for date_text in dates:
        process_date(date_text)


if __name__ == "__main__":
    main()
