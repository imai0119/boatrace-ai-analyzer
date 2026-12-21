
#!/usr/bin/env python3
"""Strict, date-limited BoatRace result recovery."""

import argparse
import copy
import csv
import json
import hashlib
import os
import shutil
import tempfile
import urllib.request
from datetime import datetime
from pathlib import Path

BASE_URL = "https://boatraceopenapi.github.io/api/v1"
DATA_DIR = Path("data/races")
BACKUP_DIR = Path("audit-output/recovery-backups")
REPORT_DIR = Path("audit-output")

# Race counts, NULL candidates, wrong-date candidates, verified cancellations.
EXPECTED = {
    "20261202": (144, 108, 0, 12),
    "20261203": (144, 19, 41, 0),
    "20261209": (120, 120, 0, 0),
}
# Previously checked against official results. Abort on any changed input
# or output, including changes outside the finishing places.
VERIFIED = {
    "20261202": (
        "a3eabce7807f575a88a149d5e052735c36237c122c2910bd60106d6ebcad9555",
        "369e89850e7d4dc3b04ed0677e3e028a38995d6111fc7ae19a8e8584a1bfca80",
    ),
    "20261203": (
        "30459713a0c9f8e19875b62b2b71a5b7174dbb800f6556731b7008bd17ca6ea0",
        "1128643b6336f1417d0066dd1d32f897da4cd2bc53a932f1f2885638e758a364",
    ),
    "20261209": (
        "00852bd2f1d75a06bfd310a9b8460bcd9e63939fa17fafd7feb5b9593d6895f3",
        "b572cf8e6fb9d3c41239f904cd791216c04c3d823fce46e6a30aea580a25e0e1",
    ),
}
STATUS_CODES = {7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 99}
VALID_CODES = set(range(1, 7)) | STATUS_CODES


def fetch_json(date_text):
    url = f"{BASE_URL}/{date_text[:4]}/{date_text}.json"
    req = urllib.request.Request(
        url, headers={"User-Agent": "BoatraceAIAnalyzer/1.0"}
    )
    with urllib.request.urlopen(req, timeout=60) as res:
        return json.loads(res.read().decode("utf-8"))

def file_sha256(path):
    digest = hashlib.sha256()

    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)

    return digest.hexdigest()

def unwrap(payload):
    if not isinstance(payload, dict):
        raise ValueError("JSON root is not an object")
    data = payload.get("data", payload)
    if not isinstance(data, dict):
        raise ValueError("data is not an object")
    programs = data.get("programs")
    if not isinstance(programs, dict):
        raise ValueError("programs is missing")
    stadiums = programs.get("stadiums")
    if not isinstance(stadiums, dict):
        raise ValueError("stadiums is missing")
    return stadiums


def get_races(stadium):
    if not isinstance(stadium, dict):
        raise ValueError("stadium is not an object")
    races = stadium.get("races")
    if not isinstance(races, dict):
        raise ValueError("races is missing or invalid")
    return races


def racer_map(race):
    if not isinstance(race, dict):
        raise ValueError("race is not an object")
    result = race.get("result")
    if not isinstance(result, dict):
        raise ValueError("result is missing")
    racers = result.get("racers")
    if isinstance(racers, dict):
        items = racers.items()
    elif isinstance(racers, list):
        items = [(None, x) for x in racers]
    else:
        raise ValueError("racers is missing or invalid")

    rows = {}
    for key, row in items:
        if not isinstance(row, dict):
            raise ValueError("racer row is not an object")
        boat = str(row.get("entry_number", key or "")).strip()
        if boat not in {"1", "2", "3", "4", "5", "6"}:
            continue
        if boat in rows:
            raise ValueError(f"duplicate boat number: {boat}")
        rows[boat] = row

    if set(rows) != set("123456"):
        raise ValueError("not exactly six distinct boat rows")
    return rows


def value_state(row):
    if "place_number" not in row:
        return "missing", None
    raw = row["place_number"]
    if raw is None:
        return "null", None
    if isinstance(raw, bool):
        return "unknown", None
    if isinstance(raw, int):
        number = raw
    elif isinstance(raw, float) and raw.is_integer():
        number = int(raw)
    elif isinstance(raw, str):
        raw_text = raw.strip()
        if not raw_text:
            return "blank", None
        if not raw_text.lstrip("-").isdigit():
            return "unknown", None
        number = int(raw_text)
    else:
        return "unknown", None

    if number not in VALID_CODES:
        return "unknown", number
    return "valid", number


def race_keys(stadiums):
    output = set()
    for sid, stadium in stadiums.items():
        for race_no in get_races(stadium):
            output.add((str(sid), str(race_no)))
    return output


def payload_digest(payload):
    return hashlib.sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")).hexdigest()


