#!/usr/bin/env python3
"""Read-only monthly audit for BoatRace daily JSON archives.

Source JSON files are never modified. Reports are written to audit-output/.
"""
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

POPULATED = {"numeric_1_to_6", "numeric_out_of_range", "nonnumeric_status"}


def json_text(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return repr(value)


def get_races(archive: Any) -> list[tuple[str, str, dict]]:
    if not isinstance(archive, dict):
        raise TypeError(f"JSONルートがobjectではありません: {type(archive).__name__}")
    data = archive.get("data", archive)
    if not isinstance(data, dict):
        raise TypeError(f"dataがobjectではありません: {type(data).__name__}")
    programs = data.get("programs")
    if not isinstance(programs, dict):
        raise KeyError("data.programs が存在しない、またはobjectではありません")
    stadiums = programs.get("stadiums")
    if not isinstance(stadiums, dict):
        raise KeyError("data.programs.stadiums が存在しない、またはobjectではありません")

    found = []
    for stadium_key, stadium in stadiums.items():
        if not isinstance(stadium, dict):
            raise TypeError(f"stadium={stadium_key}: 競艇場データがobjectではありません")
        races = stadium.get("races")
        if not isinstance(races, dict):
            raise KeyError(f"stadium={stadium_key}: races が存在しない、またはobjectではありません")
        for race_key, race in races.items():
            if not isinstance(race, dict):
                raise TypeError(f"stadium={stadium_key}, race={race_key}: レースデータがobjectではありません")
            found.append((str(stadium_key), str(race_key), race))
    return found


def get_rows(result: Any, context: str) -> list[dict]:
    if not isinstance(result, dict):
        if result in (None, {}):
            return []
        raise TypeError(f"{context}: resultがobjectではありません ({type(result).__name__})")
    racers = result.get("racers", [])
    if isinstance(racers, dict):
        return [v for v in racers.values() if isinstance(v, dict)]
    if isinstance(racers, list):
        return [v for v in racers if isinstance(v, dict)]
    if racers in (None, ""):
        return []
    raise TypeError(f"{context}: result.racers がlist/dictではありません ({type(racers).__name__})")


def classify_place(row: dict | None) -> tuple[str, Any]:
    if row is None:
        return "boat_missing", None
    if "place_number" not in row:
        return "key_missing", None
    value = row.get("place_number")
    if value is None:
        return "null", None
    if isinstance(value, bool):
        return "nonnumeric_status", value
    if isinstance(value, (int, float)):
        if float(value).is_integer() and 1 <= int(value) <= 6:
            return "numeric_1_to_6", value
        return "numeric_out_of_range", value
    raw = str(value).strip()
    if not raw:
        return "blank", value
    if re.fullmatch(r"[1-6]", raw):
        return "numeric_1_to_6", value
    if re.fullmatch(r"-?\d+(?:\.\d+)?", raw):
        return "numeric_out_of_range", value
    return "nonnumeric_status", value


def cancellation_evidence(race: dict) -> str:
    terms = ("中止", "順延", "打ち切り", "cancel", "abandon", "postpon")
    hits = []
    for key, value in race.items():
        key_text, value_text = str(key).lower(), str(value).lower()
        if any(term in key_text or term in value_text for term in terms):
            hits.append(f"{key}={json_text(value)}")
    return " | ".join(hits[:10])


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        path.write_text("該当データなし\n", encoding="utf-8-sig")
        return
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def audit_file(path: Path) -> tuple[dict, list[dict], list[dict]]:
    match = re.fullmatch(r"(\d{8})\.json", path.name)
    if not match:
        return {}, [], []
    day_text = match.group(1)
    date(int(day_text[:4]), int(day_text[4:6]), int(day_text[6:8]))

    with path.open("r", encoding="utf-8") as f:
        archive = json.load(f)

    races = get_races(archive)
    saved_count = archive.get("race_count") if isinstance(archive, dict) else None
    summary = {
        "date": day_text, "file": path.name,
        "race_count_actual": len(races), "race_count_saved": saved_count,
        "race_count_mismatch": saved_count is not None and saved_count != len(races),
    }
    anomalies, error_details = [], []

    if summary["race_count_mismatch"]:
        error_details.append({
            "error_type": "race_count_mismatch", "severity": "warning",
            "file": path.name, "date": day_text, "stadium": "", "race_no": "",
            "boat_no": "", "field": "race_count",
            "raw_value": json_text(saved_count),
            "detail": f"保存値={saved_count} / 実データ={len(races)}",
            "recommended_check": "収集時のrace_countとstadiums内の実レース数を照合",
        })

    for stadium, race_no, race in races:
        context = f"{path.name} stadium={stadium} race={race_no}"
        try:
            rows = get_rows(race.get("result", {}), context)
        except Exception as exc:
            error_details.append({
                "error_type": "invalid_result_structure", "severity": "error",
                "file": path.name, "date": day_text, "stadium": stadium,
                "race_no": race_no, "boat_no": "", "field": "result.racers",
                "raw_value": json_text(race.get("result")),
                "detail": f"{type(exc).__name__}: {exc}",
                "recommended_check": "元JSONのresult.racers構造を確認",
            })
            rows = []

        entries = [str(row.get("entry_number", "")).strip() for row in rows]
        counts = Counter(entries)
        duplicates = sorted(k for k, count in counts.items() if k and count > 1)
        by_boat: dict[str, dict] = {}
        for row in rows:
            boat = str(row.get("entry_number", "")).strip()
            if boat and boat not in by_boat:
                by_boat[boat] = row

        states, raw_values = {}, {}
        for n in range(1, 7):
            state, value = classify_place(by_boat.get(str(n)))
            states[str(n)] = state
            raw_values[str(n)] = value

            if state != "numeric_1_to_6":
                descriptions = {
                    "boat_missing": "艇番データがありません",
                    "key_missing": "place_numberキーがありません",
                    "null": "place_numberがnullです",
                    "blank": "place_numberが空欄です",
                    "nonnumeric_status": "数値以外の着順・状態コードです。コードの意味確認が必要です",
                    "numeric_out_of_range": "着順が1〜6の範囲外です",
                }
                suggestions = {
                    "boat_missing": "該当艇の出走・結果レコードが存在するか確認",
                    "key_missing": "結果未取得か、元データの項目名変更かを確認",
                    "null": "結果未確定・欠損・中止等の公式状況を確認",
                    "blank": "空欄の理由と元データを確認",
                    "nonnumeric_status": "公式の失格・落水等の状態コード一覧と照合",
                    "numeric_out_of_range": "元データの値と着順仕様を照合。自動で補正しない",
                }
                error_details.append({
                    "error_type": state, "severity": "review",
                    "file": path.name, "date": day_text, "stadium": stadium,
                    "race_no": race_no, "boat_no": n, "field": "place_number",
                    "raw_value": json_text(value),
                    "detail": descriptions[state],
                    "recommended_check": suggestions[state],
                })

        evidence = cancellation_evidence(race)
        if evidence:
            error_details.append({
                "error_type": "cancellation_evidence", "severity": "review",
                "file": path.name, "date": day_text, "stadium": stadium,
                "race_no": race_no, "boat_no": "", "field": "race_fields",
                "raw_value": evidence,
                "detail": "中止・順延等を示す可能性のある項目を検出（自動確定ではありません）",
                "recommended_check": "公式開催情報と照合して中止・順延・打ち切りを判定",
            })
        if duplicates:
            error_details.append({
                "error_type": "duplicate_boat", "severity": "error",
                "file": path.name, "date": day_text, "stadium": stadium,
                "race_no": race_no, "boat_no": ",".join(duplicates),
                "field": "entry_number", "raw_value": json_text(entries),
                "detail": "艇番が重複しています",
                "recommended_check": "重複レコードの内容と元データを照合",
            })

        all_present = all(str(n) in by_boat for n in range(1, 7))
        all_populated = all(states[str(n)] in POPULATED for n in range(1, 7))
        all_numeric = all(states[str(n)] == "numeric_1_to_6" for n in range(1, 7))
        anomalies.append({
            "date": day_text, "file": path.name, "stadium": stadium,
            "race_no": race_no, "all_boats_present": all_present,
            "all_six_values_populated": all_populated,
            "all_six_numeric_1_to_6": all_numeric,
            "duplicate_boats": ",".join(duplicates),
            "cancellation_evidence": evidence,
            **{f"boat{n}_state": states[str(n)] for n in range(1, 7)},
            **{f"boat{n}_value": json_text(raw_values[str(n)]) for n in range(1, 7)},
        })

    summary.update({
        "races_with_rows": sum(1 for x in anomalies if any(x[f"boat{n}_state"] != "boat_missing" for n in range(1, 7))),
        "races_all_six_populated": sum(x["all_six_values_populated"] for x in anomalies),
        "races_all_six_numeric": sum(x["all_six_numeric_1_to_6"] for x in anomalies),
        "races_with_cancellation_evidence": sum(bool(x["cancellation_evidence"]) for x in anomalies),
        "races_with_duplicate_boats": sum(bool(x["duplicate_boats"]) for x in anomalies),
    })
    for state in ("boat_missing", "key_missing", "null", "blank", "nonnumeric_status", "numeric_out_of_range", "numeric_1_to_6"):
        summary[f"boat6_{state}"] = sum(x["boat6_state"] == state for x in anomalies)
    return summary, anomalies, error_details


def main() -> None:
    OUT_DIR.mkdir(exist_ok=True)
    summaries, races, error_details, file_errors = [], [], [], []

    for path in sorted(DATA_DIR.glob("*.json")):
        stage = "audit_file"
        try:
            summary, race_rows, details = audit_file(path)
            if summary:
                summaries.append(summary)
                races.extend(race_rows)
                error_details.extend(details)
        except Exception as exc:
            file_errors.append({
                "file": path.name,
                "stage": stage,
                "error_type": type(exc).__name__,
                "error_message": str(exc),
                "traceback": traceback.format_exc(),
            })
            error_details.append({
                "error_type": "file_processing_error", "severity": "error",
                "file": path.name, "date": path.stem, "stadium": "",
                "race_no": "", "boat_no": "", "field": stage,
                "raw_value": "",
                "detail": f"{type(exc).__name__}: {exc}",
                "recommended_check": "traceback列と元JSONの構造・文字コード・JSON形式を確認",
            })

    months = defaultdict(list)
    for row in summaries:
        if row.get("date", "").startswith(str(YEAR)):
            months[row["date"][:6]].append(row)

    monthly = []
    for month, items in sorted(months.items()):
        latest = max(int(x["date"][6:8]) for x in items)
        expected = set(range(1, latest + 1))
        found = {int(x["date"][6:8]) for x in items}
        result = {
            "month": month, "files_found": len(items),
            "days_expected_through_latest_file": latest,
            "missing_days": ",".join(map(str, sorted(expected - found))),
            "file_coverage_complete_through_latest": expected == found,
            "races": sum(x.get("race_count_actual", 0) for x in items),
        }
        fields = ["races_all_six_populated", "races_all_six_numeric",
                  "races_with_cancellation_evidence", "races_with_duplicate_boats"]
        fields += [f"boat6_{s}" for s in ("boat_missing", "key_missing", "null", "blank",
                                           "nonnumeric_status", "numeric_out_of_range", "numeric_1_to_6")]
        for field in fields:
            result[field] = sum(x.get(field, 0) for x in items)
        monthly.append(result)

    write_csv(OUT_DIR / "daily_audit.csv", summaries)
    write_csv(OUT_DIR / "race_anomalies.csv", [
        x for x in races if not x["all_six_numeric_1_to_6"]
        or x["duplicate_boats"] or x["cancellation_evidence"]
    ])
    write_csv(OUT_DIR / "monthly_summary.csv", monthly)
    write_csv(OUT_DIR / "file_errors.csv", file_errors)
    write_csv(OUT_DIR / "error_details.csv", error_details)

    report = {
        "year": YEAR,
        "files_found": len(summaries),
        "file_error_count": len(file_errors),
        "file_errors": file_errors,
        "detail_issue_count": len(error_details),
        "error_details_file": "error_details.csv",
        "monthly_summary": monthly,
        "race_detail_count": len(races),
        "note": "file_errorsはファイル単位の処理失敗。error_detailsはレース・艇単位の異常と確認事項。異常値を自動修正しません。",
    }
    (OUT_DIR / "audit_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    md = [
        "# BoatRace monthly data audit", "",
        f"- Year: {YEAR}", f"- Daily JSON files audited: {len(summaries)}",
        f"- File processing errors: {len(file_errors)}",
        f"- Detailed data issues: {len(error_details)}", "",
        "See `file_errors.csv` for file-level failures and `error_details.csv` for race/boat-level details.", "",
        "| Month | Files | Days covered | Races | All six populated | All six numeric | Cancellation flags |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for m in monthly:
        md.append(
            f"| {m['month']} | {m['files_found']} | {m['days_expected_through_latest_file']} "
            f"| {m['races']} | {m['races_all_six_populated']} | {m['races_all_six_numeric']} "
            f"| {m['races_with_cancellation_evidence']} |"
        )
    (OUT_DIR / "README.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    print(json.dumps({
        "files_audited": len(summaries),
        "file_processing_errors": len(file_errors),
        "detailed_data_issues": len(error_details),
        "race_rows": len(races),
        "reports": ["audit_report.json", "error_details.csv", "file_errors.csv",
                    "race_anomalies.csv", "monthly_summary.csv", "daily_audit.csv"],
    }, ensure_ascii=False, indent=2))

    if file_errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
