
import json
from pathlib import Path
from collections import Counter, defaultdict

RAW = Path("data/races")
HISTORY = Path("data/recommendation_history")


def num(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def load_race_index():
    index = {}

    for path in sorted(RAW.glob("*.json")):
        try:
            wrapper = json.loads(path.read_text(encoding="utf-8"))
            data = wrapper.get("data", wrapper)
            if "programs" not in data:
                data = data.get("data", data)

            stadiums = data.get("programs", {}).get("stadiums", {})

            for sk, stadium in stadiums.items():
                sn = num(stadium.get("stadium_number")) or num(sk)
                if sn is None:
                    continue

                for rk, race in stadium.get("races", {}).items():
                    date = race.get("date") or wrapper.get("date")
                    rn = num(race.get("race_number")) or num(rk)

                    if not date or rn is None:
                        continue

                    result = race.get("result")
                    racers = result.get("racers", []) if isinstance(result, dict) else []

                    if isinstance(racers, dict):
                        racers = list(racers.values())

                    boat6 = next(
                        (
                            r for r in racers
                            if isinstance(r, dict)
                            and num(r.get("entry_number")) == 6
                        ),
                        None
                    )

                    place = num(boat6.get("place_number")) if boat6 else None

                    index[(str(date), sn, rn)] = {
                        "has_result": isinstance(result, dict),
                        "has_boat6": boat6 is not None,
                        "place": place,
                        "file": path.name
                    }

        except Exception as error:
            print("FILE ERROR:", path.name, str(error))

    return index


def main():
    if not HISTORY.exists():
        raise FileNotFoundError("History folder not found")

    recommendations = {}

    for path in sorted(HISTORY.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))

        for rec in data.get("recommendations", []):
            key = (
                str(rec.get("date")),
                num(rec.get("stadium_number")),
                num(rec.get("race_number"))
            )

            if key[0] == "None" or None in key:
                continue

            if key not in recommendations:
                recommendations[key] = rec

    race_index = load_race_index()

    daily = defaultdict(Counter)
    samples = defaultdict(list)

    for key, rec in recommendations.items():
        date = key[0]
        race = race_index.get(key)

        if race is None:
            reason = "NO_MATCHING_RACE"
        elif not race["has_result"]:
            reason = "NO_RESULT_OBJECT"
        elif not race["has_boat6"]:
            reason = "NO_BOAT6_ROW"
        elif race["place"] not in range(1, 7):
            reason = "INVALID_BOAT6_PLACE"
        else:
            reason = "MATCHED"

        daily[date][reason] += 1

        if reason != "MATCHED" and len(samples[reason]) < 12:
            samples[reason].append({
                "date": date,
                "stadium": key[1],
                "race": key[2],
                "decision": rec.get("decision"),
                "result_file": race["file"] if race else None
            })

    print("UNIQUE RECOMMENDATIONS:", len(recommendations))
    print("RACE RECORDS:", len(race_index))
    print("")

    totals = Counter()

    for date in sorted(daily):
        counts = daily[date]
        print("DATE:", date, dict(counts))
        totals.update(counts)

    print("")
    print("TOTALS:", dict(totals))
    print("")

    for reason, items in samples.items():
        print("SAMPLES:", reason)
        for item in items:
            print(item)


if __name__ == "__main__":
    main()
