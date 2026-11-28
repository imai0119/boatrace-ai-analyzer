
import json
import os
import sys
import urllib.request
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))
BASE_URL = "https://www1.mbrace.or.jp/od2"
ROOT = Path("data/raw/official")
LOG = Path("data/logs/official_collect.jsonl")


def download_one(day, kind):
    folder = ROOT / kind
    folder.mkdir(parents=True, exist_ok=True)

    lower = kind.lower()
    yyyymm = day.strftime("%Y%m")
    yymmdd = day.strftime("%y%m%d")
    filename = f"{lower}{yymmdd}.lzh"
    target = folder / filename

    if target.exists() and target.stat().st_size > 0:
        return "skip"

    url = f"{BASE_URL}/{kind}/{yyyymm}/{filename}"
    temp = target.with_suffix(".part")

    request = urllib.request.Request(
        url,
        headers={"User-Agent": "BoatRaceAIAnalyzer/1.0"}
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            content = response.read()

        if len(content) < 20 or content.lstrip().startswith(b"<"):
            raise ValueError("Invalid or empty file")

        temp.write_bytes(content)
        os.replace(temp, target)

        return f"downloaded ({len(content)} bytes)"

    except Exception as error:
        if temp.exists():
            temp.unlink()

        return f"failed: {type(error).__name__}: {error}"


def main():
    if len(sys.argv) > 1:
        day = datetime.strptime(
            sys.argv[1], "%Y%m%d"
        ).date()
    else:
        day = (
            datetime.now(JST).date()
            - timedelta(days=1)
        )

    LOG.parent.mkdir(parents=True, exist_ok=True)

    results = []

    for kind in ("K", "B"):
        status = download_one(day, kind)
        results.append({
            "date": day.isoformat(),
            "type": kind,
            "status": status,
            "checked_at": datetime.now(JST).isoformat()
        })
        print(kind, status)

    with LOG.open("a", encoding="utf-8") as file:
        for result in results:
            file.write(
                json.dumps(result, ensure_ascii=False) + "\n"
            )

    print("Target date:", day.isoformat())
    print("Collection test finished.")


if __name__ == "__main__":
    main()
