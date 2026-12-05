#!/usr/bin/env python3
"""
Incremental SQLite FTS5 (trigram) index for Docker WeChat chat history (groups + DMs).
Reads decrypted WCDB snapshots via WCDBReader and incrementally indexes new rows
into /home/ubuntu/services/wechat-bridge/wechat_history.sqlite.
"""

import hashlib
import logging
import sqlite3
import threading
import time
from pathlib import Path

from wcdb_reader import WCDBReader, _decode_content, _parse_message_text

log = logging.getLogger("wechat-bridge")

HISTORY_DB_PATH = Path("/home/ubuntu/services/wechat-bridge/wechat_history.sqlite")


class WeChatHistoryIndex:
    """Maintains an incremental SQLite FTS5 trigram index over Docker WeChat messages."""

    def __init__(self, db_path: Path = HISTORY_DB_PATH):
        self.db_path = db_path
        self.lock = threading.Lock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self, read_only: bool = False) -> sqlite3.Connection:
        if read_only:
            con = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=15)
        else:
            con = sqlite3.connect(str(self.db_path), timeout=15)
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA synchronous=NORMAL")
        con.row_factory = sqlite3.Row
        return con

    def _init_schema(self) -> None:
        with self.lock:
            con = self._connect()
            try:
                con.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS chats (
                        chat_username TEXT PRIMARY KEY,
                        chat_name TEXT NOT NULL,
                        is_group INTEGER NOT NULL,
                        last_local_id INTEGER NOT NULL DEFAULT 0,
                        last_create_time INTEGER NOT NULL DEFAULT 0,
                        updated_at REAL NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        chat_username TEXT NOT NULL,
                        chat_name TEXT NOT NULL,
                        is_group INTEGER NOT NULL,
                        local_id INTEGER NOT NULL,
                        create_time INTEGER NOT NULL,
                        sender_wxid TEXT NOT NULL,
                        sender_name TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        text TEXT NOT NULL,
                        file_name TEXT,
                        UNIQUE(chat_username, local_id)
                    );

                    CREATE INDEX IF NOT EXISTS idx_messages_chat_time
                        ON messages(chat_username, create_time DESC, local_id DESC);
                    CREATE INDEX IF NOT EXISTS idx_messages_time
                        ON messages(create_time DESC);
                    CREATE INDEX IF NOT EXISTS idx_messages_sender
                        ON messages(sender_name);

                    CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
                        chat_name,
                        sender_name,
                        text,
                        content='messages',
                        content_rowid='id',
                        tokenize='trigram'
                    );

                    CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
                        INSERT INTO messages_fts(rowid, chat_name, sender_name, text)
                        VALUES (new.id, new.chat_name, new.sender_name, new.text);
                    END;

                    CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
                        INSERT INTO messages_fts(messages_fts, rowid, chat_name, sender_name, text)
                        VALUES ('delete', old.id, old.chat_name, old.sender_name, old.text);
                    END;

                    CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE ON messages BEGIN
                        INSERT INTO messages_fts(messages_fts, rowid, chat_name, sender_name, text)
                        VALUES ('delete', old.id, old.chat_name, old.sender_name, old.text);
                        INSERT INTO messages_fts(rowid, chat_name, sender_name, text)
                        VALUES (new.id, new.chat_name, new.sender_name, new.text);
                    END;
                    """
                )
                con.commit()
            finally:
                con.close()

    def _get_message_db_rels(self, wcdb: WCDBReader) -> list[str]:
        msg_dir = wcdb.db_dir / "message"
        if not msg_dir.exists():
            return []
        rels = []
        for p in sorted(msg_dir.glob("message_*.db")):
            stem = p.stem
            if stem.startswith("message_") and stem[len("message_") :].isdigit():
                rels.append(f"message/{p.name}")
        return rels or ["message/message_0.db"]

    def sync_incremental(
        self,
        wcdb: WCDBReader,
        include_dm: bool = True,
        exclude_chats: list[str] | None = None,
        system_usernames: set[str] | None = None,
    ) -> dict:
        """Incrementally index all new messages from WeChat WCDB into wechat_history.sqlite."""
        exclude_chats = exclude_chats or []
        system_usernames = system_usernames or set()

        sessions = wcdb.list_sessions()
        contacts = wcdb.load_contacts()
        msg_rels = self._get_message_db_rels(wcdb)

        dec_msg_paths = []
        for rel in msg_rels:
            dp = wcdb._ensure_decrypted(rel)
            if dp:
                dec_msg_paths.append(dp)
        if not dec_msg_paths:
            return {"chats_synced": 0, "messages_added": 0}

        target_chats = []
        for s in sessions:
            u = s["username"]
            name = s["name"]
            is_group = bool(s["is_group"])
            if not include_dm and not is_group:
                continue
            if u != "filehelper" and name != "文件传输助手":
                if u in system_usernames or u.startswith("gh_"):
                    continue
                if any(kw and (kw == name or kw in name) for kw in exclude_chats):
                    continue
            target_chats.append((u, name, is_group))

        total_added = 0
        chats_touched = 0

        with self.lock:
            con = self._connect()
            try:
                existing_cursors = {
                    row["chat_username"]: (
                        int(row["last_local_id"]),
                        int(row["last_create_time"]),
                    )
                    for row in con.execute(
                        "SELECT chat_username, last_local_id, last_create_time FROM chats"
                    )
                }

                shard_cons = []
                for dp in dec_msg_paths:
                    sc = sqlite3.connect(f"file:{dp}?mode=ro", uri=True)
                    tbls = {
                        r[0]
                        for r in sc.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%'"
                        )
                    }
                    id2name = {
                        r[0]: r[1] for r in sc.execute("SELECT rowid, user_name FROM Name2Id")
                    }
                    shard_cons.append((sc, tbls, id2name))

                try:
                    for u, name, is_group in target_chats:
                        tbl = "Msg_" + hashlib.md5(u.encode("utf-8")).hexdigest()
                        last_lid, max_ctime = existing_cursors.get(u, (0, 0))
                        max_lid = last_lid
                        batch = []

                        for sc, tbls, id2name in shard_cons:
                            if tbl not in tbls:
                                continue
                            sql = (
                                f'SELECT local_id, local_type, real_sender_id, create_time, '
                                f'WCDB_CT_message_content, message_content '
                                f'FROM "{tbl}" WHERE local_id > ? ORDER BY local_id ASC'
                            )
                            for lid, ltype, rsid, ctime, ct, content in sc.execute(sql, (last_lid,)):
                                lid = int(lid)
                                ctime = int(ctime or 0)
                                raw_text = _decode_content(content, int(ct or 0))
                                sender_wxid = id2name.get(rsid, "")
                                if not sender_wxid and is_group and ":\n" in raw_text:
                                    cand = raw_text.split(":\n", 1)[0].strip()
                                    if len(cand) <= 64:
                                        sender_wxid = cand
                                if is_group:
                                    sender_name = contacts.get(sender_wxid, sender_wxid or "未知")
                                else:
                                    default_dm = (
                                        "小凤"
                                        if (sender_wxid and sender_wxid == wcdb.self_wxid)
                                        else (sender_wxid or name)
                                    )
                                    sender_name = contacts.get(sender_wxid, default_dm)

                                text, file_name, kind, _media = _parse_message_text(
                                    int(ltype or 0), raw_text, is_group
                                )
                                batch.append(
                                    (
                                        u,
                                        name,
                                        1 if is_group else 0,
                                        lid,
                                        ctime,
                                        sender_wxid,
                                        sender_name,
                                        kind,
                                        text,
                                        file_name,
                                    )
                                )
                                if lid > max_lid:
                                    max_lid = lid
                                if ctime > max_ctime:
                                    max_ctime = ctime

                        if batch:
                            con.executemany(
                                """
                                INSERT OR IGNORE INTO messages(
                                    chat_username, chat_name, is_group, local_id, create_time,
                                    sender_wxid, sender_name, kind, text, file_name
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                batch,
                            )
                            total_added += len(batch)
                            chats_touched += 1

                        con.execute(
                            """
                            INSERT INTO chats(chat_username, chat_name, is_group, last_local_id, last_create_time, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?)
                            ON CONFLICT(chat_username) DO UPDATE SET
                                chat_name=excluded.chat_name,
                                last_local_id=MAX(chats.last_local_id, excluded.last_local_id),
                                last_create_time=MAX(chats.last_create_time, excluded.last_create_time),
                                updated_at=excluded.updated_at
                            """,
                            (u, name, 1 if is_group else 0, max_lid, max_ctime, time.time()),
                        )

                    con.commit()
                finally:
                    for sc, _, _ in shard_cons:
                        sc.close()
            finally:
                con.close()

        return {"chats_synced": chats_touched, "messages_added": total_added}
