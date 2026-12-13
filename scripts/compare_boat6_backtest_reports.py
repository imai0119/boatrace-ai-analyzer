
import json
import math
import os
import sys

BASELINE = "data/boat6_all_venues_report_baseline.json"
FAST = "data/boat6_all_venues_report_fast.json"
OUTPUT = "data/boat6_backtest_comparison.json"

TOLERANCE = 1e-9
MAX_DIFFS = 500


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def compare_values(a, b, path="$", diffs=None):
    if diffs is None:
        diffs = []

    if len(diffs) >= MAX_DIFFS:
        return diffs

    if isinstance(a, bool) or isinstance(b, bool):
        if type(a) is not type(b) or a != b:
            diffs.append({
                "path": path,
                "baseline": a,
                "fast": b,
                "reason": "boolean_or_type_mismatch",
            })
        return diffs

    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if not math.isclose(
            float(a),
            float(b),
            rel_tol=0.0,
            abs_tol=TOLERANCE,
        ):
            diffs.append({
                "path": path,
                "baseline": a,
                "fast": b,
                "reason": "numeric_mismatch",
            })
        return diffs

    if type(a) is not type(b):
        diffs.append({
            "path": path,
            "baseline_type": type(a).__name__,
            "fast_type": type(b).__name__,
            "reason": "type_mismatch",
        })
        return diffs

    if isinstance(a, dict):
        keys_a = set(a.keys())
        keys_b = set(b.keys())

        for key in sorted(keys_a - keys_b):
            diffs.append({
                "path": f"{path}.{key}",
                "reason": "missing_in_fast",
            })
            if len(diffs) >= MAX_DIFFS:
                return diffs

        for key in sorted(keys_b - keys_a):
            diffs.append({
                "path": f"{path}.{key}",
                "reason": "extra_in_fast",
            })
            if len(diffs) >= MAX_DIFFS:
                return diffs

        for key in sorted(keys_a & keys_b):
            # 実行ごとに変わる生成日時だけ除外
            if path == "$" and key == "generated_at":
                continue

            compare_values(
                a[key],
                b[key],
                f"{path}.{key}",
                diffs,
            )
            if len(diffs) >= MAX_DIFFS:
                return diffs

        return diffs

    if isinstance(a, list):
        if len(a) != len(b):
            diffs.append({
                "path": path,
                "baseline_length": len(a),
                "fast_length": len(b),
                "reason": "list_length_mismatch",
            })

        for index, (left, right) in enumerate(zip(a, b)):
            compare_values(
                left,
                right,
                f"{path}[{index}]",
                diffs,
            )
            if len(diffs) >= MAX_DIFFS:
                return diffs

        return diffs

    if a != b:
        diffs.append({
            "path": path,
            "baseline": a,
            "fast": b,
            "reason": "value_mismatch",
        })

    return diffs


def main():
    if not os.path.exists(BASELINE):
        raise SystemExit(f"従来版レポートがありません: {BASELINE}")

    if not os.path.exists(FAST):
        raise SystemExit(f"高速版レポートがありません: {FAST}")

    baseline = load_json(BASELINE)
    fast = load_json(FAST)

    diffs = compare_values(baseline, fast)

    baseline_races = baseline.get("dataset", {}).get(
        "eligible_races"
    )
    fast_races = fast.get("dataset", {}).get(
        "eligible_races"
    )

    baseline_folds = len(baseline.get("monthly_results", []))
    fast_folds = len(fast.get("monthly_results", []))

    summary = {
        "comparison": "boat6_all_venues_baseline_vs_fast",
        "generated_at": fast.get("generated_at"),
        "baseline_eligible_races": baseline_races,
        "fast_eligible_races": fast_races,
        "baseline_folds": baseline_folds,
        "fast_folds": fast_folds,
        "ignored_fields": ["generated_at"],
        "numeric_absolute_tolerance": TOLERANCE,
        "difference_count_capped": len(diffs),
        "difference_limit": MAX_DIFFS,
        "identical": len(diffs) == 0,
        "differences": diffs,
    }

    os.makedirs("data", exist_ok=True)

    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print("===== 従来版・高速版 比較結果 =====")
    print("従来版対象レース:", baseline_races)
    print("高速版対象レース:", fast_races)
    print("従来版フォールド:", baseline_folds)
    print("高速版フォールド:", fast_folds)
    print("差異件数:", len(diffs))

    if diffs:
        print("判定: DIFFERENT")
        for item in diffs[:30]:
            print(json.dumps(item, ensure_ascii=False))
        raise SystemExit(1)

    print("判定: IDENTICAL")
    print("生成:", OUTPUT)


if __name__ == "__main__":
    main()
