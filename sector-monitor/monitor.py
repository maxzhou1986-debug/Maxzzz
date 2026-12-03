"""Monitor Tencent Finance one-minute A-share quotes from GitHub Actions."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import json
import math
import os
from pathlib import Path
import re
import sys
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
STATE = Path(__file__).with_name("state.json")
SYMBOLS = {
    "全志科技": "sz300458", "星宸科技": "sz301536", "恒玄科技": "sh688608",
    "瑞芯微": "sh603893", "乐鑫科技": "sh688018", "晶晨股份": "sh688099",
    "寒武纪": "sh688256", "海光信息": "sh688041", "中芯国际": "sh688981",
    "创业板指": "sz399006", "科创50": "sh000688",
}
GROUPS = {
    "端侧AI": ("全志科技", "星宸科技", "恒玄科技", "瑞芯微", "乐鑫科技", "晶晨股份"),
    "国产算力": ("寒武纪", "海光信息", "中芯国际"),
}
TITLES = {
    "confirmed": "板块同步放量突破", "breakout_watch": "放量突破观察",
    "stop_watch": "缩量止跌观察", "invalidated": "前一信号失效",
}
MORNING, AFTERNOON = (930, 1130), (1300, 1500)
MINUTE = dt.timedelta(minutes=1)


def fetch(code):
    url = "https://web.ifzq.gtimg.cn/appstock/app/minute/query?code=" + code
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Cache-Control": "no-cache"})
    with urlopen(request, timeout=10) as response:
        raw = json.load(response)
    if raw["code"] != 0:
        raise ValueError("Tencent quote error")
    quote = raw["data"][code]
    payload = quote["data"]
    metadata = quote["qt"][code]
    if metadata[2] != code[2:]:
        raise ValueError("Quote code mismatch")
    previous_close = float(metadata[4])
    if not math.isfinite(previous_close) or previous_close <= 0:
        raise ValueError("Invalid previous close")

    rows = []
    for line in payload["data"]:
        hhmm, price, volume, *_ = line.split()
        minute = int(hhmm)
        if not (930 <= minute <= 1130 or 1300 <= minute <= 1500):
            continue
        stamp = dt.datetime.strptime(payload["date"] + hhmm, "%Y%m%d%H%M").replace(tzinfo=TZ)
        price, volume = float(price), int(volume)
        if not math.isfinite(price) or price <= 0 or volume < 0:
            raise ValueError("Invalid price or volume")
        if rows and (stamp <= rows[-1][0] or volume < rows[-1][2]):
            raise ValueError("Non-monotonic timestamps or cumulative volume")
        rows.append((stamp, price, volume))
    if len(rows) < 2 or rows[-1][2] <= rows[0][2]:
        raise ValueError("Minute volume unavailable")
    return rows, previous_close


def evaluate(rows, previous_close, now, session):
    last_expected_minute = min(now.hour * 100 + now.minute, session[1])
    rows = [r for r in rows if session[0] <= r[0].hour * 100 + r[0].minute <= last_expected_minute]
    if not rows or not 0 <= (now - rows[-1][0]).total_seconds() < 6 * 60:
        raise ValueError("No recent minute in this session")
    stamp, price, _ = rows[-1]
    result = dict(time=stamp.isoformat(), price=price,
                  day_change_pct=round((price / previous_close - 1) * 100, 2))
    window = rows[-16:]
    if len(window) < 16 or any(b[0] - a[0] != MINUTE for a, b in zip(window, window[1:])):
        return result
    closes = [r[1] for r in window]
    v5 = window[-1][2] - window[-6][2]
    prev5 = window[-6][2] - window[-11][2]
    high, low = max(closes[:-1]), min(closes[-10:-5])
    return dict(result, v5=v5, previous_v5=prev5, high15=high, stop_level=low,
                breakout=price > high and prev5 > 0 and v5 > 1.35 * prev5,
                volume_stop=prev5 > 0 and v5 < 0.8 * prev5 and min(closes[-5:]) >= low)


def handle_symbol(item, now, session, probe):
    name, code = item
    try:
        rows, prior = fetch(code)
        stamp, price, volume = rows[-1]
        print(f"{name} {code} 腾讯 {len(rows)}条 {stamp:%Y-%m-%d %H:%M} 收盘点位 {price} 累计量 {volume}", flush=True)
        if probe:
            if not 0 <= (now.date() - stamp.date()).days <= 10:
                raise ValueError("Latest trading date is implausible")
            return name, {"price": price, "date": stamp.date().isoformat()}
        return name, evaluate(rows, prior, now, session)
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        print(f"{name} {code}: {exc}", flush=True)
        return name, {"error": str(exc)}


def notify(title, body, test=False):
    key = os.environ.get("BARK_KEY", "").strip()
    if key:
        payload = json.dumps({"device_key": key, "title": title, "body": body, "group": "sector-monitor"}).encode()
        request = Request("https://api.day.app/push", data=payload, headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=12) as response:
            if json.load(response).get("code") != 200:
                raise RuntimeError("Bark did not accept the message")
        print("Bark accepted notification")
        return
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if topic:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", topic):
            raise ValueError("Invalid NTFY_TOPIC")
        sys.path.insert(0, str(STATE.parent.parent / "tech-themes"))
        from notify import publish
        publish(topic, title, body)
        print("ntfy accepted notification")
        return
    if test:
        raise SystemExit("No BARK_KEY or NTFY_TOPIC configured")
    print("iPhone delivery unavailable: no notification secret")


def update_signals(stocks, previous):
    signals = previous.copy()
    alerts = []
    for group, names in GROUPS.items():
        for name in names:
            row = stocks[name]
            if "v5" not in row:
                continue
            stamp = row["time"]
            prior = previous.get(name, {})
            if stamp <= prior.get("time", ""):
                continue
            before = prior.get("kind")
            level = prior.get("level")
            kind = before
            if before in ("confirmed", "breakout_watch", "stop_watch") and row["price"] < level:
                kind, level = "invalidated", None
            elif row["breakout"]:
                count = sum(stocks[n].get("breakout", False) and stocks[n].get("time") == stamp for n in names)
                kind = "confirmed" if count >= 2 or before == "confirmed" else "breakout_watch"
                level = row["high15"]
            elif row["volume_stop"] and before not in ("confirmed", "breakout_watch", "stop_watch"):
                kind, level = "stop_watch", row["stop_level"]
            if kind != before and kind is not None:
                alerts.append(f"{name} · {group} · {TITLES[kind]} {stamp[11:16]}，"
                              f"价格 {row['price']:.2f}，5分钟成交量 {row['v5']} / 前5分钟 {row['previous_v5']}")
            signals[name] = dict(kind=kind, level=level, time=stamp)
    return signals, alerts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--probe", action="store_true", help="Validate real quote history without sending a signal")
    modes.add_argument("--test-push", action="store_true", help="Send one clearly labeled iPhone test")
    args = parser.parse_args()
    if args.test_push:
        notify("端侧AI / 国产算力 · 通知测试", "Maxzzz 盘中监控的云端通知测试。", test=True)
        return

    now = dt.datetime.now(TZ)
    hhmm = now.hour * 100 + now.minute
    session = None
    if now.weekday() < 5:
        if 932 <= hhmm <= 1137:
            session = MORNING
        elif 1302 <= hhmm <= 1507:
            session = AFTERNOON
    if session is None and not args.probe:
        print("Outside regular trading window")
        return

    with ThreadPoolExecutor(max_workers=5) as pool:
        stocks = dict(pool.map(lambda item: handle_symbol(item, now, session, args.probe), SYMBOLS.items()))
    valid = sum("price" in row for row in stocks.values())
    print(f"Valid quotes: {valid}/{len(SYMBOLS)}")
    if args.probe:
        if valid != len(SYMBOLS) or len({r.get("date") for r in stocks.values()}) != 1:
            raise SystemExit("Incomplete or inconsistent quote probe")
        return
    if valid == 0:
        print("::warning::No fresh quotes; existing state preserved; no notifications sent")
        return

    old = json.loads(STATE.read_text()) if STATE.exists() else {}
    session_key = f"{now.date()}-{session[0]}"
    previous = old.get("signals", {}) if old.get("session") == session_key else {}
    signals, alerts = update_signals(stocks, previous)
    if old.get("session") == session_key and old.get("stocks") == stocks and old.get("signals") == signals:
        return
    if alerts:
        notify("端侧AI / 国产算力 · 盘中量价", "\n".join(alerts))
    state = dict(session=session_key, updated_at=now.isoformat(), stocks=stocks, signals=signals, alerts=alerts)
    temp = STATE.with_suffix(".tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n")
    temp.replace(STATE)


if __name__ == "__main__":
    main()
