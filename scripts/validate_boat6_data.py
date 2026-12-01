
import json
import glob
import os
from collections import Counter


def racer_rows(result):
    if not isinstance(result, dict):
        return []

    racers = result.get("racers", [])

    if isinstance(racers, dict):
        return [r for r in racers.values() if isinstance(r, dict)]

    if isinstance(racers, list):
        return [r for r in racers if isinstance(r, dict)]

    return []


def numeric_place(value):
    try:
        place = int(value)
        return place if 1 <= place <= 6 else None
    except (TypeError, ValueError):
        return None


def validate_file(path):
    errors = []
    warnings = []

    with open(path, "r", encoding="utf-8") as f:
        archive = json.load(f)

    data = archive.get("data", archive)
    programs = data.get("programs", {})
    stadiums = programs.get("stadiums", {})

    if not isinstance(stadiums, dict):
        return [f"{path}: stadiumsがありません"], []

    races = []
    for stadium_key, stadium in stadiums.items():
        if not isinstance(stadium, dict):
            continue

        stadium_races = stadium.get("races", {})
        if not isinstance(stadium_races, dict):
            continue

        for race_key, race in stadium_races.items():
            races.append((stadium_key, race_key, race))

    actual_count = len(races)
    saved_count = archive.get("race_count")

    if saved_count is not None and saved_count != actual_count:
        errors.append(
            f"レース件数不一致: 保存値={saved_count}, 実数={actual_count}"
        )

    complete = 0
    boat6_numeric = 0
    missing_boat6 = 0
    nonnumeric_boat6 = 0
    incomplete_boats = 0
    duplicate_boats = 0

    for stadium_key, race_key, race in races:
        result = race.get("result", {}) if isinstance(race, dict) else {}
        rows = racer_rows(result)

        entries = [
            str(r.get("entry_number", "")).strip()
            for r in rows
        ]

        counts = Counter(entries)
        if any(count > 1 for count in counts.values()):
            duplicate_boats += 1

        if not all(str(n) in entries for n in range(1, 7)):
            incomplete_boats += 1

        by_boat = {
            str(r.get("entry_number", "")).strip(): r
            for r in rows
        }

        all_places = [
            by_boat.get(str(n), {}).get("place_number")
            for n in range(1, 7)
        ]

        if (
            all(str(n) in by_boat for n in range(1, 7))
            and all(v is not None and str(v).strip() != "" for v in all_places)
        ):
            complete += 1

        boat6 = by_boat.get("6")
        if boat6 is None:
            missing_boat6 += 1
            continue

        value = boat6.get("place_number")

        if value is None or str(value).strip() == "":
            missing_boat6 += 1
        elif numeric_place(value) is not None:
            boat6_numeric += 1
        else:
            nonnumeric_boat6 += 1

    if archive.get("races_with_results") is not None:
        if archive["races_with_results"] != complete:
            warnings.append(
                "races_with_resultsの集計値が実データと不一致"
            )

    if archive.get("races_with_boat6_numeric_place") is not None:
        if archive["races_with_boat6_numeric_place"] != boat6_numeric:
            warnings.append(
                "6号艇の数値着順カウンターが実データと不一致"
            )

    if duplicate_boats:
        errors.append(f"艇番重複のあるレース: {duplicate_boats}")

    print(f"\n--- {os.path.basename(path)} ---")
    print("レース総数:", actual_count)
    print("全艇着順あり:", complete)
    print("6号艇の数値着順あり:", boat6_numeric)
    print("6号艇の着順未入力:", missing_boat6)
    print("6号艇の数値以外の着順:", nonnumeric_boat6)
    print("艇データ不足:", incomplete_boats)
    print("艇番重複:", duplicate_boats)

    for item in errors:
        print("ERROR:", item)

    for item in warnings:
        print("WARNING:", item)

    return errors, warnings


def main():
    files = sorted(glob.glob("data/races/*.json"))

    if not files:
        raise SystemExit("検証対象のデータがありません")

    total_errors = 0
    total_warnings = 0

    for path in files:
        errors, warnings = validate_file(path)
        total_errors += len(errors)
        total_warnings += len(warnings)

    print("\n===== 検証結果 =====")
    print("対象ファイル:", len(files))
    print("エラー:", total_errors)
    print("警告:", total_warnings)

    if total_errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
