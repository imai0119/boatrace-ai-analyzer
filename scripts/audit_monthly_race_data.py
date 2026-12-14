#!/usr/bin/env python3
"""Read-only monthly audit for BoatRace daily JSON archives.

Source JSON files are never modified. Reports are written to audit-output/.
This is a diagnostic audit, not an automatic declaration that a race is official.
"""
from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data" / "races"
OUT_DIR = ROOT / "audit-output"
YEAR = 2026


def get_races(archive: Any) -> list[tuple[str, str, dict]]:
    if not isinstance(archive, dict):
        return []
    data = archive.get("data", archive)
    if not isinstance(data, dict):
        return []
    programs = data.get("programs", {})
    stadiums = programs.get("stadiums", {}) if isinstance(programs, dict) else {}
    found: list[tuple[str, str, dict]] = []
    if not isinstance(stadiums, dict):
        return found
    for stadium_key, stadium in stadiums.items():
        if not isinstance(stadium, dict):
            continue
        races = stadium.get("races", {})
        if isinstance(races, dict):
            for race_key, race in races.items():
                if isinstance(race, dict):
                    found.append((str(stadium_key), str(race_key), race))
    return found


def get_rows(result: Any) -> list[dict]:
    if not isinstance(result, dict):
        return []
    racers = result.get("racers", [])
    if isinstance(racers, dict):
        return [v for v in racers.values() if isinstance(v, dict)]
    if isinstance(racers, list):
        return [v for v in racers if isinstance(v, dict)]
    return []


def classify_place(row: dict | None) -> str:
    if row is None:
        return "boat_missing"
    if "place_number" not in row:
        return "key_missing"
    value = row.get("place_number")
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "nonnumeric_status"
    if isinstance(value, (int, float)):
        if float(value).is_integer() and 1 <= int(value) <= 6:
            return "numeric_1_to_6"
        return "numeric_out_of_range"
    value = str(value).strip()
    if not value:
        return "blank"
    if re.fullmatch(r"[1-6]", value):
        return "numeric_1_to_6"
    if re.fullmatch(r"-?\d+(?:\.\d+)?", value):
        return "numeric_out_of_range"
    return "nonnumeric_status"


def cancellation_evidence(race: dict) -> str:
    # Heuristic only: preserve the raw matching field for human review.
    terms = ("中止", "順延", "打ち切り", "cancel", "abandon", "postpon")
    hits = []
    for key, value in race.items():
        key_text, value_text = str(key).lower(), str(value).lower()
        if any(term in key_text or term in value_text for term in terms):
            hits.append(f"{key}={value}")
    return " | ".join(hits[:5])


