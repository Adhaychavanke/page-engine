"""Quick check before the heavy steps: is a reel due for this Page right now?

Uses only the Python standard library, so the workflow can skip installing packages
(and finish in seconds) on the many runs where nothing is due.
Prints go=true/false and writes it to GITHUB_OUTPUT.
"""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
CATCH_UP_MINUTES = 75          # same as common.py


def due_slot(now, slot_times):
    ist = now.astimezone(IST)
    today = ist.replace(hour=0, minute=0, second=0, microsecond=0)
    mins = [int(t[:2]) * 60 + int(t[3:]) for t in slot_times]
    cands = [today + timedelta(days=d, minutes=m) for d in (-1, 0) for m in mins]
    due = [c for c in cands if c <= ist + timedelta(minutes=5) and ist - c <= timedelta(minutes=CATCH_UP_MINUTES)]
    return max(due) if due else None


def decide():
    mode = (os.environ.get("MODE") or "normal").strip().lower()
    if mode in ("test", "now"):
        return True, f"mode {mode}"
    data = Path(os.environ.get("PAGE_DIR") or ".")
    cfg = json.loads((data / "page.json").read_text(encoding="utf-8"))
    card = cfg.get("style") == "card"
    live = data / ("live.txt" if card else "reels_live.txt")
    if not (live.exists() and live.read_text().strip().lower() == "yes"):
        return False, f"paused ({live.name} is not yes)"
    slot = due_slot(datetime.now(timezone.utc), cfg.get("slots") or [])
    if not slot:
        return False, "no slot due"
    try:
        if card:
            done = slot.astimezone(timezone.utc).isoformat() in json.loads((data / "posted.json").read_text())
        else:
            done = json.loads((data / "reel_state.json").read_text()).get("last_slot") == slot.isoformat()
    except (OSError, ValueError):
        done = False
    if done:
        return False, f"slot {slot:%H:%M} already posted"
    return True, f"slot {slot:%H:%M} due"


if __name__ == "__main__":
    go, why = decide()
    print(f"go={str(go).lower()} ({why})")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(f"go={str(go).lower()}\n")
