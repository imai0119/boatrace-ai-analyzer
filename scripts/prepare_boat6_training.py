
import json
import glob
import os
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta

RAW_DIR = "data/races"
OUTPUT = "data/boat6_training_diagnostics.json"
JST = timezone(timedelta(hours=9))

BOATS = {"1", "2", "3", "4", "5", "6"}

ENTRY_FEATURES = [
    "national_top_3_percent",
    "local_top_3_percent",
    "motor_top_3_percent",
    "boat_top_3_percent",
    "average_start_timing",
]

PREVIEW_FEATURES = [
    "course_number",
    "start_timing",
    "exhibition_time",
]


def is_valid_number(value):
    if value is None or isinstance(value, bool):
        return False
    try:
        number = float(value)
        return number == number and abs(number) != float("inf")
    except (TypeError, ValueError):
        return False


def valid_place(value):
    """着順が整数1〜6の場合だけ数値着順として認める。"""
    if value is None or isinstance(value, bool):
        return None

    text = str(value).strip()
    if text not in {"1", "2", "3", "4", "5", "6"}:
        return None

    return int(text)


def get_rows(container):
    """艇データを艇番キー付きの行に統一する。"""
    if isinstance(container, dict):
        return [
            (str(key).strip(), value)
            for key, value in container.items()
        ]

    if isinstance(container, list):
        return [
            (str(index), value)
            for index, value in enumerate(container, start=1)
        ]

    return []

def get_race_key(race, wrapper, stadium_key, race_key):
    date = race.get("date") or wrapper.get("date")
    stadium = race.get("stadium_number") or stadium_key
    number = race.get("race_number") or race_key

    try:
        stadium = int(stadium)
        number = int(number)
    except (TypeError, ValueError):
        return None

    if not date:
        return None

    date = str(date).strip()

    return (date, stadium, number)


def inspect_entries(race):
    """予測に使う出走表データのみを検査する。"""
    racers = race.get("racers")
    if not isinstance(racers, dict):
        return {}, ["racers_not_dict"]

    rows = {}
    issues = []

    for key, item in racers.items():
        key = str(key).strip()

        if key not in BOATS:
            issues.append("invalid_entry_key")
            continue

        if not isinstance(item, dict):
            issues.append("invalid_entry_row")
            continue

        if key in rows:
            issues.append("duplicate_entry_key")
            continue

        actual = str(item.get("entry_number", "")).strip()

        if actual != key:
            issues.append("entry_key_mismatch")
            continue

        rows[key] = item

    if BOATS - set(rows):
        issues.append("missing_entry_boat")

    return rows, sorted(set(issues))

def inspect_results(race):
    """確定結果は学習ラベルの検査にだけ使う。"""
    result = race.get("result")

    if not isinstance(result, dict):
        return {}, ["result_missing"]

    raw_rows = result.get("racers")
    if not isinstance(raw_rows, (dict, list)):
        return {}, ["result_racers_invalid"]

    rows = get_rows(raw_rows)
    by_boat = {}
    issues = []

    for key, item in rows:
        if not isinstance(item, dict):
            issues.append("invalid_result_row")
            continue

        actual = str(item.get("entry_number", "")).strip()

        if actual not in BOATS:
            issues.append("invalid_result_entry")
            continue

        if key in BOATS and key != actual:
            issues.append("result_key_mismatch")
            continue

        if actual in by_boat:
            issues.append("duplicate_result_boat")
            continue

        by_boat[actual] = item

    if BOATS - set(by_boat):
        issues.append("incomplete_result_boats")

    return by_boat, sorted(set(issues))

def inspect_preview(race):
    preview = race.get("preview")

    if not isinstance(preview, dict):
        return {}, ["preview_missing"]

    raw_rows = preview.get("racers")
    if not isinstance(raw_rows, (dict, list)):
        return {}, ["preview_racers_invalid"]

    rows = get_rows(raw_rows)
    by_boat = {}
    issues = []

    for key, item in rows:
        if not isinstance(item, dict):
            issues.append("invalid_preview_row")
            continue

        actual = str(item.get("entry_number", "")).strip()

        if actual not in BOATS:
            issues.append("invalid_preview_entry")
            continue

        if key in BOATS and key != actual:
            issues.append("preview_key_mismatch")
            continue

        if actual in by_boat:
            issues.append("duplicate_preview_boat")
            continue

        by_boat[actual] = item

    if BOATS - set(by_boat):
        issues.append("incomplete_preview_boats")

    return by_boat, sorted(set(issues))

