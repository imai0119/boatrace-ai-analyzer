
#!/usr/bin/env python3
"""Conservative, date-limited BoatRace result recovery."""

import argparse
import csv
import copy
import json
import shutil
import tempfile
import os
import urllib.request
from datetime import datetime
from pathlib import Path

BASE_URL = "https://boatraceopenapi.github.io/api/v1"
DATA_DIR = Path("data/races")
BACKUP_DIR = Path("audit-output/recovery-backups")
REPORT_DIR = Path("audit-output")

# 今回承認した3日分だけを処理する
ALLOWED_DATES = {"20261210", "20261211", "20261214"}

STATUS_CODES = {7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 99}
VALID_CODES = set(range(1, 7)) | STATUS_CODES
FILLABLE_STATES = {"null", "blank", "key_missing"}


def fetch_json(date_text):
    url = f"{BASE_URL}/{date_text[:4]}/{date_text}.json"
    request = urllib.request.Request(
        url, headers={"User-Agent": "BoatraceAIAnalyzer/1.0"}
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def unwrap(payload):
    data = payload.get("data", payload)
    programs = data.get("programs", {})
    stadiums = programs.get("stadiums")
    if not isinstance(stadiums, dict):
        raise ValueError("stadiumsが見つかりません")
    return stadiums


def racer_map(race):
    result = race.get("result") if isinstance(race, dict) else None
    if not isinstance(result, dict):
        return {}, "result_missing"

    racers = result.get("racers")
    if isinstance(racers, dict):
        iterable = racers.items()
    elif isinstance(racers, list):
        iterable = [(None, item) for item in racers]
    else:
        return {}, "racers_missing"

    rows = {}
    for key, row in iterable:
        if not isinstance(row, dict):
            continue
        boat = str(row.get("entry_number", key or "")).strip()
        if boat in rows:
            return {}, "duplicate_boat"
        if boat in {"1", "2", "3", "4", "5", "6"}:
            rows[boat] = row

    return rows, None


def classify(row):
    if row is None:
        return "boat_missing", None

    if "place_number" not in row:
        return "key_missing", None

    raw = row.get("place_number")
    if raw is None:
        return "null", None
    if isinstance(raw, bool):
        return "unknown", None

    if isinstance(raw, int):
        number = raw
    elif isinstance(raw, float) and raw.is_integer():
        number = int(raw)
    elif isinstance(raw, str):
        value = raw.strip()
        if not value:
            return "blank", None
        if not value.lstrip("-").isdigit():
            return "unknown", None
        number = int(value)
    else:
        return "unknown", None

    if number in VALID_CODES:
        state = "numeric_finish" if number in range(1, 7) else "official_status_code"
        return state, number

    return "unknown_numeric_code", number


def inspect_race(old_race, new_race):
    old_rows, old_error = racer_map(old_race)
    new_rows, new_error = racer_map(new_race)

    if old_error or new_error:
        return "STRUCTURE_REVIEW", [], old_error or new_error

    missing = []
    conflicts = []

    for boat in map(str, range(1, 7)):
        old_state, old_value = classify(old_rows.get(boat))
        new_state, new_value = classify(new_rows.get(boat))

        if new_state not in {"numeric_finish", "official_status_code"}:
            return "SOURCE_INCOMPLETE_OR_UNKNOWN", [], f"boat {boat}: {new_state}"

        if old_state in {"numeric_finish", "official_status_code"}:
            if old_value != new_value:
                conflicts.append(boat)
        elif old_state in FILLABLE_STATES:
            missing.append(boat)
        else:
            return "OLD_UNKNOWN_REVIEW", [], f"boat {boat}: {old_state}"

    if conflicts:
        return "CONFLICT_REVIEW", [], ",".join(conflicts)

    if not missing:
        return "ALREADY_COMPLETE", [], ""

    # 欠損艇の既存行が存在することを最終確認
    if any(boat not in old_rows for boat in missing):
        return "STRUCTURE_REVIEW", [], "既存の艇データ行がありません"

    return "SAFE_MERGE_CANDIDATE", missing, ""


def save_atomic(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=".recovery_", suffix=".json", dir=path.parent
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(payload, file, ensure_ascii=False, indent=2)
        Path(temp_name).replace(path)
    finally:
        Path(temp_name).unlink(missing_ok=True)


def process_date(date_text, apply_changes):
    datetime.strptime(date_text, "%Y%m%d")

    path = DATA_DIR / f"{date_text}.json"
    if not path.exists():
        raise FileNotFoundError(path)

    print(f"\n確認開始: {date_text}")

    with path.open("r", encoding="utf-8") as file:
        original = json.load(file)

    old_payload = copy.deepcopy(original)
    old_stadiums = unwrap(old_payload)
    new_stadiums = unwrap(fetch_json(date_text))

    report = []
    changes = []

    for stadium_id, old_stadium in old_stadiums.items():
        if not isinstance(old_stadium, dict):
            continue

        new_stadium = new_stadiums.get(stadium_id)
        if not isinstance(new_stadium, dict):
            continue

        old_races = old_stadium.get("races", {})
        new_races = new_stadium.get("races", {})

        if not isinstance(old_races, dict) or not isinstance(new_races, dict):
            continue

        for race_no, old_race in old_races.items():
            new_race = new_races.get(race_no)
            if not isinstance(old_race, dict) or not isinstance(new_race, dict):
                continue

            status, missing, detail = inspect_race(old_race, new_race)

            report.append({
                "date": date_text,
                "stadium_id": stadium_id,
                "race_no": race_no,
                "classification": status,
                "missing_boats": ",".join(missing),
                "detail": detail,
            })

            if status != "SAFE_MERGE_CANDIDATE":
                continue

            old_rows, _ = racer_map(old_race)
            new_rows, _ = racer_map(new_race)

            for boat in missing:
                # place_number以外の項目には触れない
                old_rows[boat]["place_number"] = new_rows[boat]["place_number"]

            changes.append((stadium_id, race_no, missing))

    counts = {}
    for row in report:
        key = row["classification"]
        counts[key] = counts.get(key, 0) + 1

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORT_DIR / f"safe_merge_{date_text}.csv"
    with report_path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=[
                "date", "stadium_id", "race_no",
                "classification", "missing_boats", "detail"
            ],
        )
        writer.writeheader()
        writer.writerows(report)

    print("判定:", json.dumps(counts, ensure_ascii=False))
    print("補完予定レース:", len(changes))
    print("レポート:", report_path)

    if not apply_changes or not changes:
        print("ドライラン: 元JSONへの変更はありません")
        return

    # 書き込み直前に元ファイルをバックアップ
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    backup_path = BACKUP_DIR / f"{date_text}.json"
    if backup_path.exists():
        raise FileExistsError(f"バックアップが既にあります: {backup_path}")

    shutil.copy2(path, backup_path)

    # 元のルート構造とメタデータを維持して保存
    save_atomic(path, old_payload)

    print("補完反映:", len(changes), "レース")
    print("バックアップ:", backup_path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("dates", nargs="*", default=sorted(ALLOWED_DATES))
    parser.add_argument(
        "--apply",
        action="store_true",
        help="指定した場合だけ元JSONに補完を反映する",
    )
    args = parser.parse_args()

    if not args.dates:
        raise SystemExit("対象日がありません")

    if len(set(args.dates)) != len(args.dates):
        raise SystemExit("同じ日付が重複しています")

    for date_text in args.dates:
        if date_text not in ALLOWED_DATES:
            raise SystemExit(f"許可されていない日付です: {date_text}")

    for date_text in args.dates:
        process_date(date_text, args.apply)


if __name__ == "__main__":
    main()
