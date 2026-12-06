#!/usr/bin/env python3
"""
CLI for creating, scheduling, listing, and cancelling native WeChat #接龙 cards
via the local wechat-bridge HTTP API (http://127.0.0.1:18790).
"""

import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
BRIDGE_URL = "http://127.0.0.1:18790"


def _http_json(method: str, path: str, payload: dict | None = None) -> dict:
    url = f"{BRIDGE_URL}{path}"
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise SystemExit(f"HTTP {e.code} from bridge: {err_body}")


def _read_body(args: argparse.Namespace) -> str:
    if getattr(args, "body_file", ""):
        txt = Path(args.body_file).read_text(encoding="utf-8")
    else:
        txt = args.body or ""
    txt = txt.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not txt:
        raise SystemExit("Error: solitaire body is empty")
    return txt


def _parse_at(at_str: str) -> str:
    s = at_str.strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M"):
        try:
            dt = datetime.strptime(s, fmt).replace(tzinfo=TZ)
            return dt.isoformat()
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(at_str.strip())
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TZ)
        return dt.isoformat()
    except ValueError:
        raise SystemExit(f"Invalid datetime format (expected 'YYYY-MM-DD HH:MM'): {at_str}")


def build_golf_weekly_body(ref_day: date) -> str:
    # Upcoming full Monday-Sunday week; on Sunday (weekday==6), days_until_mon == 1.
    days_until_mon = (7 - ref_day.weekday()) % 7 or 7
    mon = ref_day + timedelta(days=days_until_mon)
    sun = mon + timedelta(days=6)
    return (
        f"高尔夫练习 {mon.month}.{mon.day}～{sun.month}.{sun.day}\n"
        f"下午 13:00\n\n"
        f"K高尔夫运动中心 KGolf Centre(陆家嘴店)(浦东新区陆家嘴街道浦东大道138号3楼)\n\n"
        f"例 周一、周四、周五：145"
    )