def audit_file(path: Path) -> tuple[dict, list[dict]]:
    match = re.fullmatch(r"(\d{8})\.json", path.name)
    if not match:
        return {}, []
    day_text = match.group(1)
    try:
        date(int(day_text[:4]), int(day_text[4:6]), int(day_text[6:8]))
    except ValueError:
        return {"date": day_text, "file": path.name, "error": "invalid_date"}, []

    with path.open("r", encoding="utf-8") as f:
        archive = json.load(f)
    races = get_races(archive)
    saved_count = archive.get("race_count") if isinstance(archive, dict) else None
    summary = {
        "date": day_text,
        "file": path.name,
        "race_count_actual": len(races),
        "race_count_saved": saved_count,
        "race_count_mismatch": saved_count is not None and saved_count != len(races),
    }
    details: list[dict] = []
    for stadium, race_no, race in races:
        rows = get_rows(race.get("result", {}))
        entries = [str(row.get("entry_number", "")).strip() for row in rows]
        counts = Counter(entries)
        duplicate_boats = sorted(k for k, count in counts.items() if k and count > 1)
        by_boat: dict[str, dict] = {}
        for row in rows:
            boat = str(row.get("entry_number", "")).strip()
            if boat and boat not in by_boat:
                by_boat[boat] = row
        states = {str(n): classify_place(by_boat.get(str(n))) for n in range(1, 7)}
        populated_states = {"numeric_1_to_6", "numeric_out_of_range", "nonnumeric_status"}
        all_boats_present = all(str(n) in by_boat for n in range(1, 7))
        all_six_populated = all(states[str(n)] in populated_states for n in range(1, 7))
        all_six_numeric = all(states[str(n)] == "numeric_1_to_6" for n in range(1, 7))
        evidence = cancellation_evidence(race)
        if evidence:
            status = "cancellation_evidence_review"
        elif not rows:
            status = "no_result_rows"
        elif all_six_populated:
            status = "all_six_values_populated_review_statuses"
        else:
            status = "result_incomplete"
        item = {
            "date": day_text,
            "stadium": stadium,
            "race_no": race_no,
            "status": status,
            "cancellation_evidence": evidence,
            "all_boats_present": all_boats_present,
            "all_six_values_populated": all_six_populated,
            "all_six_numeric_1_to_6": all_six_numeric,
            "duplicate_boats": ",".join(duplicate_boats),
        }
        for n in range(1, 7):
            item[f"boat{n}_state"] = states[str(n)]
        details.append(item)

    summary.update({
        "races_with_rows": sum(d["status"] != "no_result_rows" for d in details),
        "races_all_six_populated": sum(d["all_six_values_populated"] for d in details),
        "races_all_six_numeric": sum(d["all_six_numeric_1_to_6"] for d in details),
        "races_with_cancellation_evidence": sum(bool(d["cancellation_evidence"]) for d in details),
        "races_incomplete": sum(d["status"] == "result_incomplete" for d in details),
        "races_with_duplicate_boats": sum(bool(d["duplicate_boats"]) for d in details),
    })
    for state in ("boat_missing", "key_missing", "null", "blank", "nonnumeric_status", "numeric_out_of_range", "numeric_1_to_6"):
        summary[f"boat6_{state}"] = sum(d["boat6_state"] == state for d in details)
    return summary, details


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fields = sorted({key for row in rows for key in row})
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    OUT_DIR.mkdir(exist_ok=True)
    summaries: list[dict] = []
    details: list[dict] = []
    errors: list[dict] = []
    for path in sorted(DATA_DIR.glob("*.json")):
        try:
            summary, race_rows = audit_file(path)
            if summary:
                summaries.append(summary)
                details.extend(race_rows)
        except Exception as exc:  # keep auditing other daily files
            errors.append({"file": path.name, "error": f"{type(exc).__name__}: {exc}"})

    months: dict[str, list[dict]] = defaultdict(list)
    for row in summaries:
        if row.get("date", "").startswith(str(YEAR)):
            months[row["date"][:6]].append(row)
    monthly: list[dict] = []
    for month, items in sorted(months.items()):
        latest_day = max(int(item["date"][6:8]) for item in items)
        expected = set(range(1, latest_day + 1))
        found = {int(item["date"][6:8]) for item in items}
        result = {
            "month": month,
            "files_found": len(items),
            "days_expected_through_latest_file": latest_day,
            "missing_days": ",".join(map(str, sorted(expected - found))),
            "file_coverage_complete_through_latest": expected == found,
            "races": sum(item.get("race_count_actual", 0) for item in items),
        }
        sum_fields = [
            "races_all_six_populated", "races_all_six_numeric", "races_incomplete",
            "races_with_cancellation_evidence", "races_with_duplicate_boats",
        ] + [f"boat6_{state}" for state in ("boat_missing", "key_missing", "null", "blank", "nonnumeric_status", "numeric_out_of_range", "numeric_1_to_6")]
        for field in sum_fields:
            result[field] = sum(item.get(field, 0) for item in items)
        monthly.append(result)

    write_csv(OUT_DIR / "daily_audit.csv", summaries)
    anomalies = [d for d in details if not d["all_six_values_populated"] or not d["all_six_numeric_1_to_6"] or d["duplicate_boats"] or d["cancellation_evidence"]]
    write_csv(OUT_DIR / "race_anomalies.csv", anomalies)
    write_csv(OUT_DIR / "monthly_summary.csv", monthly)
    write_csv(OUT_DIR / "file_errors.csv", errors)

    report = {
        "year": YEAR,
        "files_found": len(summaries),
        "file_errors": errors,
        "monthly_summary": monthly,
        "race_detail_count": len(details),
        "interpretation": (
            "This is a diagnostic report, not a final official completion verdict. "
            "A populated nonnumeric place value is separated from numeric placing and requires status-code review. "
            "Cancellation matches are heuristic flags for manual review."
        ),
    }
    (OUT_DIR / "audit_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md = [
        "# BoatRace monthly data audit", "", f"- Year: {YEAR}",
        f"- Daily JSON files audited: {len(summaries)}", f"- File read/parse errors: {len(errors)}", "",
        "This report distinguishes populated values from valid numeric placing. It does not automatically decide official race completion.", "",
        "| Month | Files | Days covered | Races | All six populated | All six numeric | Incomplete | Cancellation flags |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for m in monthly:
        md.append(f"| {m['month']} | {m['files_found']} | {m['days_expected_through_latest_file']} | {m['races']} | {m['races_all_six_populated']} | {m['races_all_six_numeric']} | {m['races_incomplete']} | {m['races_with_cancellation_evidence']} |")
    (OUT_DIR / "README.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(json.dumps({"files_audited": len(summaries), "race_rows": len(details), "file_errors": len(errors), "months": monthly}, ensure_ascii=False, indent=2))
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
