
import json
import math
import os
import sys

V1_PATH = "data/boat6_all_venues_report_fast_v1.json"
V2_PATH = "data/boat6_all_venues_report_fast_v2.json"
OUTPUT_PATH = "data/boat6_fast_v1_v2_comparison.json"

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
                "v1": a,
                "v2": b,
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
                "v1": a,
                "v2": b,
                "reason": "numeric_mismatch",
            })
        return diffs

    if type(a) is not type(b):
        diffs.append({
            "path": path,
            "v1_type": type(a).__name__,
            "v2_type": type(b).__name__,
            "reason": "type_mismatch",
        })
        return diffs

    if isinstance(a, dict):
        keys_a = set(a.keys())
        keys_b = set(b.keys())

        for key in sorted(keys_a - keys_b):
            diffs.append({
                "path": f"{path}.{key}",
                "reason": "missing_in_v2",
            })
            if len(diffs) >= MAX_DIFFS:
                return diffs

        for key in sorted(keys_b - keys_a):
            diffs.append({
                "path": f"{path}.{key}",
                "reason": "extra_in_v2",
            })
            if len(diffs) >= MAX_DIFFS:
                return diffs

        for key in sorted(keys_a & keys_b):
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
                "v1_length": len(a),
                "v2_length": len(b),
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
            "v1": a,
            "v2": b,
            "reason": "value_mismatch",
        })

    return diffs


def main():
    for path in (V1_PATH, V2_PATH):
        if not os.path.exists(path):
            raise SystemExit(f"レポートがありません: {path}")

    v1 = load_json(V1_PATH)
    v2 = load_json(V2_PATH)

    diffs = compare_values(v1, v2)

    v1_races = v1.get("dataset", {}).get("eligible_races")
    v2_races = v2.get("dataset", {}).get("eligible_races")

    v1_folds = len(v1.get("monthly_results", []))
    v2_folds = len(v2.get("monthly_results", []))

    summary = {
        "comparison": "boat6_fast_v1_vs_fast_v2",
        "generated_at": v2.get("generated_at"),
        "v1_eligible_races": v1_races,
        "v2_eligible_races": v2_races,
        "v1_folds": v1_folds,
        "v2_folds": v2_folds,
        "ignored_fields": ["generated_at"],
        "numeric_absolute_tolerance": TOLERANCE,
        "difference_count": len(diffs),
        "difference_limit": MAX_DIFFS,
        "identical": len(diffs) == 0,
        "differences": diffs,
    }

    os.makedirs("data", exist_ok=True)

    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print("===== fast v1 / fast v2 比較 =====")
    print("v1対象レース:", v1_races)
    print("v2対象レース:", v2_races)
    print("v1フォールド:", v1_folds)
    print("v2フォールド:", v2_folds)
    print("差異件数:", len(diffs))

    if diffs:
        print("判定: DIFFERENT")
        print("最初の差異:")
        for item in diffs[:30]:
            print(json.dumps(item, ensure_ascii=False))
        raise SystemExit(1)

    print("判定: IDENTICAL")
    print("生成:", OUTPUT_PATH)


if __name__ == "__main__":
    main()