def cmd_send(args: argparse.Namespace) -> None:
    body = _read_body(args)
    res = _http_json(
        "POST",
        "/jielong",
        {
            "chat": args.chat.strip(),
            "body": body,
            "first_item": args.first_item.strip() or "小凤",
            "created_by": args.created_by.strip(),
        },
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


def cmd_schedule(args: argparse.Namespace) -> None:
    body = _read_body(args)
    run_iso = _parse_at(args.at)
    dt = datetime.fromisoformat(run_iso)
    if dt.timestamp() <= datetime.now(TZ).timestamp():
        raise SystemExit(f"Error: scheduled time {run_iso} is already in the past")
    res = _http_json(
        "POST",
        "/jielong",
        {
            "chat": args.chat.strip(),
            "body": body,
            "first_item": args.first_item.strip() or "小凤",
            "run_at": run_iso,
            "created_by": args.created_by.strip(),
        },
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


def cmd_list(args: argparse.Namespace) -> None:
    qs = urllib.parse.urlencode(
        {"chat": args.chat.strip(), "all": "1" if args.all else "0"}
    )
    res = _http_json("GET", f"/jielong?{qs}")
    print(json.dumps(res, ensure_ascii=False, indent=2))


def cmd_cancel(args: argparse.Namespace) -> None:
    if not args.id and not args.chat:
        raise SystemExit("Error: pass --id or --chat")
    res = _http_json(
        "POST",
        "/jielong/cancel",
        {"id": args.id.strip(), "chat": args.chat.strip()},
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


def cmd_golf_weekly(args: argparse.Namespace) -> None:
    ref_day = date.fromisoformat(args.date) if args.date else datetime.now(TZ).date()
    body = build_golf_weekly_body(ref_day)
    if args.dry_run:
        print(
            json.dumps(
                {
                    "dry_run": True,
                    "chat": args.chat,
                    "first_item": args.first_item,
                    "body": body,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    res = _http_json(
        "POST",
        "/jielong",
        {
            "chat": args.chat.strip(),
            "body": body,
            "first_item": args.first_item.strip() or "小凤",
            "created_by": "cron:golf-weekly",
        },
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))



FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")
PLUS_CHARS = "+＋➕"


def count_jielong_clients(raw_text: str) -> dict:
    """Count participating clients from a WeChat #接龙 text block."""
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n").translate(FULLWIDTH_DIGITS)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    # Strip optional quote wrapper header/footer if the whole wrapper was passed
    if lines and lines[0].startswith("#接龙"):
        pass

    topic = ""
    limit_num = None
    seen_header = False
    for ln in lines:
        if re.match(r"^\d+\s*[\.、．]", ln):
            break
        if "#接龙" in ln:
            seen_header = True
            rest = ln.split("#接龙", 1)[1].strip()
            if rest and not topic:
                topic = rest
            continue
        if ln == "）" or ln.endswith("的接龙：") or "（引用" in ln:
            continue
        if not topic:
            topic = ln
    m_lim = re.search(r"限\s*(\d+)\s*人", text)
    if m_lim:
        limit_num = int(m_lim.group(1))

    items = []
    ignored = []
    total_clients = 0

    for ln in lines:
        m_entry = re.match(r"^(\d+)\s*[\.、．]\s*(.+?)\s*$", ln)
        if not m_entry:
            continue
        idx = int(m_entry.group(1))
        entry = m_entry.group(2).strip()

        # Find all "<prefix_num?> <plus> <clients>" occurrences; use the last match on the line
        matches = list(re.finditer(r"(?:\d+\s*)?[+＋➕]\s*(\d+)", entry))
        if matches:
            clients = int(matches[-1].group(1))
            total_clients += clients
            items.append({"index": idx, "entry": entry, "clients": clients})
        elif any(ch in entry for ch in PLUS_CHARS):
            ignored.append({"index": idx, "entry": entry, "reason": "加号后无数字"})
        else:
            ignored.append({"index": idx, "entry": entry, "reason": "未填写+客户数"})

    return {
        "ok": True,
        "topic": topic,
        "limit": limit_num,
        "total_clients": total_clients,
        "counted_entries": len(items),
        "ignored_entries": len(ignored),
        "items": items,
        "ignored": ignored,
    }


def cmd_count(args: argparse.Namespace) -> None:
    if args.text_file:
        if args.text_file == "-":
            raw = sys.stdin.read()
        else:
            raw = Path(args.text_file).read_text(encoding="utf-8")
    elif args.text:
        raw = args.text
    elif not sys.stdin.isatty():
        raw = sys.stdin.read()
    else:
        raise SystemExit("Error: pass --text, --text-file, or stdin")
    if not raw.strip():
        raise SystemExit("Error: input text is empty")
    print(json.dumps(count_jielong_clients(raw), ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="Create/schedule native WeChat #接龙 cards")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_send = sub.add_parser("send", help="Send a native #接龙 card immediately")
    p_send.add_argument("--chat", required=True, help="Exact WeChat group/chat name")
    p_send.add_argument("--body", default="", help="Solitaire body text (without #接龙 header or 1. item)")
    p_send.add_argument("--body-file", default="", help="Read solitaire body from UTF-8 file")
    p_send.add_argument("--first-item", default="小凤", help="First item text (default: 小凤)")
    p_send.add_argument("--created-by", default="", help="Requester display name")
    p_send.set_defaults(func=cmd_send)

    p_sch = sub.add_parser("schedule", help="Schedule a native #接龙 card at Asia/Shanghai time")
    p_sch.add_argument("--chat", required=True, help="Exact WeChat group/chat name")
    p_sch.add_argument("--at", required=True, help="Trigger time e.g. '2026-12-07 12:00'")
    p_sch.add_argument("--body", default="", help="Solitaire body text")
    p_sch.add_argument("--body-file", default="", help="Read solitaire body from UTF-8 file")
    p_sch.add_argument("--first-item", default="小凤", help="First item text (default: 小凤)")
    p_sch.add_argument("--created-by", default="", help="Requester display name")
    p_sch.set_defaults(func=cmd_schedule)

    p_ls = sub.add_parser("list", help="List scheduled/recent #接龙 jobs")
    p_ls.add_argument("--chat", default="", help="Filter by exact chat name")
    p_ls.add_argument("--all", action="store_true", help="Include sent/failed/cancelled jobs")
    p_ls.set_defaults(func=cmd_list)

    p_cn = sub.add_parser("cancel", help="Cancel pending #接龙 job(s)")
    p_cn.add_argument("--id", default="", help="Job ID (e.g. jl-xxxxxxxx)")
    p_cn.add_argument("--chat", default="", help="Cancel all pending jobs in this chat")
    p_cn.set_defaults(func=cmd_cancel)

    p_golf = sub.add_parser("golf-weekly", help="Send weekly Monday-Sunday solitaire to 高尔夫培训")
    p_golf.add_argument("--chat", default="高尔夫培训", help="Target group name")
    p_golf.add_argument("--first-item", default="小凤", help="First item text")
    p_golf.add_argument("--date", default="", help="Override reference YYYY-MM-DD (default: today Asia/Shanghai)")
    p_golf.add_argument("--dry-run", action="store_true", help="Preview payload without sending")
    p_golf.set_defaults(func=cmd_golf_weekly)

    p_cnt = sub.add_parser("count", help="Count participating clients from a #接龙 text")
    p_cnt.add_argument("--text", default="", help="Solitaire text string")
    p_cnt.add_argument("--text-file", default="", help="UTF-8 file containing solitaire text (or '-' for stdin)")
    p_cnt.set_defaults(func=cmd_count)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
