"""Verify the frozen, anonymized inventory using Python's standard library."""
import csv
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path, PurePosixPath

def check(ok, text):
    if not ok:
        raise ValueError(text)

def verify_library():
    with Path(__file__).with_name("library.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    check(len(rows) == len({row["session_id"] for row in rows}) == 77, "Expected 77 unique sessions")
    check(Counter(r["game"] for r in rows) == {
        "Terraria": 44, "Grand Theft Auto VI": 30, "Final Fantasy VII Remake": 1,
        "Firewatch": 1, "Vampire Survivors": 1
    }, "Game counts")
    check(Counter(r["copy_status"] for r in rows) == {"Saved":43, "Waiting":30, "Skipped":1, "Original":3}, "Copy states")
    check(Counter(r["fps_label"] for r in rows) == {"30":62,"60":12,"variable":3}, "Frame rates")
    check(Counter(r["height"] for r in rows) == {"1080":54,"720":21,"1440":2}, "Resolutions")
    paths = set()
    durations = [int(r["duration_s"]) for r in rows]
    check((sum(durations),min(durations),max(durations)) == (761759,5,21240), "Rounded durations")
    sequences = defaultdict(list)
    for r in rows:
        sequences[r["playthrough_id"]].append(int(r["sequence"]))
        check(bool(r["source_caution"]) == (r["copy_status"] == "Original"), "Tail exception")
        check(bool(r["copy_path"]) == (r["copy_status"] == "Saved"), "Pairing")
        for group in ("original","copy"):
            path, val, unit = (r[group + "_" + suffix] for suffix in ("path","size","unit"))
            if group == "copy" and not path:
                check(not val and not unit, "Absent copy with metadata")
                continue
            p = PurePosixPath(path)
            check(not p.is_absolute() and ".." not in p.parts and p.suffix == ".mp4" and path not in paths, "Bad reference")
            paths.add(path)
            check(Decimal(val)>0 and unit in {"GiB","MiB","KiB"}, "Size")
    for seq in sequences.values():
        check(sorted(seq)==list(range(1, len(seq)+1)), "Sequence")
    check(len(paths) == 120, "Rendition count")
    print("PASS | 77 sessions | 5 games | 120 physical references | 761,759 rounded seconds")

if __name__ == "__main__":
    verify_library()
