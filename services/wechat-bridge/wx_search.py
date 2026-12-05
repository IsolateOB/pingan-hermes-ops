#!/usr/bin/env python3
"""
Read-only CLI for querying the indexed Docker WeChat chat history (groups + DMs, SQLite FTS5 trigram).

Examples:
  python3 /home/ubuntu/services/wechat-bridge/wx_search.py chats
  python3 /home/ubuntu/services/wechat-bridge/wx_search.py recent "高尔夫" --limit 30
  python3 /home/ubuntu/services/wechat-bridge/wx_search.py recent --all --hours 24 --limit 80
  python3 /home/ubuntu/services/wechat-bridge/wx_search.py search "高尔夫" --limit 20
  python3 /home/ubuntu/services/wechat-bridge/wx_search.py search "条款" --chat "花天月地"
  python3 /home/ubuntu/services/wechat-bridge/wx_search.py stats --hours 24
"""

import argparse
import json
import re
import sqlite3
import time
from datetime import datetime
from pathlib import Path

DB_PATH = Path("/home/ubuntu/services/wechat-bridge/wechat_history.sqlite")


def fmt_ts(ts: int) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def get_con() -> sqlite3.Connection:
    if not DB_PATH.exists():
        raise SystemExit(f"History index not found: {DB_PATH}")
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=10)
    con.row_factory = sqlite3.Row
    return con


def _build_scope_clauses(args: argparse.Namespace, alias: str = "") -> tuple[list[str], list]:
    p = f"{alias}." if alias else ""
    clauses: list[str] = []
    params: list = []
    if getattr(args, "groups_only", False):
        clauses.append(f"{p}is_group = 1")
    elif getattr(args, "dm_only", False):
        clauses.append(f"{p}is_group = 0")
    chat = getattr(args, "chat", "")
    if chat and not getattr(args, "all", False):
        clauses.append(f"({p}chat_name LIKE ? OR {p}chat_username = ?)")
        params.extend([f"%{chat}%", chat])
    sender = getattr(args, "sender", "")
    if sender:
        clauses.append(f"{p}sender_name LIKE ?")
        params.append(f"%{sender}%")
    hours = getattr(args, "hours", 0)
    if hours:
        cutoff = int(time.time() - hours * 3600)
        clauses.append(f"{p}create_time >= ?")
        params.append(cutoff)
    return clauses, params


def _format_rows(rows: list[sqlite3.Row]) -> list[dict]:
    return [
        {
            "time": fmt_ts(int(r["create_time"] or 0)),
            "chat": r["chat_name"],
            "is_group": bool(r["is_group"]),
            "sender": r["sender_name"],
            "kind": r["kind"],
            "text": r["text"],
            **({"file": r["file_name"]} if r["file_name"] else {}),
        }
        for r in rows
    ]


def cmd_chats(_args: argparse.Namespace) -> None:
    con = get_con()
    try:
        rows = con.execute(
            """
            SELECT
                c.chat_username,
                c.chat_name,
                c.is_group,
                COUNT(m.id) AS msg_count,
                MAX(m.create_time) AS latest_time
            FROM chats c
            LEFT JOIN messages m ON m.chat_username = c.chat_username
            GROUP BY c.chat_username
            ORDER BY latest_time DESC
            """
        ).fetchall()
        out = [
            {
                "chat_name": r["chat_name"],
                "chat_username": r["chat_username"],
                "is_group": bool(r["is_group"]),
                "msg_count": int(r["msg_count"] or 0),
                "latest_time": fmt_ts(int(r["latest_time"] or 0)),
            }
            for r in rows
        ]
        print(json.dumps(out, ensure_ascii=False, indent=2))
    finally:
        con.close()


def cmd_recent(args: argparse.Namespace) -> None:
    con = get_con()
    try:
        clauses, params = _build_scope_clauses(args)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"""
            SELECT chat_name, is_group, sender_name, create_time, kind, text, file_name
            FROM messages
            {where}
            ORDER BY create_time DESC, local_id DESC
            LIMIT ?
        """
        params.append(args.limit)
        rows = list(reversed(con.execute(sql, params).fetchall()))
        print(json.dumps(_format_rows(rows), ensure_ascii=False, indent=2))
    finally:
        con.close()


