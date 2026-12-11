
import os
import json
import glob
import math
import itertools
from datetime import datetime, timezone, timedelta

import numpy as np
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline
from sklearn.linear_model import LogisticRegression

RAW_DIR = "data/races"
OUTPUT = "data/boat6_trifecta_backtest.json"
JST = timezone(timedelta(hours=9))

BOATS = ["1", "2", "3", "4", "5", "6"]
ENTRY_FIELDS = [
    "national_top_3_percent",
    "local_top_3_percent",
    "motor_top_3_percent",
    "boat_top_3_percent",
    "average_start_timing",
]
PREVIEW_FIELDS = [
    "course_number",
    "start_timing",
    "exhibition_time",
]
WEATHER_FIELDS = [
    "wind_speed",
    "wind_direction_number",
    "wave_height",
    "weather_number",
    "air_temperature",
    "water_temperature",
]

# 6号艇の固定着順ごとの候補抽出率
SCENARIOS = {
    1: 0.05,
    2: 0.10,
    3: 0.10,
}

# 検証期間で比較する相手候補数
K_VALUES = [1, 2, 3]

STAKE_PER_TICKET = 100


def num(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        x = float(value)
        if math.isfinite(x):
            return x
    except (TypeError, ValueError):
        pass
    return None


def as_int(value):
    x = num(value)
    return int(x) if x is not None and x.is_integer() else None


def normalize_date(value):
    if not value:
        return None
    value = str(value).strip().replace("/", "-")
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def boat_rows(container):
    output = {}
    if isinstance(container, dict):
        items = container.items()
    elif isinstance(container, list):
        items = enumerate(container, start=1)
    else:
        return output

    for key, row in items:
        if not isinstance(row, dict):
            continue
        boat = str(row.get("entry_number", key)).strip()
        if boat in BOATS and boat not in output:
            output[boat] = row
    return output


def make_features(boat, entries, previews, weather):
    own = entries[boat]
    own_preview = previews.get(boat, {})
    others = [b for b in BOATS if b != boat]

    features = {}

    for field in ENTRY_FIELDS:
        features["self_" + field] = num(own.get(field))

    for field in PREVIEW_FIELDS:
        features["self_" + field] = num(
            own_preview.get(field)
        )

    for field in ENTRY_FIELDS + PREVIEW_FIELDS:
        source = ENTRY_FIELDS if field in ENTRY_FIELDS else PREVIEW_FIELDS
        values = []

        for other in others:
            row = (
                entries[other] if field in ENTRY_FIELDS
                else previews.get(other, {})
            )
            value = num(row.get(field))
            if value is not None:
                values.append(value)

        features["others_" + field + "_mean"] = (
            float(np.mean(values)) if values else None
        )
        features["others_" + field + "_max"] = (
            float(np.max(values)) if values else None
        )
        features["others_" + field + "_min"] = (
            float(np.min(values)) if values else None
        )

    for field in WEATHER_FIELDS:
        features["weather_" + field] = num(
            weather.get(field)
        )

    return features


def load_races():
    grouped = {}
    files = sorted(glob.glob(os.path.join(RAW_DIR, "*.json")))
    errors = []

    for path in files:
        try:
            with open(path, encoding="utf-8") as f:
                wrapper = json.load(f)

            data = wrapper.get("data", wrapper)
            stadiums = (
                data.get("programs", {}).get("stadiums", {})
                if isinstance(data, dict) else {}
            )

            if not isinstance(stadiums, dict):
                continue

            for stadium_key, stadium in stadiums.items():
                if not isinstance(stadium, dict):
                    continue

                stadium_no = as_int(
                    stadium.get("stadium_number", stadium_key)
                )
                if stadium_no is None:
                    continue

                races = stadium.get("races", {})
                if not isinstance(races, dict):
                    continue

                for race_key, race in races.items():
                    if not isinstance(race, dict):
                        continue

                    date = normalize_date(
                        race.get("date") or wrapper.get("date")
                    )
                    race_no = as_int(
                        race.get("race_number", race_key)
                    )
                    if date is None or race_no is None:
                        continue

                    key = (date, stadium_no, race_no)
                    grouped.setdefault(key, []).append(race)

        except Exception as exc:
            errors.append({
                "file": os.path.basename(path),
                "error": str(exc),
            })

    races = []
    duplicates = 0
    excluded = 0

    for key, versions in grouped.items():
        if len(versions) != 1:
            duplicates += 1
            continue

        race = versions[0]
        entries = boat_rows(race.get("racers"))
        if set(entries) != set(BOATS):
            excluded += 1
            continue

        result = race.get("result")
        if not isinstance(result, dict):
            excluded += 1
            continue

        results = boat_rows(result.get("racers"))
        if set(results) != set(BOATS):
            excluded += 1
            continue

        places = {
            b: as_int(results[b].get("place_number"))
            for b in BOATS
        }

        if (
            any(v not in range(1, 7) for v in places.values())
            or sorted(places.values()) != [1, 2, 3, 4, 5, 6]
        ):
            excluded += 1
            continue

        preview = race.get("preview")
        if not isinstance(preview, dict):
            preview = {}

        previews = boat_rows(preview.get("racers"))
        weather = preview

        # 展示情報が欠けた艇は欠損値として扱い、補完器に任せる
        feature_rows = {
            b: make_features(b, entries, previews, weather)
            for b in BOATS
        }

        payouts = result.get("payouts", {})
        if not isinstance(payouts, dict):
            payouts = {}

        races.append({
            "date": key[0],
            "key": key,
            "features": feature_rows,
            "places": places,
            "payouts": payouts,
        })

    races.sort(key=lambda r: r["date"])

    return races, {
        "source_file_count": len(files),
        "duplicate_races_excluded": duplicates,
        "other_races_excluded": excluded,
        "errors": errors,
    }


def split_by_date(races):
    dates = sorted(set(r["date"] for r in races))
    if len(dates) < 3:
        raise ValueError("時系列分割に必要な開催日数が不足しています")

    train_end = max(1, int(len(dates) * 0.70))
    valid_end = max(train_end + 1, int(len(dates) * 0.85))
    valid_end = min(valid_end, len(dates) - 1)

    train_dates = set(dates[:train_end])
    valid_dates = set(dates[train_end:valid_end])
    test_dates = set(dates[valid_end:])

    return (
        [r for r in races if r["date"] in train_dates],
        [r for r in races if r["date"] in valid_dates],
        [r for r in races if r["date"] in test_dates],
    )


def fit_position_models(train, feature_names):
    x = []
    labels = {1: [], 2: [], 3: []}

    for race in train:
        for boat in BOATS:
            x.append([
                race["features"][boat][f]
                for f in feature_names
            ])
            for position in (1, 2, 3):
                labels[position].append(
                    int(race["places"][boat] == position)
                )

    models = {}

    for position in (1, 2, 3):
        if len(set(labels[position])) != 2:
            raise ValueError(
                str(position) + "着モデルの学習ラベルが不足"
            )

        model = Pipeline([
            ("imputer", SimpleImputer(
                strategy="median",
                add_indicator=True
            )),
            ("scaler", StandardScaler()),
            ("classifier", LogisticRegression(
                max_iter=3000,
                random_state=42
            )),
        ])
        model.fit(x, labels[position])
        models[position] = model

    return models


def predict_race(race, models, feature_names):
    probabilities = {}

    for position in (1, 2, 3):
        x = [
            [
                race["features"][boat][field]
                for field in feature_names
            ]
            for boat in BOATS
        ]
        values = models[position].predict_proba(x)[:, 1]
        probabilities[position] = {
            boat: float(values[i])
            for i, boat in enumerate(BOATS)
        }

    return probabilities


def cutoff_for_validation(validation, probabilities, position, rate):
    values = sorted(
        [
            probabilities[r["key"]][position]["6"]
            for r in validation
        ],
        reverse=True
    )
    index = max(0, min(len(values) - 1, math.ceil(len(values) * rate) - 1))
    return values[index]


def payout_for_combo(payouts, combo):
    rows = payouts.get("trifecta", [])
    if not isinstance(rows, list):
        return 0

    target = "-".join(combo)
    total = 0

    for row in rows:
        if not isinstance(row, dict):
            continue

        combination = str(row.get("combination", "")).strip()
        amount = as_int(row.get("amount")) or 0

        if combination == target and amount > 0:
            total += amount

    return total


def build_tickets(race, probabilities, boat6_position, k):
    remaining_positions = [
        p for p in (1, 2, 3) if p != boat6_position
    ]

    candidate_lists = {}

    for position in remaining_positions:
        ranked = sorted(
            [b for b in BOATS if b != "6"],
            key=lambda b: (
                -probabilities[position][b],
                int(b)
            )
        )
        candidate_lists[position] = ranked[:k]

    tickets = []

    for choices in itertools.product(
        *[candidate_lists[p] for p in remaining_positions]
    ):
        combo = [None, None, None]
        combo[boat6_position - 1] = "6"

        valid = True
        for position, boat in zip(remaining_positions, choices):
            combo[position - 1] = boat

        if len(set(combo)) != 3:
            valid = False

        if valid:
            tickets.append(tuple(combo))

    # 同一券種・同一レースの重複買い目を排除
    return sorted(set(tickets))


def evaluate_strategy(races, probabilities, cutoffs, k_by_scenario):
    total_cost = 0
    total_payout = 0
    total_tickets = 0
    hit_tickets = 0
    selected_races = {1: 0, 2: 0, 3: 0}
    scenario_stats = {}

    for position in (1, 2, 3):
        scenario_stats[position] = {
            "selected_races": 0,
            "tickets": 0,
            "hits": 0,
            "cost": 0,
            "payout": 0,
        }

    for race in races:
        probs = probabilities[race["key"]]

        for position in (1, 2, 3):
            if probs[position]["6"] < cutoffs[position]:
                continue

            selected_races[position] += 1
            scenario_stats[position]["selected_races"] += 1

            tickets = build_tickets(
                race,
                probs,
                position,
                k_by_scenario[position]
            )

            for ticket in tickets:
                combo = tuple(ticket)
                payout = payout_for_combo(
                    race["payouts"],
                    combo
                )

                total_tickets += 1
                total_cost += STAKE_PER_TICKET
                scenario_stats[position]["tickets"] += 1
                scenario_stats[position]["cost"] += STAKE_PER_TICKET

                if payout > 0:
                    hit_tickets += 1
                    total_payout += payout
                    scenario_stats[position]["hits"] += 1
                    scenario_stats[position]["payout"] += payout

    for position in (1, 2, 3):
        s = scenario_stats[position]
        s["net_yen"] = s["payout"] - s["cost"]
        s["roi_percent"] = round(
            s["payout"] / s["cost"] * 100, 2
        ) if s["cost"] else None
        s["ticket_hit_rate_percent"] = round(
            s["hits"] / s["tickets"] * 100, 3
        ) if s["tickets"] else None

    return {
        "selected_races_by_scenario": {
            str(k): v for k, v in selected_races.items()
        },
        "scenario_results": {
            str(k): v for k, v in scenario_stats.items()
        },
        "total_tickets": total_tickets,
        "hit_tickets": hit_tickets,
        "total_cost_yen": total_cost,
        "total_payout_yen": total_payout,
        "net_yen": total_payout - total_cost,
        "roi_percent": round(
            total_payout / total_cost * 100, 2
        ) if total_cost else None,
        "ticket_hit_rate_percent": round(
            hit_tickets / total_tickets * 100, 3
        ) if total_tickets else None,
    }


def main():
    races, source_info = load_races()

    if len(races) < 100:
        raise SystemExit("有効レース数が100未満のため中止")

    train, validation, test = split_by_date(races)

    feature_names = sorted(
        races[0]["features"]["1"].keys()
    )

    models = fit_position_models(train, feature_names)

    validation_probabilities = {
        r["key"]: predict_race(r, models, feature_names)
        for r in validation
    }
    test_probabilities = {
        r["key"]: predict_race(r, models, feature_names)
        for r in test
    }

    cutoffs = {
        position: cutoff_for_validation(
            validation,
            validation_probabilities,
            position,
            SCENARIOS[position]
        )
        for position in (1, 2, 3)
    }

    validation_tuning = {}
    selected_k = {}

    # 検証期間だけで相手候補数を決定する
    for position in (1, 2, 3):
        candidates = {}

        for k in K_VALUES:
            strategy = {1: 1, 2: 1, 3: 1}
            strategy[position] = k

            result = evaluate_strategy(
                validation,
                validation_probabilities,
                cutoffs,
                strategy
            )["scenario_results"][str(position)]

            candidates[str(k)] = result

        # ROIを優先。同率なら点数の少ない方を採用
        best_k = max(
            K_VALUES,
            key=lambda k: (
                candidates[str(k)]["roi_percent"]
                if candidates[str(k)]["roi_percent"] is not None
                else -1,
                -k
            )
        )

        selected_k[position] = best_k
        validation_tuning[str(position)] = {
            "tested_k_values": candidates,
            "selected_k": best_k,
        }

    # 検証期間で決めた設定を固定して最終テスト
    final_result = evaluate_strategy(
        test,
        test_probabilities,
        cutoffs,
        selected_k
    )

    # 参考として検証期間の同じ設定での結果も記録
    validation_result = evaluate_strategy(
        validation,
        validation_probabilities,
        cutoffs,
        selected_k
    )

    report = {
        "generated_at": datetime.now(JST).isoformat(),
        "purpose": "6号艇固定位置別3連単フォーメーション仮想検証",
        "source": source_info,
        "dataset": {
            "eligible_races": len(races),
            "date_from": races[0]["date"],
            "date_to": races[-1]["date"],
            "feature_count_per_boat": len(feature_names),
        },
        "split": {
            "method": "chronological",
            "train_races": len(train),
            "validation_races": len(validation),
            "final_test_races": len(test),
            "train_date_from": train[0]["date"],
            "train_date_to": train[-1]["date"],
            "validation_date_from": validation[0]["date"],
            "validation_date_to": validation[-1]["date"],
            "test_date_from": test[0]["date"],
            "test_date_to": test[-1]["date"],
        },
        "strategy": {
            "boat6_position_selection_percent": {
                str(k): SCENARIOS[k] * 100
                for k in SCENARIOS
            },
            "boat6_probability_cutoffs_from_validation": {
                str(k): cutoffs[k] for k in cutoffs
            },
            "opponent_candidate_counts_selected_on_validation":
                {str(k): selected_k[k] for k in selected_k},
            "stake_per_ticket_yen": STAKE_PER_TICKET,
            "payout_source": "result.payouts.trifecta",
        },
        "validation_tuning": validation_tuning,
        "validation_result": validation_result,
        "final_test_result": final_result,
        "limitations": [
            "候補数と6号艇の確率閾値は検証期間で決定し、最終テストでは固定。",
            "相手艇は着順別の独立分類モデルで順位付けしている。",
            "各艇の着順確率は独立推定であり、同時確率ではない。",
            "各シナリオは別々に仮想購入し、同一レースで複数シナリオが成立する場合がある。",
            "払戻金は3連単の該当組み合わせの記録額を使用。",
            "実購入履歴・手数料・資金制限は反映していない。",
            "本番予想や自動購入には接続しない。",
        ],
    }

    os.makedirs("data", exist_ok=True)
    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("===== 6号艇 3連単フォーメーション検証 =====")
    print("学習:", len(train))
    print("検証:", len(validation))
    print("最終テスト:", len(test))
    print("採用候補数:", selected_k)
    print("最終テスト投資:", final_result["total_cost_yen"])
    print("最終テスト払戻:", final_result["total_payout_yen"])
    print("最終テスト回収率:", final_result["roi_percent"])
    print("最終テスト収支:", final_result["net_yen"])
    print("出力:", OUTPUT)


if __name__ == "__main__":
    main()
