

#!/usr/bin/env python3
"""Read-only monthly audit for BoatRace daily JSON archives."""
from __future__ import annotations

import csv
import json
import re
import traceback
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data" / "races"
OUT_DIR = ROOT / "audit-output"
YEAR = 2026

# Boatrace Open API place_number codes
STATUS_CODES = {
    7: "妨害失格",
    8: "エンスト失格",
    9: "転覆失格",
    10: "落水失格",
    11: "沈没失格",
    12: "不完走失格",
    13: "失格",
    14: "フライング欠場",
    15: "出遅れ欠場",
    16: "欠場",
    99: "その他",
}


def json_text(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return repr(value)


def load_archive(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def get_races(archive: Any) -> list[tuple[str, str, dict]]:
    if not isinstance(archive, dict):
        raise TypeError(
            f"JSONルートがobjectではありません: {type(archive).__name__}"
        )

    data = archive.get("data", archive)
    if not isinstance(data, dict):
        raise TypeError(f"dataがobjectではありません: {type(data).__name__}")

    programs = data.get("programs")
    if not isinstance(programs, dict):
        raise KeyError("data.programs が存在しない、またはobjectではありません")

    stadiums = programs.get("stadiums")
    if not isinstance(stadiums, dict):
        raise KeyError(
            "data.programs.stadiums が存在しない、またはobjectではありません"
        )

    found = []
    for stadium_key, stadium in stadiums.items():
        if not isinstance(stadium, dict):
            raise TypeError(f"stadium={stadium_key}: 競艇場データがobjectではありません")

        races = stadium.get("races")
        if not isinstance(races, dict):
            raise KeyError(f"stadium={stadium_key}: races がありません")

        for race_key, race in races.items():
            if not isinstance(race, dict):
                raise TypeError(
                    f"stadium={stadium_key}, race={race_key}: "
                    "レースデータがobjectではありません"
                )
            found.append((str(stadium_key), str(race_key), race))

    return found


def get_rows(result: Any, context: str) -> list[tuple[str, dict]]:
    """Return (boat number, racer row), retaining dict keys as fallback."""
    if not isinstance(result, dict):
        if result is None or result == {}:
            return []
        raise TypeError(
            f"{context}: resultがobjectではありません "
            f"({type(result).__name__})"
        )

    racers = result.get("racers", [])
    pairs = []

    if isinstance(racers, dict):
        for key, value in racers.items():
            if not isinstance(value, dict):
                raise TypeError(
                    f"{context}: racers[{key}] がobjectではありません"
                )
            boat = str(value.get("entry_number", key)).strip()
            pairs.append((boat, value))
        return pairs

    if isinstance(racers, list):
        for index, value in enumerate(racers):
            if not isinstance(value, dict):
                raise TypeError(
                    f"{context}: racers[{index}] がobjectではありません"
                )
            boat = str(value.get("entry_number", "")).strip()
            pairs.append((boat, value))
        return pairs

    if racers is None or racers == "":
        return []

    raise TypeError(
        f"{context}: result.racers がlist/dictではありません"
    )


def normalize_code(value: Any) -> int | None:
    """Accept integer-like values, but reject bool and decimal text."""
    if isinstance(value, bool) or value is None:
        return None

    if isinstance(value, int):
        return value

    if isinstance(value, float):
        return int(value) if value.is_integer() else None

    raw = str(value).strip()
    if re.fullmatch(r"-?\d+", raw):
        return int(raw)

    return None


def classify_place(row: dict | None) -> tuple[str, Any, str]:
    if row is None:
        return "boat_missing", None, "艇番の結果レコードがありません"

    if "place_number" not in row:
        return "key_missing", None, "place_numberキーがありません"

    value = row.get("place_number")

    if value is None:
        return "null", None, "place_numberがnullです"

    if isinstance(value, str) and not value.strip():
        return "blank", value, "place_numberが空欄です"

    code = normalize_code(value)

    if code is None:
        return (
            "nonnumeric_value",
            value,
            "place_numberが整数コードとして解釈できません",
        )

    if 1 <= code <= 6:
        return "numeric_finish", value, f"{code}着"

    if code in STATUS_CODES:
        return "official_status_code", value, STATUS_CODES[code]

    return (
        "unknown_numeric_code",
        value,
        f"未定義の数値コードです: {code}",
    )


def find_cancellation_evidence(value: Any, path: str = "race") -> list[str]:
    """Heuristic flag only; never declares a race officially cancelled."""
    terms = ("中止", "順延", "打ち切り", "cancel", "abandon", "postpon")
    found = []

    def walk(obj: Any, current: str) -> None:
        if isinstance(obj, dict):
            for key, child in obj.items():
                key_text = str(key)
                child_path = f"{current}.{key_text}"

                if any(term in key_text.lower() for term in terms):
                    found.append(f"{child_path}={json_text(child)}")

                walk(child, child_path)

        elif isinstance(obj, list):
            for index, child in enumerate(obj):
                walk(child, f"{current}[{index}]")

        elif isinstance(obj, (str, int, float)):
            text = str(obj).lower()
            if any(term in text for term in terms):
                found.append(f"{current}={json_text(obj)}")

    walk(value, path)
    return list(dict.fromkeys(found))[:20]


def add_issue(
    issues: list[dict],
    *,
    error_type: str,
    severity: str,
    file_name: str,
    day_text: str,
    stadium: str = "",
    race_no: str = "",
    boat_no: str = "",
    field: str = "",
    raw_value: Any = "",
    detail: str = "",
    recommended_check: str = "",
) -> None:
    issues.append({
        "error_type": error_type,
        "severity": severity,
        "file": file_name,
        "date": day_text,
        "stadium": stadium,
        "race_no": race_no,
        "boat_no": boat_no,
        "field": field,
        "raw_value": json_text(raw_value) if raw_value != "" else "",
        "detail": detail,
        "recommended_check": recommended_check,
    })


def audit_file(path: Path) -> tuple[dict, list[dict], list[dict]]:
    match = re.fullmatch(r"(\d{8})\.json", path.name)
    if not match:
        return {}, [], []

    day_text = match.group(1)
    date(int(day_text[:4]), int(day_text[4:6]), int(day_text[6:8]))

    archive = load_archive(path)
    races = get_races(archive)

    saved_count = archive.get("race_count") if isinstance(archive, dict) else None

    summary = {
        "date": day_text,
        "file": path.name,
        "race_count_actual": len(races),
        "race_count_saved": saved_count,
        "race_count_mismatch": (
            saved_count is not None and saved_count != len(races)
        ),
    }

    race_details = []
    issues = []

    if summary["race_count_mismatch"]:
        add_issue(
            issues,
            error_type="race_count_mismatch",
            severity="warning",
            file_name=path.name,
            day_text=day_text,
            field="race_count",
            raw_value=saved_count,
            detail=f"保存値={saved_count} / 実データ={len(races)}",
            recommended_check="保存されたrace_countと実際のレース数を照合",
        )

    for stadium, race_no, race in races:
        context = f"{path.name} stadium={stadium} race={race_no}"

        try:
            pairs = get_rows(race.get("result", {}), context)
        except Exception as exc:
            add_issue(
                issues,
                error_type="invalid_result_structure",
                severity="error",
                file_name=path.name,
                day_text=day_text,
                stadium=stadium,
                race_no=race_no,
                field="result.racers",
                raw_value=race.get("result"),
                detail=f"{type(exc).__name__}: {exc}",
                recommended_check="元JSONのresult.racers構造を確認",
            )
            pairs = []

        entries = [boat for boat, _ in pairs]
        counts = Counter(boat for boat in entries if boat)
        duplicates = sorted(
            boat for boat, count in counts.items() if count > 1
        )

        by_boat = {}
        for boat, row in pairs:
            if boat and boat not in by_boat:
                by_boat[boat] = row

        states = {}
        values = {}
        descriptions = {}

        for n in range(1, 7):
            state, value, description = classify_place(
                by_boat.get(str(n))
            )

            key = str(n)
            states[key] = state
            values[key] = value
            descriptions[key] = description

            if state in {
                "boat_missing",
                "key_missing",
                "null",
                "blank",
                "nonnumeric_value",
                "unknown_numeric_code",
            }:
                advice = {
                    "boat_missing": "該当艇の結果レコードが存在するか確認",
                    "key_missing": "結果未取得か、項目名変更かを確認",
                    "null": "公式結果・中止・順延・結果未確定を照合",
                    "blank": "空欄の理由と元データを確認",
                    "nonnumeric_value": "元データとplace_numberの仕様を確認",
                    "unknown_numeric_code": "APIコード表と元データを照合",
                }[state]

                add_issue(
                    issues,
                    error_type=state,
                    severity="review",
                    file_name=path.name,
                    day_text=day_text,
                    stadium=stadium,
                    race_no=race_no,
                    boat_no=n,
                    field="place_number",
                    raw_value=value,
                    detail=description,
                    recommended_check=advice,
                )

        cancellation_flags = find_cancellation_evidence(race)

        if cancellation_flags:
            add_issue(
                issues,
                error_type="cancellation_evidence",
                severity="review",
                file_name=path.name,
                day_text=day_text,
                stadium=stadium,
                race_no=race_no,
                field="race_fields",
                raw_value=" | ".join(cancellation_flags),
                detail="中止・順延等の可能性を示す文字列を検出",
                recommended_check="公式開催情報と照合",
            )

        if duplicates:
            add_issue(
                issues,
                error_type="duplicate_boat",
                severity="error",
                file_name=path.name,
                day_text=day_text,
                stadium=stadium,
                race_no=race_no,
                boat_no=",".join(duplicates),
                field="entry_number",
                raw_value=entries,
                detail="艇番が重複しています",
                recommended_check="重複レコードと元データを照合",
            )

        all_boats_present = all(
            str(n) in by_boat for n in range(1, 7)
        )

        resolved_states = {
            "numeric_finish",
            "official_status_code",
        }

        all_six_resolved = all(
            states[str(n)] in resolved_states for n in range(1, 7)
        )

        all_six_numeric = all(
            states[str(n)] == "numeric_finish" for n in range(1, 7)
        )

        status_boats = [
            n for n in range(1, 7)
            if states[str(n)] == "official_status_code"
        ]

        null_boats = [
            n for n in range(1, 7)
            if states[str(n)] == "null"
        ]

        all_six_null = len(null_boats) == 6

        race_details.append({
            "date": day_text,
            "file": path.name,
            "stadium": stadium,
            "race_no": race_no,
            "all_boats_present": all_boats_present,
            "all_six_resolved": all_six_resolved,
            "all_six_numeric_finish": all_six_numeric,
            "all_six_null": all_six_null,
            "null_boats": ",".join(map(str, null_boats)),
            "official_status_boats": ",".join(map(str, status_boats)),
            "official_status_codes": ",".join(
                f"{n}:{values[str(n)]}({descriptions[str(n)]})"
                for n in status_boats
            ),
            "duplicate_boats": ",".join(duplicates),
            "cancellation_evidence": " | ".join(cancellation_flags),
            **{
                f"boat{n}_state": states[str(n)]
                for n in range(1, 7)
            },
            **{
                f"boat{n}_value": json_text(values[str(n)])
                for n in range(1, 7)
            },
        })

    summary.update({
        "races_with_result_rows": sum(
            1 for item in race_details
            if any(
                item[f"boat{n}_state"] != "boat_missing"
                for n in range(1, 7)
            )
        ),
        "races_all_six_resolved": sum(
            item["all_six_resolved"] for item in race_details
        ),
        "races_all_six_numeric_finish": sum(
            item["all_six_numeric_finish"] for item in race_details
        ),
        "races_all_six_null": sum(
            item["all_six_null"] for item in race_details
        ),
        "races_with_any_null": sum(
            bool(item["null_boats"]) for item in race_details
        ),
        "races_with_official_status_codes": sum(
            bool(item["official_status_boats"]) for item in race_details
        ),
        "races_with_cancellation_evidence": sum(
            bool(item["cancellation_evidence"]) for item in race_details
        ),
        "races_with_duplicate_boats": sum(
            bool(item["duplicate_boats"]) for item in race_details
        ),
    })

    for state in (
        "boat_missing",
        "key_missing",
        "null",
        "blank",
        "nonnumeric_value",
        "unknown_numeric_code",
        "numeric_finish",
        "official_status_code",
    ):
        summary[f"boat6_{state}"] = sum(
            item["boat6_state"] == state
            for item in race_details
        )

    return summary, race_details, issues


def write_csv(
    path: Path,
    rows: list[dict],
    fieldnames: list[str],
) -> None:
    """Always write a header, including when there are zero errors."""
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=fieldnames,
            extrasaction="ignore",
        )
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    if not DATA_DIR.is_dir():
        raise SystemExit(f"データフォルダがありません: {DATA_DIR}")

    OUT_DIR.mkdir(exist_ok=True)

    daily = []
    races_all = []
    issues = []
    file_errors = []

    for path in sorted(DATA_DIR.glob("*.json")):
        try:
            summary, race_rows, issue_rows = audit_file(path)

            if summary:
                daily.append(summary)
                races_all.extend(race_rows)
                issues.extend(issue_rows)

        except Exception as exc:
            file_errors.append({
                "file": path.name,
                "stage": "audit_file",
                "error_type": type(exc).__name__,
                "error_message": str(exc),
                "traceback": traceback.format_exc(),
            })

            add_issue(
                issues,
                error_type="file_processing_error",
                severity="error",
                file_name=path.name,
                day_text=path.stem,
                field="audit_file",
                detail=f"{type(exc).__name__}: {exc}",
                recommended_check="file_errors.csvのtracebackと元JSONを確認",
            )

    by_month = defaultdict(list)

    for item in daily:
        if item.get("date", "").startswith(str(YEAR)):
            by_month[item["date"][:6]].append(item)

    monthly = []

    monthly_fields = [
        "races_all_six_resolved",
        "races_all_six_numeric_finish",
        "races_all_six_null",
        "races_with_any_null",
        "races_with_official_status_codes",
        "races_with_cancellation_evidence",
        "races_with_duplicate_boats",
    ]

    monthly_fields += [
        f"boat6_{state}"
        for state in (
            "boat_missing",
            "key_missing",
            "null",
            "blank",
            "nonnumeric_value",
            "unknown_numeric_code",
            "numeric_finish",
            "official_status_code",
        )
    ]

    for month, items in sorted(by_month.items()):
        latest_day = max(
            int(item["date"][6:8]) for item in items
        )

        expected_days = set(range(1, latest_day + 1))
        found_days = {
            int(item["date"][6:8]) for item in items
        }

        row = {
            "month": month,
            "files_found": len(items),
            "days_expected_through_latest_file": latest_day,
            "missing_days": ",".join(
                map(str, sorted(expected_days - found_days))
            ),
            "file_coverage_complete_through_latest": (
                expected_days == found_days
            ),
            "races": sum(
                item["race_count_actual"] for item in items
            ),
        }

        for field in monthly_fields:
            row[field] = sum(
                item.get(field, 0) for item in items
            )

        monthly.append(row)

    daily_fields = sorted({
        key for row in daily for key in row
    })

    race_fields = sorted({
        key for row in races_all for key in row
    })

    issue_fields = [
        "error_type",
        "severity",
        "file",
        "date",
        "stadium",
        "race_no",
        "boat_no",
        "field",
        "raw_value",
        "detail",
        "recommended_check",
    ]

    file_error_fields = [
        "file",
        "stage",
        "error_type",
        "error_message",
        "traceback",
    ]

    monthly_csv_fields = sorted({
        key for row in monthly for key in row
    })

    write_csv(
        OUT_DIR / "daily_audit.csv",
        daily,
        daily_fields or ["date", "file"],
    )

    write_csv(
        OUT_DIR / "monthly_summary.csv",
        monthly,
        monthly_csv_fields or ["month"],
    )

    write_csv(
        OUT_DIR / "error_details.csv",
        issues,
        issue_fields,
    )

    write_csv(
        OUT_DIR / "file_errors.csv",
        file_errors,
        file_error_fields,
    )

    review_rows = [
        item for item in races_all
        if (
            not item["all_six_resolved"]
            or item["official_status_boats"]
            or item["cancellation_evidence"]
            or item["duplicate_boats"]
        )
    ]

    write_csv(
        OUT_DIR / "race_anomalies.csv",
        review_rows,
        race_fields or ["date", "stadium", "race_no"],
    )

    report = {
        "year": YEAR,
        "files_found": len(daily),
        "file_error_count": len(file_errors),
        "file_errors": file_errors,
        "detail_issue_count": len(issues),
        "race_detail_count": len(races_all),
        "status_code_definition": STATUS_CODES,
        "monthly_summary": monthly,
        "interpretation": (
            "place_number 1-6 is a numeric finishing place. "
            "Codes 7-16 and 99 are recognized result/status codes, "
            "not out-of-range errors. Null/missing/unknown values "
            "remain unresolved. Cancellation text is only a review "
            "flag, not an official cancellation verdict. "
            "Source JSON is never modified."
        ),
        "error_details_file": "error_details.csv",
    }

    (OUT_DIR / "audit_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    readme = [
        "# BoatRace monthly data audit",
        "",
        f"- Year: {YEAR}",
        f"- Daily JSON files audited: {len(daily)}",
        f"- File processing errors: {len(file_errors)}",
        f"- Detailed review items: {len(issues)}",
        f"- Race records: {len(races_all)}",
        "",
        "## Classification",
        "- numeric_finish: place_number 1-6",
        "- official_status_code: place_number 7-16 or 99",
        "- null / key_missing / blank: unresolved",
        "- unknown_numeric_code: not listed in API code table",
        "- cancellation text: review flag only",
        "",
        "See error_details.csv for boat-level details.",
        "See file_errors.csv for file-processing failures.",
        "",
        "| Month | Files | Days | Races | All six resolved | "
        "All six numeric | All six null | Status-code races |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]

    for item in monthly:
        readme.append(
            f"| {item['month']} | {item['files_found']} | "
            f"{item['days_expected_through_latest_file']} | "
            f"{item['races']} | "
            f"{item['races_all_six_resolved']} | "
            f"{item['races_all_six_numeric_finish']} | "
            f"{item['races_all_six_null']} | "
            f"{item['races_with_official_status_codes']} |"
        )

    (OUT_DIR / "README.md").write_text(
        "\n".join(readme) + "\n",
        encoding="utf-8",
    )

    print(json.dumps({
        "files_audited": len(daily),
        "file_processing_errors": len(file_errors),
        "race_records": len(races_all),
        "detailed_review_items": len(issues),
        "all_six_null_races": sum(
            item["races_all_six_null"] for item in daily
        ),
        "status_code_races": sum(
            item["races_with_official_status_codes"]
            for item in daily
        ),
        "reports": [
            "audit_report.json",
            "daily_audit.csv",
            "monthly_summary.csv",
            "race_anomalies.csv",
            "error_details.csv",
            "file_errors.csv",
            "README.md",
        ],
    }, ensure_ascii=False, indent=2))

    if file_errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