def cmd_search(args: argparse.Namespace) -> None:
    con = get_con()
    try:
        terms = [t for t in re.split(r"\s+", args.query.strip()) if t]
        extra_clauses, extra_params = _build_scope_clauses(args, alias="m")

        rows = []
        fts_terms = [t for t in terms if len(t) >= 3]
        short_terms = [t for t in terms if len(t) < 3]

        if fts_terms:
            expr = " AND ".join('"' + t.replace('"', '""') + '"' for t in fts_terms)
            clauses = ["messages_fts MATCH ?"] + extra_clauses
            params: list = [expr] + extra_params
            for st in short_terms:
                clauses.append("(m.text LIKE ? OR m.chat_name LIKE ? OR m.sender_name LIKE ?)")
                params.extend([f"%{st}%", f"%{st}%", f"%{st}%"])
            sql = f"""
                SELECT m.chat_name, m.is_group, m.sender_name, m.create_time, m.kind, m.text, m.file_name
                FROM messages_fts
                JOIN messages m ON m.id = messages_fts.rowid
                WHERE {' AND '.join(clauses)}
                ORDER BY m.create_time DESC, m.local_id DESC
                LIMIT ?
            """
            params.append(args.limit)
            rows = con.execute(sql, params).fetchall()

        if not rows:
            clauses = list(extra_clauses)
            params = list(extra_params)
            for t in terms:
                clauses.append("(m.text LIKE ? OR m.chat_name LIKE ? OR m.sender_name LIKE ?)")
                params.extend([f"%{t}%", f"%{t}%", f"%{t}%"])
            where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            sql = f"""
                SELECT m.chat_name, m.is_group, m.sender_name, m.create_time, m.kind, m.text, m.file_name
                FROM messages m
                {where}
                ORDER BY m.create_time DESC, m.local_id DESC
                LIMIT ?
            """
            params.append(args.limit)
            rows = con.execute(sql, params).fetchall()

        print(json.dumps(_format_rows(rows), ensure_ascii=False, indent=2))
    finally:
        con.close()


def cmd_stats(args: argparse.Namespace) -> None:
    con = get_con()
    try:
        cutoff = int(time.time() - args.hours * 3600) if args.hours else 0
        rows = con.execute(
            """
            SELECT
                chat_name,
                is_group,
                COUNT(*) AS msg_count,
                COUNT(DISTINCT sender_name) AS active_senders,
                MAX(create_time) AS latest_time
            FROM messages
            WHERE create_time >= ?
            GROUP BY chat_username
            ORDER BY msg_count DESC
            """,
            (cutoff,),
        ).fetchall()
        out = {
            "window_hours": args.hours,
            "chats": [
                {
                    "chat": r["chat_name"],
                    "is_group": bool(r["is_group"]),
                    "msg_count": int(r["msg_count"]),
                    "active_senders": int(r["active_senders"]),
                    "latest_time": fmt_ts(int(r["latest_time"] or 0)),
                }
                for r in rows
            ],
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
    finally:
        con.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Search indexed Docker WeChat chat history (FTS5)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("chats", help="List all indexed chats (groups + DMs)")

    p_rec = sub.add_parser("recent", help="Read recent messages from a chat or all chats")
    p_rec.add_argument("chat", nargs="?", default="", help="Chat name substring or username")
    p_rec.add_argument("--all", action="store_true", help="Include all indexed chats")
    p_rec.add_argument("--groups-only", action="store_true", help="Only group chats")
    p_rec.add_argument("--dm-only", action="store_true", help="Only direct messages")
    p_rec.add_argument("--sender", default="", help="Filter by sender name")
    p_rec.add_argument("--hours", type=float, default=0, help="Only messages within last N hours")
    p_rec.add_argument("--limit", type=int, default=40, help="Max messages to return")

    p_sea = sub.add_parser("search", help="Full-text search across indexed chats")
    p_sea.add_argument("query", help="Search keywords (space-separated AND)")
    p_sea.add_argument("--chat", default="", help="Filter by chat name substring")
    p_sea.add_argument("--groups-only", action="store_true", help="Only group chats")
    p_sea.add_argument("--dm-only", action="store_true", help="Only direct messages")
    p_sea.add_argument("--sender", default="", help="Filter by sender name")
    p_sea.add_argument("--hours", type=float, default=0, help="Only messages within last N hours")
    p_sea.add_argument("--limit", type=int, default=30, help="Max results")

    p_st = sub.add_parser("stats", help="Activity summary by chat")
    p_st.add_argument("--hours", type=float, default=24, help="Window in hours (0 = all time)")

    args = parser.parse_args()
    if args.cmd == "chats":
        cmd_chats(args)
    elif args.cmd == "recent":
        cmd_recent(args)
    elif args.cmd == "search":
        cmd_search(args)
    elif args.cmd == "stats":
        cmd_stats(args)


if __name__ == "__main__":
    main()
