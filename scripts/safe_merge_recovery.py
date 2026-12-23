#!/usr/bin/env python3
"""Recover only verified missing 2026-12 result/preview fields."""
import argparse
import copy
import csv
import hashlib
import json
import os
from pathlib import Path
import tempfile
import urllib.request

BASE = "https://boatraceopenapi.github.io/api/v1/2026"
DATA = Path("data/races")
AUDIT = Path("audit-output")
BACKUP = AUDIT / "recovery-backups" / "detail-preview-202612"
REPORT = AUDIT / "safe_recovery_details_plan.csv"
# Each row: total, cancelled, result targets, preview targets, union,
# original file SHA256, canonical API SHA256, canonical planned SHA256.
VERIFIED = {
    '20261201': (144, 0, 0, 9, 9, '958410b22454cbc194de621ac65a1ec3b63c43e6dc3448175ef8ef3321f78ce9', '00dbde239fa79a6eee1d11da56b6994d9703a96bb5f9f53dbd1c66fc318e446e', '772d5f9bb94934a495e5b3949b906414eae8ed97b93aa1eb49f2f4311b90f9f9'),
    '20261202': (144, 12, 0, 101, 101, '413de9dbdb46d83e3671856c57e83cf17fcd34686134a9a0789e565aa8a53a70', 'a5e3a8cd883cdb78fecec0074b1d320d45244a6e301905669265956ff67b7cea', 'a9e828fc2cfba8018b7044ff3435541c749b0b08585579b54d04ffb13e9720c6'),
    '20261203': (144, 0, 0, 48, 48, 'a709bda02eae1a4d78713264ac212f359c60cebcbf00b6a23fd2bdb702361996', '29f2ef03fdc0fa2771c7999dc349ef153471ffa09fa3d603ab81beb2bb14d81f', '94a9c97421086e87b3e973e59761012a4b420d85aa169b7f1104cd9640d12200'),
    '20261209': (120, 0, 0, 118, 118, 'dc94e53ac3d0aac637527532b05804f96ae7eb8b880050e2211982d4ee69c464', '3f386df9345c228679989912399bfc0028ec45034f4f84c62e156df195127103', 'e256602165bf6061b9db5a7ce7366a4ff6432f077ea132b9d99977ea2c677633'),
    '20261210': (144, 0, 144, 141, 144, '7b818780e67395bc53af76592a713aa9a3c51b15b10c595af562dea153b079d3', '8c036cac955835b08173a86c8e3cac70541b23b13949c64ac6263c1d6e7fe36c', 'd45fc6f0f6b6c397f6073fb1ecf6f62f51724b2950dcbf9708124e233aa1406a'),
    '20261211': (156, 0, 155, 152, 155, '25e4b7ea803f21b4be3e97618ce17883e26606a3136f72596409edd6815f4e5a', 'c618f554bdfb62e961368666cf375f6ab74b31f49d0ce35f4e5d0b140f8e8887', 'c4543b378d2ba3cd17158e2a51ed6c4e28cda9a70f4fed46a08fd099ac3721f2'),
    '20261214': (168, 0, 168, 166, 168, 'c36ad2b41fae8aa06336f8f80d6e4d3e37dfc0cb889efd5e2f1b3ce0297fe4f9', '31a55845ca9265d61058c7fffef8e7c5a466fdaade6b29a1dc558417f669a768', '8d9002c4cccb8290e93f6d60847be7067c30325e083152656f3659d3bb723777'),
}
BOATS = set("123456")
CODES = set(range(1, 17)) | {99}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def digest(obj):
    return sha(json.dumps(obj, sort_keys=True, ensure_ascii=False,
                          separators=(",", ":")).encode("utf-8"))


def races(payload):
    return {(int(s), int(n)): r
            for s, st in payload.get("data", payload)["programs"]["stadiums"].items()
            for n, r in st["races"].items()}


def identity(obj):
    return (obj["date"], obj["stadium_number"], obj["race_number"])


