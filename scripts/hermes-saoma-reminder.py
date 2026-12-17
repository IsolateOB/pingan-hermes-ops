#!/usr/bin/env python3
"""
Weekly Thu/Fri QR-scan reminder dispatcher for 凤鸣九霄部家族办公室 via wechat-bridge.
- Thursday (weekday=3) 09:25 & 11:05: 高才扫码提醒
- Friday   (weekday=4) 09:25 & 11:05: 英才、优才扫码提醒
"""

import argparse
from datetime import datetime
import json
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Asia/Shanghai")
BRIDGE_URL = "http://127.0.0.1:18790"
TARGET_GROUP = "凤鸣九霄部家族办公室"

AUDIENCE_BY_WEEKDAY = {
    3: "高才",
    4: "英才、优才",
}


def build_message(weekday: int, slot: str) -> str:
    audience = AUDIENCE_BY_WEEKDAY[weekday]
    return f"扫码提醒（{slot}）：各位{audience}伙伴记得扫码哦～"


def check_bridge() -> str:
    try:
        req = Request(f"{BRIDGE_URL}/status", headers={"Accept": "application/json"})
        with urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return "ready" if data.get("ok") is True and data.get("state") == "main" else "bridge_not_ready"
    except (OSError, ValueError, HTTPError, URLError):
        return "bridge_unreachable"


def send_message(chat_name: str, text: str) -> tuple[bool, dict]:
    payload = json.dumps({"chat": chat_name, "text": text}, ensure_ascii=False).encode("utf-8")
    req = Request(
        f"{BRIDGE_URL}/send",
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        ok = data.get("ok") is True and data.get("queued") is True
        return ok, data
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return False, {"error": f"HTTP {exc.code}: {body}"}
    except (OSError, ValueError, URLError) as exc:
        return False, {"error": str(exc)}


def main() -> None:
    parser = argparse.ArgumentParser(description="Thu/Fri QR-scan group reminder")
    parser.add_argument("--mode", choices=("send", "audit", "preview"), default="send")
    parser.add_argument("--weekday", type=int, default=None, help="0=Mon..6=Sun (default: Asia/Shanghai now)")
    parser.add_argument("--slot", choices=("09:25", "11:05"), default=None)
    args = parser.parse_args()

    now = datetime.now(ZONE)
    weekday = args.weekday if args.weekday is not None else now.weekday()
    slot = args.slot
    if slot is None:
        if now.hour == 9:
            slot = "09:25"
        elif now.hour == 11:
            slot = "11:05"

    if args.mode == "audit":
        status = check_bridge()
        out = {"mode": "audit", "target": TARGET_GROUP, "bridge": status}
        print(json.dumps(out, ensure_ascii=False))
        if status != "ready":
            sys.exit(1)
        return

    if weekday not in AUDIENCE_BY_WEEKDAY:
        print(json.dumps({"date": now.date().isoformat(), "sent": 0, "reason": "not_thu_or_fri", "weekday": weekday}, ensure_ascii=False))
        return

    if slot is None:
        print(json.dumps({"date": now.date().isoformat(), "sent": 0, "reason": "outside_reminder_slot", "hour": now.hour}, ensure_ascii=False))
        return

    message = build_message(weekday, slot)
    if args.mode == "preview":
        print(json.dumps({
            "mode": "preview",
            "target": TARGET_GROUP,
            "weekday": weekday,
            "slot": slot,
            "message": message,
        }, ensure_ascii=False))
        return

    ok, detail = send_message(TARGET_GROUP, message)
    out = {
        "date": now.date().isoformat(),
        "mode": "send",
        "target": TARGET_GROUP,
        "weekday": weekday,
        "slot": slot,
        "message": message,
        "ok": ok,
        "detail": detail,
    }
    print(json.dumps(out, ensure_ascii=False))
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
