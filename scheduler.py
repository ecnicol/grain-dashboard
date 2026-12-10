"""Runs forever (in the NAS 'scheduler' container): every few minutes it saves
quotes and checks alerts; once a day it refreshes full price history.
Settings live under `schedule:` in config.yaml (re-read every loop)."""
import os
import subprocess
import sys
import time
from datetime import datetime

from grainapp.config import load_config


def in_window(now: datetime, sched: dict) -> bool:
    if now.weekday() not in sched.get("days", [0, 1, 2, 3, 4]):
        return False
    start, end = sched.get("start", "07:00"), sched.get("end", "15:30")
    return start <= now.strftime("%H:%M") <= end


def run(args):
    print(datetime.now().strftime("%Y-%m-%d %H:%M"), "running fetch_job", *args, flush=True)
    subprocess.run([sys.executable, "fetch_job.py", *args])


def main():
    from grainapp import receiver
    receiver.start(int(os.environ.get("RECEIVER_PORT", 8502)))
    print("bid text receiver listening on port", os.environ.get("RECEIVER_PORT", 8502), flush=True)
    last_history = None
    while True:
        sched = load_config().get("schedule", {})
        now = datetime.now()
        if in_window(now, sched):
            run([])
        if now.strftime("%H:%M") >= sched.get("history_at", "17:00") and last_history != now.date() \
                and now.weekday() < 5:
            run(["--history"])
            last_history = now.date()
        time.sleep(max(1, int(sched.get("every_minutes", 15))) * 60)


if __name__ == "__main__":
    main()