def racers(obj):
    rows = obj["racers"]
    require(set(rows) == BOATS, "Unexpected boat keys")
    for b, row in rows.items():
        require(row["entry_number"] == int(b), "Wrong boat number")
    return rows


def fetch(day):
    request = urllib.request.Request(
        f"{BASE}/{day}.json", headers={"User-Agent": "BoatraceAIAnalyzer/1.0"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def fill(old, source, *, allow_empty_lists=False, prefix="", changes=None):
    """Fill nulls only; existing values (including zero/False) never change."""
    require(isinstance(old, dict) and isinstance(source, dict), "Bad field object")
    if changes is None:
        changes = []
    for key, value in old.items():
        if key not in source:
            continue
        fresh = source[key]
        field = f"{prefix}/{key}"
        if isinstance(value, dict):
            require(isinstance(fresh, dict), f"Invalid source type {field}")
            fill(value, fresh, allow_empty_lists=allow_empty_lists,
                 prefix=field, changes=changes)
        elif (value is None and fresh is not None) or (
            allow_empty_lists and value == [] and isinstance(fresh, list) and fresh
            and (field.startswith("/payouts/") or field == "/refunds")
        ):
            old[key] = copy.deepcopy(fresh)
            changes.append(field)
    return changes


def protect(old, new, path="", allowed_lists=False):
    """Verify no existing values are changed, removed, or new keys added."""
    if isinstance(old, dict):
        require(isinstance(new, dict) and old.keys() == new.keys(),
                f"Existing keys changed: {path}")
        for k, v in old.items():
            protect(v, new[k], path + "/" + k, allowed_lists)
    elif old is not None and not (
        allowed_lists and old == [] and
        (path.startswith("/payouts/") or path == "/refunds")
    ):
        require(type(old) == type(new) and old == new, f"Protected value changed: {path}")


def make_plan(day, original, source):
    planned = copy.deepcopy(original)
    old, api, out = races(original), races(source), races(planned)
    require(old.keys() == api.keys(), f"{day}: race keys changed")
    logs = []
    result_count = preview_count = cancelled = union = 0
    date = f"{day[:4]}-{day[4:6]}-{day[6:]}"
    for key, race in sorted(old.items()):
        a, o = api[key], out[key]
        rid = (date, *key)
        for obj in (race, a, race["result"], a["result"], race["preview"], a["preview"]):
            require(identity(obj) == rid, f"{day} {key}: wrong race/date")
        br, ar = racers(race["result"]), racers(a["result"])
        bp, ap = racers(race["preview"]), racers(a["preview"])
        old_places = [br[b]["place_number"] for b in sorted(BOATS)]
        api_places = [ar[b]["place_number"] for b in sorted(BOATS)]
        require(old_places == api_places, f"{day} {key}: finishing places changed")
        if all(p is None for p in old_places):
            require(day == "20261202" and key[0] == 11,
                    f"{day} {key}: unexpected cancelled race")
            cancelled += 1
            continue
        require(all(type(p) is int and p in CODES for p in old_places),
                f"{day} {key}: unexpected finishing place")
        for b in BOATS:
            number = racers(race)[b]["number"]
            require(number == racers(a)[b]["number"] == ar[b]["number"],
                    f"{day} {key}/{b}: registration mismatch")
            require(br[b]["number"] in (None, number),
                    f"{day} {key}/{b}: existing registration mismatch")

        rm = any(br[b]["number"] is None for b in BOATS)
        pm = any(bp[b]["exhibition_time"] is None and
                 ap[b]["exhibition_time"] is not None for b in BOATS)
        if not (rm or pm):
            continue
        result_changes = preview_changes = []
        if rm:
            result_changes = fill(o["result"], a["result"], allow_empty_lists=True)
            protect(race["result"], o["result"], allowed_lists=True)
            require(all(x["number"] is not None for x in racers(o["result"]).values()),
                    f"{day} {key}: result still incomplete")
        if pm:
            # Existing weather values and parts lists remain untouched.
            preview_changes = fill(o["preview"], a["preview"])
            protect(race["preview"], o["preview"])
            for b in BOATS:
                require(ap[b]["exhibition_time"] is None or
                        racers(o["preview"])[b]["exhibition_time"] ==
                        ap[b]["exhibition_time"], f"{day} {key}: exhibition mismatch")
        require([racers(o["result"])[b]["place_number"] for b in sorted(BOATS)] ==
                old_places, f"{day} {key}: protected finishing place changed")
        require(not rm or bool(result_changes), "Empty result patch")
        require(not pm or bool(preview_changes), "Empty preview patch")
        result_count += rm
        preview_count += pm
        union += 1
        logs.append((day, *key, int(rm), int(pm),
                     len(result_changes), len(preview_changes)))
    return planned, (len(old), cancelled, result_count, preview_count, union), logs


def stage(path, raw):
    fd, name = tempfile.mkstemp(prefix=".recovery-", dir=path.parent)
    with os.fdopen(fd, "wb") as f:
        f.write(raw)
    return Path(name)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("dates", nargs="+")
    p.add_argument("--apply", action="store_true")
    args = p.parse_args()
    require(args.dates == sorted(VERIFIED), "All seven approved dates must be supplied")
    plans = []
    logs = []
    for day in args.dates:
        total, cancelled, rc, pc, uc, old_hash, source_hash, output_hash = VERIFIED[day]
        path = DATA / f"{day}.json"
        raw = path.read_bytes()
        require(sha(raw) == old_hash, f"{day}: original file changed, re-audit required")
        old = json.loads(raw)
        source = fetch(day)
        require(digest(source) == source_hash, f"{day}: API changed, re-audit required")
        planned, counts, rows = make_plan(day, old, source)
        require(counts == (total, cancelled, rc, pc, uc), f"{day}: counts changed")
        require(digest(planned) == output_hash, f"{day}: planned output changed")
        raw_new = (json.dumps(planned, ensure_ascii=False, indent=2) + "\n").encode()
        require(json.loads(raw_new) == planned, f"{day}: output validation failed")
        plans.append((path, raw, raw_new))
        logs.extend(rows)
        print(f"{day}: result={rc}, preview={pc}, unique={uc}, cancelled={cancelled}, VERIFIED")
    require(len(logs) == 743 and sum(x[3] for x in logs) == 467 and
            sum(x[4] for x in logs) == 735, "Unexpected grand totals")
    AUDIT.mkdir(exist_ok=True)
    with REPORT.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(("date", "stadium_id", "race_no", "result_missing",
                         "preview_missing", "result_fields_filled", "preview_fields_filled"))
        writer.writerows(logs)
    print("TOTAL: result=467, preview=735, unique=743")
    if not args.apply:
        print("DRY RUN: all JSON files untouched")
        return
    # Preflight the entire batch before writing any backup or race file.
    for path, raw, _ in plans:
        require(path.read_bytes() == raw, f"Original changed during validation: {path}")
        backup = BACKUP / path.name
        require(not backup.exists() or backup.read_bytes() == raw,
                f"An unrelated backup would be overwritten: {backup}")
    BACKUP.mkdir(parents=True, exist_ok=True)
    for path, raw, _ in plans:
        backup = BACKUP / path.name
        if not backup.exists():
            with backup.open("xb") as f:
                f.write(raw)
        require(backup.read_bytes() == raw, f"Backup validation failed: {backup}")
    staged = []
    replaced = []
    try:
        for path, raw, new in plans:
            temp = stage(path, new)
            staged.append((path, raw, temp))
            require(temp.read_bytes() == new, "Staged output changed")
        for path, raw, temp in staged:
            require(path.read_bytes() == raw, f"Original changed before apply: {path}")
            os.replace(temp, path)
            replaced.append((path, raw))
        for path, _, new in plans:
            require(path.read_bytes() == new, f"Write validation failed: {path}")
    except BaseException:
        for path, raw in reversed(replaced):
            os.replace(stage(path, raw), path)
        raise
    finally:
        for _, _, temp in staged:
            temp.unlink(missing_ok=True)
    print("APPLY: seven backups verified and seven JSON files recovered")


if __name__ == "__main__":
    main()