def main():
    files = sorted(glob.glob(os.path.join(RAW_DIR, "*.json")))

    if not files:
        raise SystemExit("診断対象のJSONファイルがありません")

    race_records = defaultdict(list)
    file_errors = []
    file_race_counts = {}

    for path in files:
        filename = os.path.basename(path)

        try:
            with open(path, "r", encoding="utf-8") as f:
                wrapper = json.load(f)

            data = wrapper.get("data", wrapper)
            if not isinstance(data, dict):
                raise ValueError("dataが辞書形式ではありません")

            programs = data.get("programs", {})
            stadiums = programs.get("stadiums", {})

            if not isinstance(stadiums, dict):
                raise ValueError("stadiumsが辞書形式ではありません")

            count = 0

            for stadium_key, stadium in stadiums.items():
                if not isinstance(stadium, dict):
                    continue

                races = stadium.get("races", {})
                if not isinstance(races, dict):
                    continue

                for race_key, race in races.items():
                    if not isinstance(race, dict):
                        continue

                    count += 1
                    key = get_race_key(
                        race, wrapper, stadium_key, race_key
                    )

                    if key is None:
                        file_errors.append({
                            "file": filename,
                            "reason": "invalid_race_key",
                            "stadium_key": str(stadium_key),
                            "race_key": str(race_key),
                        })
                        continue

                    race_records[key].append({
                        "file": filename,
                        "race": race,
                    })

            file_race_counts[filename] = count

        except Exception as exc:
            file_errors.append({
                "file": filename,
                "reason": "file_read_error",
                "detail": str(exc),
            })

    totals = Counter()
    entry_coverage = Counter()
    preview_coverage = Counter()
    boat6_places = Counter()
    issue_counts = Counter()
    incomplete_samples = []

    duplicate_races = []
    eligible_boat6 = 0
    eligible_all_six = 0
    eligible_with_preview = 0

    for key, records in sorted(race_records.items()):
        totals["unique_races"] += 1

        if len(records) > 1:
            totals["duplicate_races"] += 1
            duplicate_races.append({
                "race_key": list(key),
                "files": [r["file"] for r in records],
            })
            issue_counts["duplicate_race_key"] += 1

            # 重複レースはどれか一つを勝手に採用しない
            continue

        record = records[0]
        race = record["race"]

        entry_rows, entry_issues = inspect_entries(race)
        result_rows, result_issues = inspect_results(race)
        preview_rows, preview_issues = inspect_preview(race)

        for issue in entry_issues:
            issue_counts[issue] += 1

        for issue in result_issues:
            issue_counts[issue] += 1

        for issue in preview_issues:
            issue_counts[issue] += 1

        totals["races_checked"] += 1

        if len(entry_rows) == 6:
            totals["six_entry_races"] += 1

        for boat in BOATS:
            row = entry_rows.get(boat)
            if not row:
                continue

            for field in ENTRY_FEATURES:
                if is_valid_number(row.get(field)):
                    entry_coverage[field] += 1

            preview = preview_rows.get(boat)
            if preview:
                for field in PREVIEW_FEATURES:
                    if is_valid_number(preview.get(field)):
                        preview_coverage[field] += 1

        boat6_result = result_rows.get("6")
        boat6_place = (
            valid_place(boat6_result.get("place_number"))
            if boat6_result else None
        )

        if boat6_place is not None:
            boat6_places[str(boat6_place)] += 1

        # 基本学習対象：6艇の出走表と6号艇の数値着順
        if len(entry_rows) == 6 and boat6_place is not None:
            eligible_boat6 += 1

        # 全艇学習対象：6艇すべての着順が1〜6の完全な並び
        places = []

        for boat in sorted(BOATS):
            row = result_rows.get(boat)
            place = valid_place(row.get("place_number")) if row else None
            places.append(place)

        complete_permutation = (
            len(result_rows) == 6
            and all(place is not None for place in places)
            and sorted(places) == [1, 2, 3, 4, 5, 6]
        )

        if len(entry_rows) == 6 and complete_permutation:
            eligible_all_six += 1

        if len(entry_rows) == 6 and len(preview_rows) == 6:
            eligible_with_preview += 1

        reasons = []

        if len(entry_rows) != 6:
            reasons.append("entry_data_incomplete")

        if boat6_place is None:
            reasons.append("boat6_result_not_numeric_1_to_6")

        if len(result_rows) != 6:
            reasons.append("result_data_incomplete")

        if not complete_permutation:
            reasons.append("result_not_complete_permutation")

        if len(preview_rows) != 6:
            reasons.append("preview_data_incomplete")

        if reasons:
            totals["races_with_issues"] += 1
            for reason in reasons:
                issue_counts[reason] += 1

            if len(incomplete_samples) < 100:
                incomplete_samples.append({
                    "race_key": list(key),
                    "file": record["file"],
                    "reasons": reasons,
                })

    # 分母は実際に存在する出走表の艇データ数
    total_entry_slots = 0
    total_preview_slots = 0

    for records in race_records.values():
        if len(records) != 1:
            continue

        race = records[0]["race"]
        entry_rows, _ = inspect_entries(race)
        preview_rows, _ = inspect_preview(race)

        total_entry_slots += len(entry_rows)
        total_preview_slots += len(preview_rows)

    output = {
        "generated_at": datetime.now(JST).isoformat(),
        "read_only": True,
        "source_directory": RAW_DIR,
        "source_file_count": len(files),
        "file_race_counts": file_race_counts,
        "file_errors": file_errors,
        "counts": {
            "total_race_records": sum(file_race_counts.values()),
            "unique_races": totals["unique_races"],
            "races_checked": totals["races_checked"],
            "duplicate_races": totals["duplicate_races"],
            "six_entry_races": totals["six_entry_races"],
            "boat6_training_eligible": eligible_boat6,
            "all_six_training_eligible": eligible_all_six,
            "six_entry_with_full_preview": eligible_with_preview,
            "races_with_issues": totals["races_with_issues"],
        },
        "boat6_place_distribution": dict(sorted(boat6_places.items())),
        "entry_feature_coverage": {
            field: {
                "available": entry_coverage[field],
                "denominator": total_entry_slots,
            }
            for field in ENTRY_FEATURES
        },
        "preview_feature_coverage": {
            field: {
                "available": preview_coverage[field],
                "denominator": total_preview_slots,
            }
            for field in PREVIEW_FEATURES
        },
        "issue_counts": dict(sorted(issue_counts.items())),
        "duplicate_race_samples": duplicate_races[:100],
        "incomplete_race_samples": incomplete_samples,
        "training_rules": {
            "boat6_training": (
                "6艇の出走表が揃い、6号艇の確定着順が1〜6の数値であること"
            ),
            "all_six_training": (
                "6艇の出走表が揃い、全艇の着順が1〜6の重複なしであること"
            ),
            "preview_is_optional": True,
            "result_is_label_only": True,
            "duplicate_races_are_excluded": True,
            "zero_is_valid_numeric_value": True,
        },
    }

    os.makedirs("data", exist_ok=True)

    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print("===== BOAT6 データ診断 =====")
    print("対象ファイル:", len(files))
    print("レース記録数:", output["counts"]["total_race_records"])
    print("ユニークレース数:", totals["unique_races"])
    print("重複レース:", totals["duplicate_races"])
    print("6艇出走表あり:", totals["six_entry_races"])
    print("6号艇学習対象:", eligible_boat6)
    print("全艇学習対象:", eligible_all_six)
    print("6艇展示情報あり:", eligible_with_preview)
    print("ファイルエラー:", len(file_errors))
    print("出力:", OUTPUT)


if __name__ == "__main__":
    main()