def inspect_date(date_text):
    path = DATA_DIR / f"{date_text}.json"
    original_sha256 = file_sha256(path)
    expected_sha, expected_output = VERIFIED[date_text]
    if original_sha256 != expected_sha:
        raise RuntimeError(f"{date_text}: original differs from verified snapshot; re-audit required")
    with path.open("r", encoding="utf-8") as f:
        original = json.load(f)
    if file_sha256(path) != original_sha256:
        raise RuntimeError(f"{date_text}: file changed during inspection")
    api_payload = fetch_json(date_text)
    old_stadiums, api_stadiums = unwrap(original), unwrap(api_payload)
    old_keys, api_keys = race_keys(old_stadiums), race_keys(api_stadiums)
    total, missing_expected, wrong_expected, cancelled_expected = EXPECTED[date_text]
    if old_keys != api_keys or len(old_keys) != total:
        raise RuntimeError(f"{date_text}: race keys/count differ")
    planned = copy.deepcopy(original)
    planned_stadiums = unwrap(planned)
    changes = []
    complete = missing = wrong = cancelled = boat6_numeric = 0
    day = datetime.strptime(date_text, "%Y%m%d").strftime("%Y-%m-%d")

    for sid, race_no in sorted(old_keys):
        o = get_races(planned_stadiums[sid])[race_no]
        a = get_races(api_stadiums[sid])[race_no]
        race_id = (day, int(sid), int(race_no))
        def identity(r):
            return (r["date"], r["stadium_number"], r["race_number"])
        if identity(o) != race_id or identity(a) != race_id:
            raise RuntimeError(f"{date_text} {sid}/{race_no}: program identity mismatch")
        old_rows, api_rows = racer_map(o), racer_map(a)
        old_values = [value_state(old_rows[b]) for b in "123456"]
        api_values = [value_state(api_rows[b]) for b in "123456"]
        if identity(a["result"]) != race_id:
            raise RuntimeError(f"{date_text} {sid}/{race_no}: API result identity mismatch")

        old_null = all(row[0] == "null" for row in old_values)
        if (date_text == "20261202" and sid == "11"):
            if not old_null or not all(row[0] == "null" for row in api_values):
                raise RuntimeError(f"{date_text} {sid}/{race_no}: cancelled race changed")
            if identity(o["result"]) != race_id:
                raise RuntimeError("Cancelled race identity mismatch")
            cancelled += 1
            continue

        if not all(row[0] == "valid" for row in api_values):
            raise RuntimeError(f"{date_text} {sid}/{race_no}: incomplete API result")
        for b in "123456":
            if o["racers"][b]["number"] != a["racers"][b]["number"] or o["racers"][b]["number"] != api_rows[b]["number"]:
                raise RuntimeError(f"{date_text} {sid}/{race_no}: racer registration mismatch")
        if 1 <= api_values[5][1] <= 6:
            boat6_numeric += 1
        old_id = identity(o["result"])
        if old_id != race_id:
            if (date_text != "20261203" or old_id != ("2026-12-02", int(sid), int(race_no))
                    or not all(row[0] == "valid" for row in old_values)):
                raise RuntimeError(f"{date_text} {sid}/{race_no}: unapproved wrong-date result")
            wrong += 1
            action = "REPLACE_WRONG_DATE_RESULT"
        elif old_null:
            missing += 1
            action = "FILL_NULL_RESULT"
        else:
            if not all(row[0] == "valid" for row in old_values) or o["result"] != a["result"]:
                raise RuntimeError(f"{date_text} {sid}/{race_no}: existing result conflict")
            complete += 1
            continue

        for b in "123456":
            changes.append({
                "date": date_text, "stadium_id": sid, "race_no": race_no,
                "boat": b, "action": action, "old_result_date": old_id[0],
                "new_result_date": day,
                "old_value": old_rows[b]["place_number"],
                "new_value": api_rows[b]["place_number"],
            })
        # Copy the verified result object as a unit (including raw status,
        # racer identity, course, start timing, and payout); leave programs
        # and previews intact.
        o["result"] = copy.deepcopy(a["result"])

    if (missing, wrong, cancelled, complete) != (
        missing_expected, wrong_expected, cancelled_expected,
        total - missing_expected - wrong_expected - cancelled_expected,
    ):
        raise RuntimeError(f"{date_text}: candidate counts differ")
    planned["races_with_results"] = total - cancelled
    planned["races_with_boat6_numeric_place"] = boat6_numeric
    if payload_digest(planned) != expected_output:
        raise RuntimeError(f"{date_text}: output differs from officially cross-checked snapshot; re-audit required")
    print(f"{date_text}: NULL={missing}, wrong-date={wrong}, cancelled={cancelled}, protected={complete}, verified snapshot=OK")
    return (path, original, planned, changes, missing + wrong, complete, original_sha256)


