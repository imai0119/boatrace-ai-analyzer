
import json
import re
import shutil
from pathlib import Path

SOURCE = Path("data/boat6_recommendations.json")
HISTORY_DIR = Path("data/recommendation_history")


def main():
    if not SOURCE.is_file():
        raise FileNotFoundError(f"{SOURCE} が見つかりません")

    with SOURCE.open(encoding="utf-8") as file:
        payload = json.load(file)

    generated_at = payload.get("generated_at")
    if not generated_at:
        raise ValueError("generated_at がありません")

    safe_stamp = re.sub(r"[^0-9]", "", str(generated_at))
    if len(safe_stamp) < 14:
        raise ValueError("generated_at の形式を確認できません")

    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    target = HISTORY_DIR / f"{safe_stamp[:8]}_{safe_stamp[8:14]}.json"

    if target.exists():
        print(f"History already saved: {target}")
        return

    shutil.copy2(SOURCE, target)
    print(f"History saved: {target}")
    print("Races:", len(payload.get("recommendations", [])))


if __name__ == "__main__":
    main()
