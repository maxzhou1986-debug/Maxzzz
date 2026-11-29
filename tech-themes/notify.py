"""Send confirmed intraday signals to the owner's mobile notification topic."""
import datetime as dt
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TZ = dt.timezone(dt.timedelta(hours=8))
URL = "https://maxzhou1986-debug.github.io/Maxzzz/tech-themes/"
STATE = ROOT / "push-state.json"


def read(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8-sig"))


def publish(topic, title, body):
    payload = json.dumps(dict(topic=topic, title=title, message=body, click=URL, priority=4)).encode()
    request = urllib.request.Request("https://ntfy.sh/", data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=15) as response:
        if not json.load(response).get("id"):
            raise RuntimeError("Notification service did not acknowledge delivery")


def sample(now, snapshot, boards):
    if now.weekday() >= 5 or snapshot["asof"] != now.strftime("%Y%m%d"):
        return None
    hhmm = now.strftime("%H%M")
    session = "am" if "0930" <= hhmm <= "1130" else "pm" if "1300" <= hhmm <= "1500" else None
    if not session or len(snapshot["ranking"]) != 9 or len(boards) != 9:
        return None
    stamps = []
    for day, _, minutes in snapshot["minutes"].values():
        if day != snapshot["asof"] or not minutes:
            return None
        stamps.append(dt.datetime.strptime(day + minutes[-1][0], "%Y%m%d%H%M").replace(tzinfo=TZ))
    board_map = {b["name"]: b for b in boards}
    rows = {}
    for rank, row in enumerate(snapshot["ranking"], 1):
        board = board_map[row["name"]]
        if not board["valid"]:
            return None
        stamps.append(dt.datetime.strptime(board["asof"], "%Y-%m-%d %H:%M").replace(tzinfo=TZ))
        rows[row["name"]] = [rank, row["ex"], board["up"], board["valid"]]
    if not stamps or any(not 0 <= (now - stamp).total_seconds() < 360 for stamp in stamps):
        return None
    return dict(session=snapshot["asof"] + session, t=int(min(stamps).timestamp()), rows=rows)


def advance(state, point):
    history = state.get("history", [])
    if not history or history[-1]["session"] != point["session"] or point["t"] - history[-1]["t"] > 720:
        state = {"history": [], "pending": [], "sent": []}
        history = state["history"]
    if history and point["t"] <= history[-1]["t"]:
        return state, []
    window = [h for h in history if 720 <= point["t"] - h["t"] <= 1200]
    base = min(window, key=lambda h: abs(point["t"] - h["t"] - 900)) if window else None
    signals, active = [], []
    for name, (rank, excess, up, valid) in point["rows"].items():
        if base is None:
            continue
        prior, prior_excess, prior_up, prior_valid = base["rows"][name]
        if rank < prior and excess > prior_excess and up/valid > max(.5, prior_up/prior_valid):
            active.append(name)
            if name in state["pending"] and name not in state["sent"]:
                signals.append(f"{name}：第{prior} → 第{rank}，超额 {excess:+.2f} 个百分点，{up}/{valid} 家上涨。")
                state["sent"].append(name)
    state["sent"] = [n for n in state["sent"] if n in active]
    state["pending"] = active
    state["history"] = [h for h in history if point["t"]-h["t"] < 1200] + [point]
    return state, signals


def main():
    topic = os.getenv("NTFY_TOPIC", "").strip()
    if not topic:
        print("::warning::Set repository secret NTFY_TOPIC to activate mobile delivery.")
        return
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", topic):
        raise ValueError("Invalid NTFY_TOPIC")
    if "--test" in sys.argv:
        publish(topic, "A股监控 · 通知测试", "云端推送已连接。点击打开九条主线监控。")
        return
    now = dt.datetime.now(TZ)
    point = sample(now, read("snapshot.json"), read("breadth.json"))
    if point is None:
        return
    state, signals = advance(read(STATE.name) if STATE.exists() else {}, point)
    if signals:
        publish(topic, now.strftime("%H:%M") + " A股主线转强", "\n".join(signals))
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, separators=(",", ":")), encoding="utf8")
    tmp.replace(STATE)


if __name__ == "__main__":
    main()