def write_temp(path, payload):
    fd, temp_name = tempfile.mkstemp(
        prefix=".recovery_",
        suffix=".json",
        dir=str(path.parent)
    )

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.write("\n")

        with open(temp_name, "r", encoding="utf-8") as f:
            written = json.load(f)

        if written != payload:
            raise RuntimeError(
                f"Temporary JSON verification failed: {path}"
            )

        return Path(temp_name)

    except Exception:
        Path(temp_name).unlink(missing_ok=True)
        raise

def verify_saved(path, changes, expected_payload):
    with path.open("r", encoding="utf-8") as f:
        saved = json.load(f)

    if saved != expected_payload:
        raise RuntimeError(f"Full JSON verification failed: {path}")

    stadiums = unwrap(saved)

    for item in changes:
        race = get_races(stadiums[item["stadium_id"]])[item["race_no"]]
        rows = racer_map(race)
        state, value = value_state(rows[item["boat"]])
        expected_state, expected_value = value_state(
            {"place_number": item["new_value"]}
        )
        if state != expected_state or value != expected_value:
            raise RuntimeError(
                f"Post-save verification failed: {item}"
            )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("dates", nargs="*", default=sorted(EXPECTED))
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    if len(set(args.dates)) != len(args.dates):
        raise SystemExit("Duplicate dates are not allowed")
    if set(args.dates) != set(EXPECTED):
        raise SystemExit("All three approved dates must be supplied together")

    for date_text in args.dates:
        datetime.strptime(date_text, "%Y%m%d")

    # 全日付を先に検証。1日でも失敗すれば書き込みなし。
    inspected = []
    all_changes = []
    for date_text in args.dates:
        result = inspect_date(date_text)
        inspected.append(result)
        all_changes.extend(result[3])
        print(
            date_text,
            "races=", EXPECTED[date_text][0],
            "candidates=", result[4],
            "already_complete=", result[5],
        )

    if len(all_changes) != 288 * 6:
        raise RuntimeError(
            f"Expected 1728 boat rows, got {len(all_changes)}"
        )

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORT_DIR / "safe_recovery_plan.csv"
    with report_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=[
                "date", "stadium_id", "race_no", "boat",
                "action", "old_result_date", "new_result_date", "old_value", "new_value"
            ]
        )
        writer.writeheader()
        writer.writerows(all_changes)

    print("全日付の事前検証成功。復旧候補288レース。")
    print("変更予定の艇データ:", len(all_changes))
    print("計画レポート:", report_path)

    if not args.apply:
        print("DRY RUN: 元JSONは変更していません。")
        return

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)

    for path, _, _, _, _, _, _ in inspected:
        backup = BACKUP_DIR / path.name
        if backup.exists():
            raise RuntimeError(f"Backup already exists: {backup}")

    temps = []
    replaced = []

    try:
        # 全ファイルの一時JSONを先に作成・検証
        for path, _, planned, _, _, _, _ in inspected:
            temps.append((path, write_temp(path, planned)))

        # 元ファイルが読み込み後に変更されていないか確認
        for path, _, _, _, _, _, original_sha256 in inspected:
            if file_sha256(path) != original_sha256:
                raise RuntimeError(
                    f"Original JSON changed after inspection: {path}"
                )

        # バックアップを作成して原本との完全一致を確認
        for path, _, _, _, _, _, original_sha256 in inspected:
            backup = BACKUP_DIR / path.name
            shutil.copy2(path, backup)
            if file_sha256(backup) != original_sha256:
                raise RuntimeError(
                    f"Backup verification failed: {backup}"
                )

        # 置換直前にも原本を再確認
        for path, _, _, _, _, _, original_sha256 in inspected:
            if file_sha256(path) != original_sha256:
                raise RuntimeError(
                    f"Original JSON changed before replace: {path}"
                )

        # 3ファイルを順次置換
        for path, temp_path in temps:
            os.replace(temp_path, path)
            replaced.append(path)

        # JSON全体と補完した値を再確認
        for path, _, planned, changes, _, _, _ in inspected:
            verify_saved(path, changes, planned)

        print("復旧反映と保存後の全JSON検証が完了しました。")

    except Exception:
        # 失敗時はバックアップから原本を復元
        for path in reversed(replaced):
            backup = BACKUP_DIR / path.name
            expected_hash = next(
                digest
                for original_path, _, _, _, _, _, digest in inspected
                if original_path == path
            )

            if backup.exists():
                fd, restore_name = tempfile.mkstemp(
                    prefix=".restore_",
                    suffix=".json",
                    dir=str(path.parent)
                )
                os.close(fd)

                try:
                    shutil.copy2(backup, restore_name)

                    if file_sha256(Path(restore_name)) != expected_hash:
                        raise RuntimeError(
                            f"Restore copy verification failed: {path}"
                        )

                    os.replace(restore_name, path)

                    if file_sha256(path) != expected_hash:
                        raise RuntimeError(
                            f"Restored original verification failed: {path}"
                        )
                finally:
                    Path(restore_name).unlink(missing_ok=True)

        raise
    finally:
        for _, temp_path in temps:
            temp_path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()

