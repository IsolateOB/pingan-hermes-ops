#!/usr/bin/env python3
"""
WeChat-Selkies <-> Hermes Bridge Daemon (v2: Read-Write Split)
- Trigger: WAL doorbell on WeChat message_0.db-wal / session.db-wal (+ fallback poll)
- Read: Local WCDB SQLCipher 4 + WAL + zstd read-only reader (exact senders, files, quotes, @mentions; zero GUI focus stealing)
- Write: Pelorus AT-SPI queue on 127.0.0.1:13000/api/pelorus/tool (text + file sending)
- Brain: Hermes CLI per-chat persistent sessions (--continue <id> --create-if-missing)
- Proactive API: Local HTTP server on 127.0.0.1:18790 (/status, /send)
"""

import base64
import hashlib
import http.server
import io
import json
import logging
import os
import queue
import random
import re
import shutil
import socketserver
import sqlite3
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw
from history_index import WeChatHistoryIndex
from wcdb_reader import WCDBReader

BASE_DIR = Path("/home/ubuntu/services/wechat-bridge")
CONFIG_PATH = BASE_DIR / "config.json"
KEYS_PATH = BASE_DIR / "wcdb_keys.json"
STATE_DB = BASE_DIR / "state.db"
INBOX_HOST = Path("/home/ubuntu/services/wechat-selkies/config/inbox")
OUTBOX_HOST = Path("/home/ubuntu/services/wechat-selkies/config/outbox")
OUTBOX_CONTAINER = "/config/outbox"
RETENTION_DAYS = 7

SYSTEM_USERNAMES = {
    "weixin",
    "newsapp",
    "fmessage",
    "qqmail",
    "floatbottle",
    "medianote",
    "tmessage",
    "qmessage",
    "qqsync",
    "lbsapp",
    "shakeapp",
    "readerapp",
    "blogapp",
    "facebookapp",
    "masssendapp",
    "feedsapp",
    "voipapp",
    "officialaccounts",
    "notification_messages",
    "mphelper",
    "brandsessionholder",
    "brandservicesessionholder",
    "weixinguanhaozhushou",
    "chatroom_session_box",
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("wechat-bridge")


def human_sleep(base: float, jitter_ratio: float = 0.35, min_sec: float = 0.08) -> float:
    """Sleep for a randomized duration around `base` to avoid metronomic UI intervals."""
    low = max(min_sec, base * (1.0 - jitter_ratio))
    high = max(low, base * (1.0 + jitter_ratio))
    dur = random.uniform(low, high)
    time.sleep(dur)
    return dur


def jitter_point(x: int, y: int, radius: int = 4) -> list[int]:
    """Offset a click coordinate slightly within ±radius px to avoid identical pixel hits."""
    if radius <= 0:
        return [x, y]
    return [x + random.randint(-radius, radius), y + random.randint(-radius, radius)]


def load_config() -> dict:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def get_pelorus_auth(container_name: str) -> str:
    env_file = Path("/home/ubuntu/services/wechat-selkies/.env")
    user = "wechat"
    pwd = ""
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k in ("WECHAT_WEB_PASSWORD", "PASSWORD", "PASSWD"):
                pwd = v
            elif k in ("CUSTOM_USER", "WECHAT_WEB_USER"):
                user = v
    if not pwd:
        out = subprocess.check_output(["docker", "inspect", container_name], timeout=10)
        info = json.loads(out)[0]
        env = dict(e.split("=", 1) for e in info["Config"]["Env"] if "=" in e)
        user = env.get("CUSTOM_USER") or env.get("USER") or "wechat"
        pwd = env.get("PASSWORD") or env.get("PASSWD") or ""
    return base64.b64encode(f"{user}:{pwd}".encode()).decode()


class PelorusClient:
    def __init__(self, base_url: str, auth_b64: str):
        self.base_url = base_url.rstrip("/")
        self.auth_b64 = auth_b64

    def call(self, name: str, arguments: dict, timeout: int = 15) -> dict:
        payload = json.dumps({"name": name, "arguments": arguments}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/tool",
            data=payload,
            headers={
                "Authorization": f"Basic {self.auth_b64}",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def find_main_wechat_window(self) -> tuple[int | None, str, bool]:
        res = self.call("look", {})
        text = res.get("text", "")
        best_main = None
        best_area = 0
        best_max = False
        login_win = None
        for line in text.splitlines():
            m = re.match(
                r'#(\d+)\s+"([^"]+)"\s+\(wechat\).*?size\s+(\d+)x(\d+)', line
            )
            if not m:
                continue
            wid, title, w, h = int(m.group(1)), m.group(2), int(m.group(3)), int(m.group(4))
            if title in ("WeChat", "微信"):
                if w >= 500 and h >= 400 and w * h > best_area:
                    best_main = wid
                    best_area = w * h
                    best_max = (w >= 1800 and h >= 950)
                elif w <= 350 and h <= 450:
                    login_win = wid
        if best_main is not None:
            return best_main, "main", best_max
        if login_win is not None:
            return login_win, "login", False
        return None, "none", False


class StateStore:
    def __init__(self, db_path: Path):
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.lock = threading.Lock()
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS db_cursor (
                chat_username TEXT PRIMARY KEY,
                last_local_id INTEGER NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS scheduled_jielong (
                id TEXT PRIMARY KEY,
                chat TEXT NOT NULL,
                body TEXT NOT NULL,
                first_item TEXT NOT NULL DEFAULT '小凤',
                run_at REAL NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_by TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,
                executed_at REAL,
                error TEXT
            )
            """
        )
        self.conn.commit()

    def get_last_id(self, chat_username: str) -> int | None:
        with self.lock:
            row = self.conn.execute(
                "SELECT last_local_id FROM db_cursor WHERE chat_username = ?",
                (chat_username,),
            ).fetchone()
            return int(row[0]) if row else None

    def set_last_id(self, chat_username: str, local_id: int):
        with self.lock:
            self.conn.execute(
                "INSERT INTO db_cursor(chat_username, last_local_id, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(chat_username) DO UPDATE SET last_local_id=excluded.last_local_id, updated_at=excluded.updated_at",
                (chat_username, int(local_id), time.time()),
            )
            self.conn.commit()

    def add_jielong(
        self,
        job_id: str,
        chat: str,
        body: str,
        first_item: str,
        run_at: float,
        status: str = "pending",
        created_by: str = "",
    ) -> dict:
        now = time.time()
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO scheduled_jielong(id, chat, body, first_item, run_at, status, created_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (job_id, chat, body, first_item, float(run_at), status, created_by, now),
            )
            self.conn.commit()
        return {
            "id": job_id,
            "chat": chat,
            "first_item": first_item,
            "run_at": float(run_at),
            "status": status,
            "created_by": created_by,
        }

    def claim_due_jielongs(self, now_ts: float) -> list[dict]:
        with self.lock:
            self.conn.row_factory = sqlite3.Row
            rows = self.conn.execute(
                """
                SELECT id, chat, body, first_item, run_at, created_by
                FROM scheduled_jielong
                WHERE status = 'pending' AND run_at <= ?
                ORDER BY run_at ASC
                """,
                (float(now_ts),),
            ).fetchall()
            claimed = [dict(r) for r in rows]
            if claimed:
                ids = [c["id"] for c in claimed]
                placeholders = ",".join("?" for _ in ids)
                self.conn.execute(
                    f"UPDATE scheduled_jielong SET status = 'queued' WHERE id IN ({placeholders})",
                    ids,
                )
                self.conn.commit()
            self.conn.row_factory = None
            return claimed

    def mark_jielong(self, job_id: str, status: str, error: str | None = None) -> None:
        if not job_id:
            return
        with self.lock:
            self.conn.execute(
                "UPDATE scheduled_jielong SET status = ?, executed_at = ?, error = ? WHERE id = ?",
                (status, time.time(), error, job_id),
            )
            self.conn.commit()

    def list_jielongs(
        self, chat: str = "", include_done: bool = False, limit: int = 30
    ) -> list[dict]:
        with self.lock:
            self.conn.row_factory = sqlite3.Row
            clauses = []
            params = []
            if not include_done:
                clauses.append("status IN ('pending', 'queued')")
            if chat:
                clauses.append("chat = ?")
                params.append(chat)
            where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            params.append(int(limit))
            rows = self.conn.execute(
                f"""
                SELECT id, chat, body, first_item, run_at, status, created_by, created_at, executed_at, error
                FROM scheduled_jielong
                {where}
                ORDER BY run_at ASC
                LIMIT ?
                """,
                params,
            ).fetchall()
            self.conn.row_factory = None
            return [dict(r) for r in rows]

    def cancel_jielong(self, job_id: str = "", chat: str = "") -> int:
        with self.lock:
            if job_id:
                cur = self.conn.execute(
                    "UPDATE scheduled_jielong SET status = 'cancelled', executed_at = ? WHERE id = ? AND status IN ('pending', 'queued')",
                    (time.time(), job_id),
                )
            elif chat:
                cur = self.conn.execute(
                    "UPDATE scheduled_jielong SET status = 'cancelled', executed_at = ? WHERE chat = ? AND status IN ('pending', 'queued')",
                    (time.time(), chat),
                )
            else:
                return 0
            self.conn.commit()
            return int(cur.rowcount)


def parse_session_list(tree_text: str) -> list[dict]:
    sessions = []
    in_sessions = False
    for line in tree_text.splitlines():
        if re.match(r'^list\s+"会话"', line.strip()):
            in_sessions = True
            continue
        if in_sessions:
            if not line.startswith("  "):
                break
            m = re.match(r'^\s+\[(e\d+)\]\s+list item\s+"(.*)"(?:\s+\[.*\])?$', line)
            if not m:
                continue
            ref, raw = m.group(1), m.group(2)
            sessions.append({"ref": ref, "raw": raw})
    return sessions


def parse_open_chat(tree_text: str) -> dict:
    header = ""
    input_ref = None
    search_ref = None
    for line in tree_text.splitlines():
        s = line.strip()
        if s.startswith('label "') and not header:
            m = re.match(r'^label\s+"(.*)"', s)
            if m:
                header = m.group(1)
        m_search = re.match(r'^\[(e\d+)\]\s+text\s+"搜索"', s)
        if m_search:
            search_ref = m_search.group(1)
        elif re.match(r'^\[(e\d+)\]\s+text\s+"', s):
            m_in = re.match(r'^\[(e\d+)\]\s+text\s+"(.*)"', s)
            if m_in and m_in.group(1) != search_ref:
                input_ref = m_in.group(1)
    return {
        "header": header,
        "input_ref": input_ref,
        "search_ref": search_ref,
    }


def select_visual_attachment(
    recent: list[dict],
    new_msgs: list[dict],
    decrypted_img_entries: list[tuple[dict, str]],
    quoted_img_entries: list[tuple[dict, str]],
    sticker_entries: list[tuple[dict, str]],
    quoted_sticker_entries: list[tuple[dict, str]],
) -> tuple[str | None, str | None]:
    """Attach an image/sticker only when directly sent or explicitly quoted in new_msgs."""
    new_ids = {m["local_id"] for m in new_msgs}

    quoted_new_imgs = [hd for m, hd in quoted_img_entries if m["local_id"] in new_ids]
    if quoted_new_imgs:
        return "image", quoted_new_imgs[-1]

    direct_new_imgs = [
        hd
        for m, hd in decrypted_img_entries
        if m.get("kind") == "image" and m["local_id"] in new_ids
    ]
    if direct_new_imgs:
        return "image", direct_new_imgs[-1]

    quoted_new_stickers = [url for m, url in quoted_sticker_entries if m["local_id"] in new_ids]
    if quoted_new_stickers:
        return "sticker", quoted_new_stickers[-1]

    direct_new_stickers = [url for m, url in sticker_entries if m["local_id"] in new_ids]
    if direct_new_stickers:
        return "sticker", direct_new_stickers[-1]

    return None, None


def call_hermes(
    chat_username: str,
    chat_name: str,
    is_group: bool,
    prompt_text: str,
    cfg: dict,
    image_path: str | None = None,
) -> tuple[str, list[str]]:
    sid = "wx-" + hashlib.sha1(chat_username.encode("utf-8")).hexdigest()[:12]
    hermes_bin = cfg.get("hermes_bin", "/home/ubuntu/.local/bin/hermes")
    chat_kind = "微信群聊" if is_group else "微信私聊"
    vision_note = (
        f"本轮指定图片（对方引用或直接发送）：{image_path}\n"
        f"回答前必须先调用视觉工具查看上述图片路径的内容，并严格针对这张图片作答（不要忽略或误看聊天记录里的其他图片）。\n"
        if image_path
        else ""
    )
    full_prompt = (
        f"[来源：{chat_kind}「{chat_name}」]\n"
        f"请直接给出要回复给对方的中文内容：纯文本、自然口语化、像真人同事/小助理一样亲切简洁，适合微信阅读；禁止使用 Markdown 语法（不要用 **加粗**、#标题、代码块、表格等），不要输出系统提示、session_id、wxid、内部任务编号/预约编号（如 jl-xxxxxxxx）或机械回执腔调；群聊确认回复中尽量不要复读“押金”“扫码”“返现”“先到先得”等敏感营销词。\n"
        f"当前微信桥接已支持发送本地文件与图片（PDF、PNG、JPG、MD、TXT 等）。如需发送文件，请在回复中单独一行输出 MEDIA:/绝对路径（可多行，每行一个路径；桥接会自动通过微信把文件发给对方，不要说“没法发文件”）。\n"
        f"跨会话历史检索权限（仅限当前 Docker 版微信自身消息）：本账号为同事共享助手，已授权通过只读 CLI `python3 /home/ubuntu/services/wechat-bridge/wx_search.py` 查询当前 Docker 版微信内所有群聊与私聊的本地聊天索引（包括其他群聊、历史对话与跨群汇总；不涉及任何外部 profile）。常用命令：\n"
        f"- 列出已索引的所有群聊和私聊：python3 /home/ubuntu/services/wechat-bridge/wx_search.py chats\n"
        f"- 查看指定聊天或全部聊天近期消息：python3 /home/ubuntu/services/wechat-bridge/wx_search.py recent \"群名或昵称\" --limit 40（或 --all --hours 24）\n"
        f"- 全文搜索历史消息：python3 /home/ubuntu/services/wechat-bridge/wx_search.py search \"关键词\" --limit 20（可加 --chat/--sender/--hours/--groups-only/--dm-only）\n"
        f"- 统计各聊天活跃度：python3 /home/ubuntu/services/wechat-bridge/wx_search.py stats --hours 24\n"
        f"当对方询问其他群聊、私聊或更早历史消息时，请直接用 terminal 工具调用上述 wx_search.py 命令查证后再作答，不要说看不到别的群聊或私聊。\n"
        f"原生微信接龙规则：当群里任何人 @小凤 要求开启、定时开启、查看、取消微信 #接龙，或引用一条 #接龙 消息要求统计参加客户人数时，所有群成员均有权使用；请读取技能 wechat-jielong 并调用 `/home/ubuntu/.hermes/scripts/wechat-jielong.py` 处理（发起用 send/schedule，统计引用接龙必须用 count，严禁心算），不要以普通文本替代原生接龙。\n"
        f"灵笔自媒体内容协作规则：在微信群「凤鸣自媒体」中，当成员 @小凤 要求将上传的素材文件转为企业灵感、将群里图片存入企业图片库、查看选题/灵感、生成样稿、按个人人设单出文章（如“随便选个选题，发我一篇文章”）或执行内容分发时，请读取技能 lingbi-chat 并调用 `python3 /home/ubuntu/.hermes/skills/lingbi-chat/scripts/lingbi_cli.py` 处理；存图入企业图片库时，严禁只看最近10条上下文或直接上传压缩中图，必须先调用 `POST http://127.0.0.1:18790/images/fetch-originals` 拉全本批所有图片并触发下载未压缩真原图（*_h.dat），再把返回的原图路径批量传给 `lingbi_cli.py upload-images`；单人出稿必须结合发信人 `wxid` 走 `group-single-article` / `resolve-wechat` 检查绑定（若未绑定则按返回的 `available_personas` 提示其绑定，严禁硬猜别人的人设，也不要把 wxid 打印进回复）；内容分发时除同步分配至灵笔员工账号外，还需通过 `--export-dir` 或 `export-articles` 导出「人设名_标题.txt」纯文本文件，并在回复末尾逐行输出 MEDIA:/绝对路径 发到群里。\n"
        f"图片查看规则：最近聊天记录中的 [图片] 均已解密为本地图片。默认上下文可能只含近期消息，若群里连续发送了超过10张图片或需要保存/查看未压缩真原图（当标注“存在未下载真原图”时），请调用 `POST http://127.0.0.1:18790/images/fetch-originals`（JSON 传 `{{\"chat\":\"群名或昵称\"}}`）获取本批全部图片及真原图路径。除非对方专门引用了图片或本条消息本身就是图片，桥接不会自动将历史图片作为附件传入；只要对方的提问可能指向最近发过的图片（例如“这是真的吗”“帮我看看”“这个怎么算”“什么意思”等指代不明或紧跟在图片后的消息），请先主动调用视觉工具查看对应图片路径的内容后再作答，切勿忽略图片而只按更早的文字记录猜测。\n"
        f"{vision_note}\n"
        f"{prompt_text}"
    )
    cmd = [
        hermes_bin,
        "chat",
        "--query-file",
        "-",
        "--oneshot",
        "-Q",
        "--format",
        "stream-json",
        "--continue",
        sid,
        "--create-if-missing",
    ]
    log.info(
        "Invoking Hermes (session=%s, chat=%s, vision=%s)",
        sid,
        chat_name,
        bool(image_path),
    )
    proc = subprocess.run(
        cmd,
        input=full_prompt,
        text=True,
        capture_output=True,
        timeout=cfg.get("hermes_timeout_seconds", 180),
        env={**os.environ, "HOME": "/home/ubuntu"},
    )
    if proc.returncode != 0:
        log.error("Hermes error rc=%s stderr=%s", proc.returncode, proc.stderr[:400])
        return "", []

    result_text: str | None = None
    delta_parts: list[str] = []
    for line in proc.stdout.splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        ev_type = obj.get("type")
        if ev_type == "text" and obj.get("text"):
            delta_parts.append(str(obj["text"]))
        elif ev_type == "result":
            result_text = str(obj.get("text") or "")

    raw_reply = result_text if result_text is not None else "".join(delta_parts)
    out_lines = []
    media_paths = []
    for line in raw_reply.splitlines():
        if re.match(r"^Session\s+\S+\s+found\b", line):
            continue
        if re.match(r"^session_id:\s+\S+", line):
            continue
        m_media = re.match(r"^\s*MEDIA:(.+?)\s*$", line)
        if m_media:
            p = m_media.group(1).strip().strip("`").strip('"').strip("'")
            if p:
                media_paths.append(p)
            continue
        out_lines.append(line)
    return "\n".join(out_lines).strip(), media_paths


class WeChatBridge:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        auth = get_pelorus_auth(cfg.get("container_name", "wechat-selkies-wechat-1"))
        self.pelorus = PelorusClient(cfg["pelorus_url"], auth)
        self.wcdb = WCDBReader(KEYS_PATH)
        self.store = StateStore(STATE_DB)
        self.history_index = WeChatHistoryIndex()
        self.ui_lock = threading.Lock()
        self.send_queue: queue.Queue = queue.Queue()
        self.trigger_event = threading.Event()
        self.last_send_ts = 0.0
        self._last_login_warn_ts = 0.0
        self.status = {
            "state": "starting",
            "mode": "wcdb+pelorus",
            "last_check": 0,
            "handled": 0,
            "history_synced_total": 0,
        }
        self._seed_initial_cursors()
        self._sync_history(log_initial=True)

    def _sync_history(self, log_initial: bool = False):
        try:
            res = self.history_index.sync_incremental(
                self.wcdb,
                include_dm=bool(self.cfg.get("index_include_dm", True)),
                exclude_chats=self.cfg.get("exclude_chats", []),
                system_usernames=SYSTEM_USERNAMES,
            )
            added = int(res.get("messages_added", 0))
            self.status["history_synced_total"] += added
            if log_initial or added > 0:
                log.info(
                    "History FTS5 sync: chats=%d, messages_added=%d",
                    res.get("chats_synced", 0),
                    added,
                )
        except Exception as e:
            log.warning("History FTS5 sync failed: %s", e)

    def _seed_initial_cursors(self):
        """Seed db_cursor for any unseen chats so we never replay old history on startup."""
        try:
            for s in self.wcdb.list_sessions():
                u = s["username"]
                if self.store.get_last_id(u) is None:
                    msgs = self.wcdb.get_recent_messages(u, limit=1)
                    last_id = msgs[-1]["local_id"] if msgs else 0
                    self.store.set_last_id(u, last_id)
            log.info("WCDB cursors seeded (self_wxid=%s)", self.wcdb.self_wxid)
        except Exception as e:
            log.warning("Initial cursor seed failed: %s", e)

    def is_ignored_chat(self, username: str, name: str) -> bool:
        if username == "filehelper" or name == "文件传输助手":
            return False
        if username in SYSTEM_USERNAMES or username.startswith("gh_"):
            return True
        for kw in self.cfg.get("exclude_chats", []):
            if kw and (kw == name or kw in name):
                return True
        return False

    def stage_received_file(self, fname: str) -> str | None:
        watch_dir = Path(
            self.cfg.get(
                "wal_watch_dir",
                "/home/ubuntu/services/wechat-selkies/config/xwechat_files",
            )
        )
        INBOX_HOST.mkdir(parents=True, exist_ok=True)
        candidates = sorted(
            watch_dir.rglob(fname),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for c in candidates:
            if c.is_file() and "/msg/file/" in str(c):
                dst = INBOX_HOST / c.name
                if not dst.exists() or c.stat().st_mtime > dst.stat().st_mtime:
                    shutil.copy2(c, dst)
                return str(dst)
        return None

    def make_preview_thumbnail(self, hd_path: str, max_side: int = 768) -> tuple[str, tuple[int, int]]:
        """Create a compact preview thumbnail for token-efficient first pass while keeping the HD original on disk."""
        p = Path(hd_path)
        im = Image.open(p)
        orig_size = im.size
        if max(orig_size) <= max_side:
            return hd_path, orig_size
        thumb = im.convert("RGB")
        thumb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        thumb_path = p.with_name(f"thumb_{p.stem}.jpg")
        thumb.save(thumb_path, "JPEG", quality=75, optimize=True)
        return str(thumb_path), orig_size

    def build_sticker_storyboard(self, cdn_url: str) -> str | None:
        """Download original animated sticker (GIF/WebP) from cdnurl and render a 2x2 evenly-spaced keyframe grid."""
        try:
            raw = urllib.request.urlopen(cdn_url, timeout=10).read()
            im = Image.open(io.BytesIO(raw))
            n_frames = getattr(im, "n_frames", 1)
            INBOX_HOST.mkdir(parents=True, exist_ok=True)
            out = INBOX_HOST / f"sticker_{hashlib.md5(cdn_url.encode()).hexdigest()[:12]}.png"

            if n_frames <= 1:
                im.convert("RGB").save(out, "PNG")
                return str(out)

            # Sample 4 evenly-spaced frames (0%, 33%, 66%, 99%)
            idxs = [
                0,
                max(0, round((n_frames - 1) * 1 / 3)),
                max(0, round((n_frames - 1) * 2 / 3)),
                n_frames - 1,
            ]
            tile = 260
            pad = 8
            canvas = Image.new("RGB", (tile * 2 + pad * 3, tile * 2 + pad * 3), (245, 245, 245))
            draw = ImageDraw.Draw(canvas)
            positions = [
                (pad, pad),
                (tile + pad * 2, pad),
                (pad, tile + pad * 2),
                (tile + pad * 2, tile + pad * 2),
            ]
            for i, (fidx, (x, y)) in enumerate(zip(idxs, positions), start=1):
                im.seek(fidx)
                frame = im.convert("RGBA")
                bg = Image.new("RGB", frame.size, (255, 255, 255))
                bg.paste(frame, mask=frame.split()[3])
                bg.thumbnail((tile, tile), Image.Resampling.LANCZOS)
                ox = x + (tile - bg.width) // 2
                oy = y + (tile - bg.height) // 2
                canvas.paste(bg, (ox, oy))
                # Small frame badge in top-left corner of each tile
                draw.rectangle([x, y, x + 28, y + 20], fill=(30, 30, 30))
                draw.text((x + 8, y + 4), f"#{i}", fill=(255, 255, 255))
            canvas.save(out, "PNG")
            log.info("Built 2x2 sticker storyboard (%d total frames) -> %s", n_frames, out.name)
            return str(out)
        except Exception as e:
            log.warning("Failed to build sticker storyboard: %s", e)
            return None

    def capture_chat_screenshot(self) -> str | None:
        try:
            res = self.pelorus.call("screenshot", {})
            img_b64 = res.get("image")
            if not img_b64:
                return None
            out = Path(f"/tmp/wx_vision_{int(time.time() * 1000)}.png")
            out.write_bytes(base64.b64decode(img_b64))
            return str(out)
        except Exception as e:
            log.warning("Failed to capture vision screenshot: %s", e)
            return None

    def _acquire_send_slot(self, text_len: int = 0, is_reply: bool = False) -> None:
        """Enforce randomized cooldown gaps and human reply pacing before sending."""
        now = time.time()
        gap_min = float(self.cfg.get("min_send_interval_min", 4.0))
        gap_max = max(gap_min, float(self.cfg.get("min_send_interval_max", 8.0)))
        min_gap = random.uniform(gap_min, gap_max)
        elapsed = now - self.last_send_ts
        if self.last_send_ts > 0 and elapsed < min_gap:
            wait_sec = min_gap - elapsed
            log.info("Rate-limit cooldown: waiting %.2fs before next send", wait_sec)
            time.sleep(wait_sec)

        if is_reply:
            read_think_pause = min(random.uniform(1.2, 2.8) + min(text_len * 0.012, 2.0), 5.0)
            time.sleep(read_think_pause)

    def _record_send(self) -> None:
        self.last_send_ts = time.time()

    def clear_input_box(self, wid: int, input_ref: str | None = None):
        """Clear any stale draft from the active chat input box without pressing Enter."""
        if not input_ref:
            tree = self.pelorus.call("look", {"window": wid}).get("text", "")
            input_ref = parse_open_chat(tree)["input_ref"]
        if not input_ref:
            return
        try:
            self.pelorus.call("click", {"ref": input_ref})
            human_sleep(0.15)
            self.pelorus.call("key", {"keys": "ctrl+a"})
            human_sleep(0.10, min_sec=0.05)
            self.pelorus.call("key", {"keys": "BackSpace"})
            human_sleep(0.20)
        except Exception as e:
            log.warning("Failed to clear input box %s: %s", input_ref, e)

    def send_text_in_current_chat(
        self, wid: int, text: str, is_reply: bool = False, preserve_newlines: bool = False
    ) -> bool:
        clean_text = re.sub(r"\n{3,}", "\n\n", text).strip()
        if not clean_text:
            return False
        self._acquire_send_slot(len(clean_text), is_reply=is_reply)
        tree = self.pelorus.call("look", {"window": wid}).get("text", "")
        parsed = parse_open_chat(tree)
        if not parsed["input_ref"]:
            log.warning("No input box ref found in window %s", wid)
            return False
        self.clear_input_box(wid, parsed["input_ref"])
        tree2 = self.pelorus.call("look", {"window": wid}).get("text", "")
        input_ref = parse_open_chat(tree2)["input_ref"] or parsed["input_ref"]
        if preserve_newlines and "\n" in clean_text:
            lines = clean_text.split("\n")
            for idx, line in enumerate(lines):
                if idx == 0:
                    res = self.pelorus.call(
                        "type",
                        {"ref": input_ref, "text": line, "replace": True, "enter": False},
                        timeout=max(15, min(60, 15 + len(line) // 20)),
                    )
                    if res.get("failed", False):
                        return False
                else:
                    self.pelorus.call("key", {"keys": "shift+Return"})
                    human_sleep(0.09, min_sec=0.05)
                    if line:
                        res = self.pelorus.call(
                            "type",
                            {"text": line, "replace": False, "enter": False},
                            timeout=max(15, min(60, 15 + len(line) // 20)),
                        )
                        if res.get("failed", False):
                            return False
            human_sleep(0.65 + min(len(clean_text) * 0.01, 2.0), 0.3)
        else:
            single_block = clean_text.replace("\n", "  ")
            type_timeout = max(30, min(120, 15 + len(single_block) // 20))
            res = self.pelorus.call(
                "type",
                {"ref": input_ref, "text": single_block, "replace": True, "enter": False},
                timeout=type_timeout,
            )
            if res.get("failed", False):
                return False
            human_sleep(0.65 + min(len(single_block) * 0.015, 2.2), 0.3)
        self.pelorus.call("key", {"keys": "Return"})
        self._record_send()
        return True

    def _has_new_self_message(self, chat_username: str | None, before_id: int) -> bool:
        if not chat_username:
            return False
        recent = self.wcdb.get_recent_messages(chat_username, limit=3)
        return any(
            m["local_id"] > before_id
            and (m["is_self"] or (chat_username == "filehelper" and m["sender_wxid"] == self.wcdb.self_wxid))
            for m in recent
        )

    @staticmethod
    def _split_jielong_body(body: str) -> tuple[list[str], str | None]:
        raw_lines = body.replace("\r\n", "\n").replace("\r", "\n").splitlines()
        while raw_lines and not raw_lines[0].strip():
            raw_lines.pop(0)
        while raw_lines and not raw_lines[-1].strip():
            raw_lines.pop()
        if raw_lines and raw_lines[0].strip() == "#接龙":
            raw_lines.pop(0)
            while raw_lines and not raw_lines[0].strip():
                raw_lines.pop(0)
        # Preserve body verbatim (including any trailing '例 ...' line) inside the main solitaire box
        return raw_lines, None

    def _find_jielong_dialog(self) -> tuple[int, int, int, int, int] | None:
        top = self.pelorus.call("look", {}).get("text", "")
        for line in top.splitlines():
            m = re.match(
                r'#(\d+)\s+".*的接龙"\s+\(wechat\).*?at\s+(\d+),(\d+)\s+size\s+(\d+)x(\d+)',
                line,
            )
            if m:
                return tuple(map(int, m.groups()))
        return None

    def _close_stray_jielong_dialogs(self) -> None:
        for _ in range(3):
            dlg = self._find_jielong_dialog()
            if not dlg:
                break
            fwid = dlg[0]
            try:
                self.pelorus.call("look", {"window": fwid})
                human_sleep(0.20)
                self.pelorus.call("key", {"keys": "Escape"})
                human_sleep(0.40)
            except Exception as e:
                log.warning("Failed to close stray jielong dialog #%s: %s", fwid, e)
                break

    def send_jielong_in_current_chat(
        self,
        wid: int,
        body: str,
        first_item: str = "小凤",
        chat_username: str | None = None,
    ) -> tuple[bool, str]:
        main_lines, example_text = self._split_jielong_body(body)
        if not main_lines:
            return False, "empty jielong body"
        self._acquire_send_slot(len(body), is_reply=False)

        before_id = 0
        if chat_username:
            recent = self.wcdb.get_recent_messages(chat_username, limit=1)
            before_id = recent[-1]["local_id"] if recent else 0

        tree = self.pelorus.call("look", {"window": wid}).get("text", "")
        parsed = parse_open_chat(tree)
        if not parsed["input_ref"]:
            return False, "no input_ref found"

        self.clear_input_box(wid, parsed["input_ref"])
        self.pelorus.call(
            "type",
            {"ref": parsed["input_ref"], "text": "#接龙", "replace": True, "enter": False},
            timeout=15,
        )
        human_sleep(0.60)
        self.pelorus.call("key", {"keys": "space"})

        dlg = None
        for _ in range(5):
            human_sleep(0.50)
            dlg = self._find_jielong_dialog()
            if dlg:
                break
        if not dlg:
            self.clear_input_box(wid)
            return False, "native solitaire dialog did not open"

        fwid, fx, fy, fw, fh = dlg
        try:
            # Focus dialog & click main #接龙 text box
            self.pelorus.call(
                "click",
                {"at": jitter_point(fx + round(fw * 0.46), fy + round(fh * 0.21), radius=4)},
            )
            human_sleep(0.25)
            self.pelorus.call("key", {"keys": "ctrl+End"})
            human_sleep(0.15)
            for line in main_lines:
                self.pelorus.call("key", {"keys": "Return"})
                human_sleep(0.12, min_sec=0.06)
                if line.strip():
                    self.pelorus.call(
                        "type",
                        {"text": line, "replace": False, "enter": False},
                        timeout=max(15, min(60, 10 + len(line) // 10)),
                    )
                    human_sleep(0.14, min_sec=0.06)

            if example_text:
                self.pelorus.call(
                    "click",
                    {"at": jitter_point(fx + round(fw * 0.46), fy + round(fh * 0.359), radius=4)},
                )
                human_sleep(0.20)
                self.pelorus.call("key", {"keys": "ctrl+a"})
                human_sleep(0.10, min_sec=0.05)
                self.pelorus.call(
                    "type",
                    {"text": example_text, "replace": False, "enter": False},
                    timeout=20,
                )
                human_sleep(0.20)

            clean_first = (first_item or "小凤").strip()
            if clean_first and clean_first != "小凤":
                self.pelorus.call(
                    "click",
                    {"at": jitter_point(fx + round(fw * 0.46), fy + round(fh * 0.425), radius=4)},
                )
                human_sleep(0.20)
                self.pelorus.call("key", {"keys": "ctrl+a"})
                human_sleep(0.10, min_sec=0.05)
                self.pelorus.call(
                    "type",
                    {"text": clean_first, "replace": False, "enter": False},
                    timeout=20,
                )
                human_sleep(0.20)

            # Click green 发起接龙 button
            send_x = fx + round(fw * 0.378)
            send_y = fy + round(fh * 0.945)
            human_sleep(0.35)
            self.pelorus.call("click", {"at": jitter_point(send_x, send_y, radius=3)})
            human_sleep(1.0)
            if self._find_jielong_dialog():
                self.pelorus.call("click", {"at": jitter_point(send_x, send_y, radius=3)})
                human_sleep(1.0)

            if self._find_jielong_dialog():
                self._close_stray_jielong_dialogs()
                self.clear_input_box(wid)
                return False, "solitaire dialog remained open after clicking send"
        except Exception as e:
            self._close_stray_jielong_dialogs()
            self.clear_input_box(wid)
            return False, f"exception during solitaire form input: {e}"

        self._record_send()
        verified = True
        if chat_username:
            verified = False
            for _ in range(8):
                human_sleep(0.50)
                if self._has_new_self_message(chat_username, before_id):
                    verified = True
                    break
        log.info("Sent native #接龙 (verified=%s, first_item=%s)", verified, first_item)
        return (True, "sent") if verified else (False, "failed WCDB verification after 4s")

    def send_file_in_current_chat(
        self, wid: int, host_path: str, chat_username: str | None = None
    ) -> bool:
        src = Path(host_path)
        if not src.is_file():
            log.error("File not found for sending: %s", host_path)
            return False
        self._acquire_send_slot(0, is_reply=False)

        before_id = 0
        if chat_username:
            recent = self.wcdb.get_recent_messages(chat_username, limit=1)
            before_id = recent[-1]["local_id"] if recent else 0

        OUTBOX_HOST.mkdir(parents=True, exist_ok=True)
        dst = OUTBOX_HOST / src.name
        shutil.copy2(src, dst)
        try:
            os.chmod(dst, 0o644)
        except OSError:
            pass
        container_path = f"{OUTBOX_CONTAINER}/{src.name}"

        tree = self.pelorus.call("look", {"window": wid}).get("text", "")
        parsed = parse_open_chat(tree)
        if parsed["input_ref"]:
            self.clear_input_box(wid, parsed["input_ref"])
            tree = self.pelorus.call("look", {"window": wid}).get("text", "")

        btn = re.search(r'\[(e\d+)\]\s+button\s+"发送文件"', tree)
        if not btn:
            log.warning("No 发送文件 button found in window %s", wid)
            return False
        self.pelorus.call("click", {"ref": btn.group(1)})
        human_sleep(1.0)

        top = self.pelorus.call("look", {}).get("text", "")
        dm = re.search(r'#(\d+)\s+"选择文件"', top)
        if not dm:
            log.error("File chooser dialog did not appear")
            return False
        dwid = int(dm.group(1))
        dtree = self.pelorus.call("look", {"window": dwid}).get("text", "")
        fm = re.search(r'\[(e\d+)\]\s+text\s+"文件名称："', dtree)
        if not fm:
            log.error("No 文件名称： input found in file chooser dialog")
            self.pelorus.call("key", {"keys": "Escape"})
            return False

        self.pelorus.call(
            "type",
            {"ref": fm.group(1), "text": container_path, "replace": True, "enter": False},
        )
        human_sleep(0.45)
        self.pelorus.call("key", {"keys": "Return"})
        human_sleep(1.2)
        top2 = self.pelorus.call("look", {}).get("text", "")
        if '"选择文件"' in top2:
            dtree2 = self.pelorus.call("look", {"window": dwid}).get("text", "")
            om = re.search(r'\[(e\d+)\]\s+button\s+"打开"', dtree2)
            if om:
                self.pelorus.call("click", {"ref": om.group(1)})
            else:
                self.pelorus.call("key", {"keys": "Return"})
            human_sleep(1.0)
            top3 = self.pelorus.call("look", {}).get("text", "")
            if '"选择文件"' in top3:
                log.error("File chooser failed to accept %s", container_path)
                self.pelorus.call("key", {"keys": "Escape"})
                return False

        if self._has_new_self_message(chat_username, before_id):
            self._record_send()
            log.info("Sent file %s via %s (verified=True)", src.name, container_path)
            return True

        after_tree = self.pelorus.call("look", {"window": wid}).get("text", "")
        send_btn = re.search(r'\[(e\d+)\]\s+button\s+"发送"(?!\s*\[disabled\])', after_tree)
        if send_btn:
            self.pelorus.call("click", {"ref": send_btn.group(1)})
        else:
            # Linux WeChat 4.1 puts selected files into the input box; when 发送 has [no position],
            # focus the input box and press Return to commit sending.
            cur_input = parse_open_chat(after_tree)["input_ref"]
            if cur_input:
                self.pelorus.call("click", {"ref": cur_input})
                human_sleep(0.20)
            self.pelorus.call("key", {"keys": "Return"})

        verified = False
        if chat_username:
            for step in range(10):
                human_sleep(0.50)
                if self._has_new_self_message(chat_username, before_id):
                    verified = True
                    break
                if step == 3:
                    retry_tree = self.pelorus.call("look", {"window": wid}).get("text", "")
                    retry_input = parse_open_chat(retry_tree)["input_ref"]
                    if retry_input:
                        self.pelorus.call("click", {"ref": retry_input})
                        human_sleep(0.20)
                    self.pelorus.call("key", {"keys": "Return"})
            if not verified:
                log.error("File %s failed WCDB verification after 5s", src.name)
                self.clear_input_box(wid)
                return False
        else:
            human_sleep(0.60)

        self._record_send()
        log.info("Sent file %s via %s (verified=%s)", src.name, container_path, verified)
        return True

    def open_chat_by_search(self, wid: int, chat_name: str) -> bool:
        for _ in range(2):
            tree = self.pelorus.call("look", {"window": wid}).get("text", "")
            parsed = parse_open_chat(tree)
            clean_hdr = re.sub(r"\(\d+\)$", "", parsed["header"]).strip()
            if (parsed["header"] == chat_name or clean_hdr == chat_name) and parsed["input_ref"]:
                return True
            clicked = False
            for s in parse_session_list(tree):
                if s["raw"] == chat_name or s["raw"].startswith(chat_name + " "):
                    self.pelorus.call("click", {"ref": s["ref"]})
                    human_sleep(0.80, 0.3)
                    clicked = True
                    break
            if clicked:
                check_tree = self.pelorus.call("look", {"window": wid}).get("text", "")
                if parse_open_chat(check_tree)["input_ref"]:
                    return True
                continue
            if parsed["search_ref"]:
                self.pelorus.call(
                    "type",
                    {"ref": parsed["search_ref"], "text": chat_name, "enter": False},
                )
                human_sleep(0.45, 0.3)
                self.pelorus.call("key", {"keys": "Return"})
                human_sleep(1.10, 0.3)
                check_tree = self.pelorus.call("look", {"window": wid}).get("text", "")
                if parse_open_chat(check_tree)["input_ref"]:
                    return True
        return False

    def _find_visible_image_bubble_click_point(self) -> tuple[int, int] | None:
        """Locate the bottom-most visible image thumbnail in the active chat pane via screenshot."""
        try:
            res = self.pelorus.call("screenshot", {})
            img_b64 = res.get("image")
            if not img_b64:
                return None
            im = Image.open(io.BytesIO(base64.b64decode(img_b64))).convert("RGB")
            w, h = im.size
            if w < 800 or h < 500:
                return None
            px = im.load()

            # Sample chat pane background color from empty center band
            bg_samples = [px[x, y] for x in range(1000, min(1200, w), 25) for y in range(180, min(720, h), 40)]
            if not bg_samples:
                return None
            bg = tuple(sorted(c[i] for c in bg_samples)[len(bg_samples) // 2] for i in range(3))

            def l1(a: tuple[int, int, int], b: tuple[int, int, int]) -> int:
                return abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])

            y_top = 115
            y_bot = min(820, h - 180)
            best_cand: tuple[int, int, int] | None = None  # (y_bottom, cx, cy)

            # Check incoming (left) and outgoing (right) image bubble x-columns
            col_ranges = [
                (385, min(535, w - 10)),
                (max(600, w - 265), min(w - 115, w - 10)),
            ]
            for x0, x1 in col_ranges:
                xs = list(range(x0, x1, 10))
                if not xs:
                    continue
                active_rows: list[bool] = []
                for y in range(y_top, y_bot, 4):
                    non_bg = sum(1 for x in xs if l1(px[x, y], bg) > 22)
                    active_rows.append(non_bg >= max(4, int(len(xs) * 0.45)))

                # Extract contiguous vertical runs
                run_start = None
                runs: list[tuple[int, int]] = []
                for idx, flag in enumerate(active_rows):
                    if flag and run_start is None:
                        run_start = idx
                    elif not flag and run_start is not None:
                        y_s = y_top + run_start * 4
                        y_e = y_top + idx * 4
                        if y_e - y_s >= 72:
                            runs.append((y_s, y_e))
                        run_start = None
                if run_start is not None:
                    y_s = y_top + run_start * 4
                    y_e = y_top + len(active_rows) * 4
                    if y_e - y_s >= 72:
                        runs.append((y_s, y_e))

                for y_s, y_e in runs:
                    # Reject flat solid-color text bubbles (check pixel color diversity inside box)
                    inner_samples = [
                        px[x, y]
                        for x in range(x0 + 10, x1 - 10, 12)
                        for y in range(y_s + 10, y_e - 10, 12)
                    ]
                    if len(inner_samples) < 9:
                        continue
                    med = tuple(sorted(c[i] for c in inner_samples)[len(inner_samples) // 2] for i in range(3))
                    varied = sum(1 for c in inner_samples if l1(c, med) > 24)
                    if varied / len(inner_samples) < 0.14:
                        continue
                    cx = (x0 + x1) // 2
                    cy = (y_s + y_e) // 2
                    if best_cand is None or y_e > best_cand[0]:
                        best_cand = (y_e, cx, cy)

            return (best_cand[1], best_cand[2]) if best_cand else None
        except Exception as e:
            log.warning("Failed to detect visible image bubble: %s", e)
            return None

    def _find_image_viewer_wid(self) -> int | None:
        top = self.pelorus.call("look", {}).get("text", "")
        m = re.search(r'#(\d+)\s+"图片和视频"\s+\(wechat\)', top)
        return int(m.group(1)) if m else None

    def _close_image_viewer(self) -> None:
        for _ in range(3):
            vwid = self._find_image_viewer_wid()
            if vwid is None:
                return
            try:
                self.pelorus.call("look", {"window": vwid})
                self.pelorus.call("key", {"keys": "Escape"})
                time.sleep(0.35)
            except Exception:
                break

    @staticmethod
    def _select_image_burst(
        recent: list[dict],
        sender: str = "",
        hours: float = 24.0,
        burst_only: bool = True,
    ) -> list[dict]:
        """Select target image messages from recent history (oldest -> newest)."""
        cutoff = int(time.time() - hours * 3600) if hours and hours > 0 else 0
        sender_q = (sender or "").strip().lower()

        def matches(m: dict) -> bool:
            if m.get("kind") != "image" or not m.get("media_url"):
                return False
            if cutoff and int(m.get("create_time") or 0) < cutoff:
                return False
            if sender_q and sender_q not in (m.get("sender_name") or "").lower():
                return False
            return True

        matched_idxs = [i for i, m in enumerate(recent) if matches(m)]
        if not matched_idxs:
            return []
        if not burst_only:
            return [recent[i] for i in matched_idxs]

        # Walk backward from the newest matching image to capture the entire contiguous burst
        burst_idxs = [matched_idxs[-1]]
        last_idx = matched_idxs[-1]
        last_ts = int(recent[last_idx].get("create_time") or 0)
        for idx in reversed(matched_idxs[:-1]):
            ts = int(recent[idx].get("create_time") or 0)
            non_img_between = sum(
                1 for j in range(idx + 1, last_idx) if recent[j].get("kind") != "image"
            )
            if (last_ts - ts) <= 600 and non_img_between <= 3:
                burst_idxs.append(idx)
                last_idx = idx
                last_ts = ts
            else:
                break
        burst_idxs.reverse()
        return [recent[i] for i in burst_idxs]

    def hydrate_chat_originals(
        self,
        chat_username: str,
        chat_name: str,
        target_imgs: list[dict],
        timeout_sec: float = 90.0,
    ) -> dict:
        """Trigger WeChat 4.x Image Viewer to download missing full-resolution *_h.dat originals."""
        expected: dict[str, int] = {}
        for m in target_imgs:
            stem = m.get("media_url")
            hd_len = int(m.get("hd_length") or 0)
            if stem and hd_len > 0:
                if not self.wcdb.has_hd_image(chat_username, stem, hd_len):
                    expected[stem] = hd_len

        if not expected:
            return {"needed": 0, "hydrated": 0, "remaining": 0, "viewer_opened": False}

        initial_needed = len(expected)
        chat_hash = hashlib.md5(chat_username.encode("utf-8")).hexdigest()
        chat_dir = self.wcdb.db_dir.parent / "msg" / "attach" / chat_hash

        def snapshot_h_sizes() -> dict[str, int]:
            if not chat_dir.exists():
                return {}
            out: dict[str, int] = {}
            for p in chat_dir.rglob("*_h.dat"):
                try:
                    out[p.name] = p.stat().st_size
                except OSError:
                    pass
            return out

        def prune_completed() -> int:
            done_stems = []
            for stem, hlen in expected.items():
                p = self.wcdb.has_hd_image(chat_username, stem, hlen)
                if p is not None:
                    done_stems.append(stem)
            for s in done_stems:
                expected.pop(s, None)
            return len(done_stems)

        def wait_settle(prev_sizes: dict[str, int], max_wait: float = 5.5, min_wait: float = 0.45) -> dict[str, int]:
            t0 = time.time()
            time.sleep(min_wait)
            cur = snapshot_h_sizes()
            last_change = t0 if cur == prev_sizes else time.time()
            while time.time() - t0 < max_wait:
                prune_completed()
                if not expected:
                    return cur
                time.sleep(0.30)
                nxt = snapshot_h_sizes()
                if nxt != cur:
                    cur = nxt
                    last_change = time.time()
                    continue
                # Stop early once sizes stabilized and no new download started within 0.9s
                if cur == prev_sizes and (time.time() - t0) >= 0.95:
                    break
                if cur != prev_sizes and (time.time() - last_change) >= 0.55:
                    # Also ensure no partially-written target _h.dat is still smaller than expected
                    partial = False
                    for stem, hlen in expected.items():
                        sz = cur.get(f"{stem}_h.dat", 0)
                        if 0 < sz < hlen:
                            partial = True
                            break
                    if not partial:
                        break
            prune_completed()
            return cur

        viewer_opened = False
        deadline = time.time() + max(15.0, float(timeout_sec))

        with self.ui_lock:
            try:
                wid = self.ensure_wechat_ready()
                if wid is None or not self.open_chat_by_search(wid, chat_name):
                    log.warning("hydrate_chat_originals: could not open chat %s", chat_name)
                    return {
                        "needed": initial_needed,
                        "hydrated": 0,
                        "remaining": len(expected),
                        "viewer_opened": False,
                    }

                # Ensure no stale viewer is left open
                self._close_image_viewer()
                prev_sizes = snapshot_h_sizes()

                # Try clicking the bottom-most visible image bubble (scrolling up if buried under text)
                vwid = None
                for attempt in range(6):
                    if time.time() >= deadline:
                        break
                    pt = self._find_visible_image_bubble_click_point()
                    if pt:
                        self.pelorus.call("click", {"at": [pt[0], pt[1]]})
                        time.sleep(1.1)
                        vwid = self._find_image_viewer_wid()
                        if vwid is not None:
                            viewer_opened = True
                            break
                    # Scroll up message list to reveal images above recent text replies
                    self.pelorus.call("click", {"at": [1100, 450]})
                    time.sleep(0.15)
                    self.pelorus.call("key", {"keys": "Page_Up"})
                    time.sleep(0.55)

                if vwid is not None:
                    prev_sizes = wait_settle(prev_sizes, max_wait=6.0, min_wait=0.8)
                    max_steps = min(max(len(target_imgs) + 8, 25), 65)
                    # Step backward (Left) through chat images
                    for _ in range(max_steps):
                        if not expected or time.time() >= deadline:
                            break
                        vtree = self.pelorus.call("look", {"window": vwid}).get("text", "")
                        if 'button "上一张" [disabled' in vtree:
                            break
                        self.pelorus.call("key", {"keys": "Left"})
                        prev_sizes = wait_settle(prev_sizes, max_wait=6.0, min_wait=0.40)

                    # If we started mid-burst after scrolling up, step Right to catch any newer ones
                    if expected and time.time() < deadline:
                        for _ in range(min(max_steps, 25)):
                            if not expected or time.time() >= deadline:
                                break
                            vtree = self.pelorus.call("look", {"window": vwid}).get("text", "")
                            if 'button "下一张" [disabled' in vtree:
                                break
                            self.pelorus.call("key", {"keys": "Right"})
                            prev_sizes = wait_settle(prev_sizes, max_wait=6.0, min_wait=0.40)
            finally:
                self._close_image_viewer()

        prune_completed()
        hydrated = initial_needed - len(expected)
        log.info(
            "hydrate_chat_originals(%s): needed=%d hydrated=%d remaining=%d viewer_opened=%s",
            chat_name,
            initial_needed,
            hydrated,
            len(expected),
            viewer_opened,
        )
        return {
            "needed": initial_needed,
            "hydrated": hydrated,
            "remaining": len(expected),
            "viewer_opened": viewer_opened,
        }

    def fetch_chat_images(
        self,
        chat_query: str,
        limit: int = 60,
        sender: str = "",
        hours: float = 24.0,
        burst_only: bool = True,
        fetch_originals: bool = True,
        timeout_sec: float = 90.0,
    ) -> dict:
        """Collect all images in a chat's recent burst (even >10 msgs) and hydrate full-resolution originals."""
        q = (chat_query or "").strip()
        sessions = self.wcdb.list_sessions()
        match = None
        for s in sessions:
            if s["name"] == q or s["username"] == q:
                match = s
                break
        if match is None and q:
            for s in sessions:
                if q in s["name"]:
                    match = s
                    break
        if match is None:
            return {"ok": False, "error": f"Chat not found: {chat_query}"}

        u = match["username"]
        chat_name = match["name"]
        fetch_limit = max(10, min(int(limit or 60), 100))
        recent = self.wcdb.get_recent_messages(u, limit=fetch_limit)
        selected = self._select_image_burst(
            recent, sender=sender, hours=hours, burst_only=burst_only
        )
        if not selected:
            return {
                "ok": True,
                "chat": chat_name,
                "chat_username": u,
                "total": 0,
                "originals_count": 0,
                "compressed_only_count": 0,
                "paths": [],
                "images": [],
            }

        hydration = {"needed": 0, "hydrated": 0, "remaining": 0, "viewer_opened": False}
        if fetch_originals:
            hydration = self.hydrate_chat_originals(
                u, chat_name, selected, timeout_sec=timeout_sec
            )

        tz = ZoneInfo("Asia/Shanghai")
        images_out = []
        originals_count = 0
        compressed_only_count = 0
        for m in selected:
            stem = m.get("media_url")
            hd_len = int(m.get("hd_length") or 0)
            out_path = self.wcdb.decrypt_chat_image(u, stem, INBOX_HOST)
            if not out_path:
                continue
            p = Path(out_path)
            w_px, h_px = 0, 0
            try:
                with Image.open(p) as im:
                    w_px, h_px = im.size
            except Exception:
                pass
            is_hd_file = p.stem.endswith("_h")
            # True original if decrypted from _h.dat, OR sender didn't send an HD variant (hd_length == 0)
            is_original = is_hd_file or (hd_len == 0)
            if is_original:
                originals_count += 1
            else:
                compressed_only_count += 1
            images_out.append(
                {
                    "local_id": m["local_id"],
                    "time": datetime.fromtimestamp(int(m.get("create_time") or 0), tz).strftime("%Y-%m-%d %H:%M:%S"),
                    "sender": m["sender_name"],
                    "path": out_path,
                    "width": w_px,
                    "height": h_px,
                    "bytes": p.stat().st_size,
                    "hd_length": hd_len,
                    "is_original": is_original,
                    "from_hd_dat": is_hd_file,
                }
            )

        return {
            "ok": True,
            "chat": chat_name,
            "chat_username": u,
            "total": len(images_out),
            "originals_count": originals_count,
            "compressed_only_count": compressed_only_count,
            "hydration": hydration,
            "paths": [it["path"] for it in images_out],
            "images": images_out,
        }

    def ensure_wechat_ready(self) -> int | None:
        self._close_stray_jielong_dialogs()
        wid, state, is_max = self.pelorus.find_main_wechat_window()
        if state == "none":
            try:
                top = self.pelorus.call("look", {}).get("text", "")
                mpanel = re.search(r'#(\d+)\s+"面板"\s+\(selkies\)', top)
                if mpanel:
                    ptree = self.pelorus.call("look", {"window": int(mpanel.group(1))}).get("text", "")
                    mbtn = re.search(r'\[(e\d+)\]\s+button\s+"wechat"', ptree)
                    if mbtn:
                        log.info("Restoring WeChat window from panel tray (%s)", mbtn.group(1))
                        self.pelorus.call("click", {"ref": mbtn.group(1)})
                        human_sleep(1.0)
                        wid, state, is_max = self.pelorus.find_main_wechat_window()
            except Exception as e:
                log.warning("Failed to restore WeChat from panel: %s", e)
        self.status["state"] = state
        if state == "login" and wid is not None:
            if self.cfg.get("auto_click_login", False):
                tree = self.pelorus.call("look", {"window": wid}).get("text", "")
                m = re.search(r'\[(e\d+)\]\s+button\s+"进入(?:WeChat|微信)"', tree)
                if m:
                    log.info("Auto-clicking 进入WeChat (%s)", m.group(1))
                    self.pelorus.call("click", {"ref": m.group(1)})
                    human_sleep(2.0)
            else:
                now = time.time()
                if now - self._last_login_warn_ts >= 300.0:
                    log.warning(
                        "WeChat is at login screen; auto_click_login is disabled. Please inspect/login manually via Selkies Web."
                    )
                    self._last_login_warn_ts = now
            return None
        if state != "main" or wid is None:
            return None
        if not is_max:
            log.info("Auto-maximizing WeChat main window #%s", wid)
            self.pelorus.call("window", {"window": wid, "action": "maximize"})
            human_sleep(0.50)
        return wid

    def process_proactive_queue(self):
        if self.send_queue.empty():
            return
        with self.ui_lock:
            wid = self.ensure_wechat_ready()
            if wid is None:
                return
            sessions_by_name = {s["name"]: s["username"] for s in self.wcdb.list_sessions()}
            while not self.send_queue.empty():
                item = self.send_queue.get_nowait()
                chat = item["chat"]
                chat_username = sessions_by_name.get(chat)
                if item.get("kind") == "jielong":
                    job_id = item.get("job_id", "")
                    body = item.get("body", "")
                    first_item = item.get("first_item", "小凤")
                    log.info("Proactive #接龙 send to %s (job=%s, len=%d)", chat, job_id, len(body))
                    if self.open_chat_by_search(wid, chat):
                        ok, msg = self.send_jielong_in_current_chat(
                            wid, body, first_item=first_item, chat_username=chat_username
                        )
                        self.store.mark_jielong(job_id, "sent" if ok else "failed", None if ok else msg)
                        if ok and chat_username:
                            time.sleep(0.3)
                            after_msgs = self.wcdb.get_recent_messages(chat_username, limit=1)
                            if after_msgs:
                                self.store.set_last_id(chat_username, after_msgs[-1]["local_id"])
                    else:
                        err = f"Failed to open chat {chat}"
                        log.error("%s for #接龙 job=%s", err, job_id)
                        self.store.mark_jielong(job_id, "failed", err)
                    continue

                text = item.get("text", "")
                files = item.get("files", [])
                preserve_newlines = bool(item.get("preserve_newlines", False))
                log.info("Proactive send to %s (text=%d chars, files=%d, nl=%s)", chat, len(text), len(files), preserve_newlines)
                if self.open_chat_by_search(wid, chat):
                    sent_any = False
                    if text:
                        ok = self.send_text_in_current_chat(
                            wid, text, preserve_newlines=preserve_newlines
                        )
                        sent_any = sent_any or ok
                        log.info("Proactive text send result=%s", ok)
                    for fp in files:
                        fok = self.send_file_in_current_chat(wid, fp, chat_username=chat_username)
                        sent_any = sent_any or fok
                        log.info("Proactive file send (%s) result=%s", fp, fok)
                    if sent_any and chat_username:
                        time.sleep(0.3)
                        after_msgs = self.wcdb.get_recent_messages(chat_username, limit=1)
                        if after_msgs:
                            self.store.set_last_id(chat_username, after_msgs[-1]["local_id"])
                else:
                    log.error("Failed to open chat %s for proactive send", chat)

    def check_and_handle_messages(self):
        self.status["last_check"] = time.time()
        self.process_proactive_queue()
        self._sync_history()

        # Pure read-only DB scan (zero GUI touch unless we actually need to reply!)
        sessions = self.wcdb.list_sessions()
        mention_triggers = self.cfg.get("mention_triggers", ["@小凤", "[有人@我]"])

        for s in sessions[:30]:
            u = s["username"]
            name = s["name"]
            is_group = s["is_group"]
            if self.is_ignored_chat(u, name):
                continue

            recent = self.wcdb.get_recent_messages(u, limit=15)
            if not recent:
                continue
            latest_id = recent[-1]["local_id"]
            last_seen = self.store.get_last_id(u)
            if last_seen is None:
                # Newly discovered chat: if it has unread messages, treat unread count as new; else seed
                if s["unread"] > 0:
                    last_seen = recent[max(0, len(recent) - s["unread"])]["local_id"] - 1
                else:
                    self.store.set_last_id(u, latest_id)
                    continue

            if latest_id <= last_seen:
                continue

            # Advance cursor immediately so we never double-process
            self.store.set_last_id(u, latest_id)
            new_msgs = [m for m in recent if m["local_id"] > last_seen and not m["is_self"]]
            if not new_msgs:
                continue

            # For group chats, ONLY trigger if a newly arrived message mentions us
            if is_group and not any(
                any(t in m["text"] for t in mention_triggers) for m in new_msgs
            ):
                log.info(
                    "DB: Group %s got %d new msg(s) without @mention, skipped.",
                    name,
                    len(new_msgs),
                )
                continue

            log.info(
                "DB: Triggered on %s (%s) with %d new msg(s): %s",
                name,
                u,
                len(new_msgs),
                "; ".join(f"{m['sender_name']}: {m['text'][:40]}" for m in new_msgs),
            )

            # Expand lookback beyond 10 messages automatically when a multi-image burst crosses the boundary
            recent_deep = self.wcdb.get_recent_messages(u, limit=60)
            if not recent_deep:
                recent_deep = recent
            start_idx = max(0, len(recent_deep) - 10)
            base_window = recent_deep[start_idx:]
            img_in_base = sum(1 for m in base_window if m.get("kind") == "image")
            if start_idx > 0 and (
                (base_window and base_window[0].get("kind") == "image")
                or img_in_base >= 2
            ):
                # Walk backward to capture the full contiguous image burst (capped at 45 msgs)
                first_img_ts = next(
                    (int(m.get("create_time") or 0) for m in base_window if m.get("kind") == "image"),
                    int(base_window[0].get("create_time") or 0) if base_window else 0,
                )
                min_idx = max(0, len(recent_deep) - 45)
                non_img_streak = 0
                cur = start_idx - 1
                while cur >= min_idx:
                    cm = recent_deep[cur]
                    cts = int(cm.get("create_time") or 0)
                    if cm.get("kind") == "image" and (first_img_ts - cts) <= 600:
                        start_idx = cur
                        first_img_ts = cts
                        non_img_streak = 0
                    elif non_img_streak < 2 and (first_img_ts - cts) <= 600:
                        non_img_streak += 1
                    else:
                        break
                    cur -= 1
            ctx_msgs = recent_deep[start_idx:]

            # Build rich context with exact senders, inline decrypted image paths & staged file attributions
            ctx_lines = [f"最近聊天记录（共 {len(ctx_msgs)} 条，每条均带真实发送人）："]
            staged_files_notes = []
            decrypted_img_entries: list[tuple[dict, str]] = []
            quoted_img_entries: list[tuple[dict, str]] = []
            quoted_sticker_entries: list[tuple[dict, str]] = []
            pending_hd_count = 0
            total_ctx_imgs = 0
            for m in ctx_msgs:
                tag = "[新消息] " if m["local_id"] > last_seen else ""
                line_txt = m["text"]
                if m["kind"] == "image" and m.get("media_url"):
                    total_ctx_imgs += 1
                    try:
                        hd = self.wcdb.decrypt_chat_image(u, m["media_url"], INBOX_HOST)
                        if hd:
                            decrypted_img_entries.append((m, hd))
                            hd_len = int(m.get("hd_length") or 0)
                            if Path(hd).stem.endswith("_h"):
                                line_txt = f"[图片]（真原图已解密：{hd}）"
                            elif hd_len > 0:
                                pending_hd_count += 1
                                line_txt = f"[图片]（预览中图已解密：{hd}；存在约 {hd_len / 1048576:.1f}MB 未下载真原图）"
                            else:
                                line_txt = f"[图片]（已解密：{hd}）"
                    except Exception as e:
                        log.warning("Inline V2 image decrypt failed: %s", e)
                elif m["kind"] == "quote":
                    q_media = m.get("media_url")
                    if q_media and re.fullmatch(r"[0-9a-fA-F]{32}", q_media):
                        hd = None
                        try:
                            hd = self.wcdb.decrypt_chat_image(u, q_media, INBOX_HOST)
                        except Exception as e:
                            log.warning("Quoted V2 image decrypt failed: %s", e)
                        if hd:
                            quoted_img_entries.append((m, hd))
                            decrypted_img_entries.append((m, hd))
                            line_txt = f"{line_txt}（引用原图已解密：{hd}）"
                        else:
                            line_txt = (
                                f"{line_txt}（注意：这张被引用的历史图片本地未缓存，"
                                f"请明确说明无法查看该引用图，切勿把上下文中的其他图片当成这张图评价）"
                            )
                    elif q_media and q_media.startswith("http"):
                        quoted_sticker_entries.append((m, q_media))
                    elif ": [图片]）" in line_txt or "（引用: [图片]）" in line_txt:
                        line_txt = (
                            f"{line_txt}（注意：这张被引用的历史图片本地未缓存，"
                            f"请明确说明无法查看该引用图，切勿把上下文中的其他图片当成这张图评价）"
                        )
                if is_group and m.get("sender_wxid"):
                    ctx_lines.append(f"{tag}[{m['sender_name']} | wxid:{m['sender_wxid']}]: {line_txt}")
                else:
                    ctx_lines.append(f"{tag}[{m['sender_name']}]: {line_txt}")
                if m["file_name"]:
                    staged = self.stage_received_file(m["file_name"])
                    if staged:
                        staged_files_notes.append(
                            f"- [{m['sender_name']}] 发送的文件：{staged}"
                        )
            prompt_payload = "\n".join(ctx_lines)
            if total_ctx_imgs > 0 and (pending_hd_count > 0 or total_ctx_imgs >= 5):
                prompt_payload += (
                    f"\n\n[批量图片/原图提示：当前聊天附近检测到 {total_ctx_imgs} 张图片"
                    f"（其中 {pending_hd_count} 张本地仅有压缩中图、微信服务器上有未下载真原图）。"
                    f"若对方要求把这些图存入企业图片库或需要原图，切勿直接上传上述预览中图，也不要假设上下文已经看全，"
                    f"请务必先调用 `POST http://127.0.0.1:18790/images/fetch-originals`（传 `{{\"chat\":\"{name}\"}}`）"
                    f"自动拉全本批所有图片并下载未压缩真原图后再处理。]"
                )
            if staged_files_notes:
                prompt_payload += (
                    "\n\n[以下对方发来的原始文件已自动保存，可直接读取解析：\n"
                    + "\n".join(staged_files_notes)
                    + "]"
                )

            # Handle visual attachments (100% decrypted original media, zero screenshots):
            # 1) Image -> preview thumbnail (<=768px) + HD path for on-demand inspection
            # 2) Animated sticker -> original GIF/WebP 2x2 keyframe storyboard
            vision_img = None
            sticker_entries = [
                (m, m["media_url"])
                for m in recent[-15:]
                if m["kind"] == "sticker" and m.get("media_url")
            ]
            vis_kind, vis_val = select_visual_attachment(
                recent,
                new_msgs,
                decrypted_img_entries,
                quoted_img_entries,
                sticker_entries,
                quoted_sticker_entries,
            )
            if vis_kind == "image" and vis_val:
                hd_img = vis_val
                try:
                    vision_img, orig_sz = self.make_preview_thumbnail(hd_img, max_side=768)
                    log.info("Attached V2 image %s (%dx%d) -> preview %s", hd_img, orig_sz[0], orig_sz[1], vision_img)
                    if vision_img != hd_img:
                        prompt_payload += (
                            f"\n\n[已生成本轮目标图片的预览图（长边≤768px）：{vision_img}；"
                            f"100% 高清原图（{orig_sz[0]}x{orig_sz[1]}）保存在：{hd_img}。"
                            f"请优先调用视觉工具查看预览图；如需核对小字、表格金额或计划书细节，请读取高清原图后再作答。]"
                        )
                    else:
                        prompt_payload += (
                            f"\n\n[已解密本轮目标图片原图（{orig_sz[0]}x{orig_sz[1]}），"
                            f"路径：{hd_img}，请优先调用视觉工具查看该图片后再作答]"
                        )
                except Exception as e:
                    log.warning("Thumbnail generation failed (%s)", e)
                    vision_img = hd_img
            elif vis_kind == "sticker" and vis_val:
                vision_img = self.build_sticker_storyboard(vis_val)
                if vision_img:
                    prompt_payload += (
                        f"\n\n[已生成动画表情的 4 帧均匀抽帧四宫格（#1→#2→#3→#4 按时间顺序展示完整动作变化），"
                        f"路径：{vision_img}，请调用视觉工具查看该图片后再作答]"
                    )

            reply_text, media_paths = call_hermes(
                u, name, is_group, prompt_payload, self.cfg, image_path=vision_img
            )

            if not reply_text and not media_paths:
                continue

            # Send reply via Pelorus GUI
            with self.ui_lock:
                wid = self.ensure_wechat_ready()
                if wid is None:
                    log.warning("WeChat not in main state, cannot send reply to %s", name)
                    continue
                if not self.open_chat_by_search(wid, name):
                    log.error("Failed to open chat %s to send reply", name)
                    continue
                sent_any = False
                if reply_text:
                    ok = self.send_text_in_current_chat(wid, reply_text, is_reply=True)
                    sent_any = sent_any or ok
                    log.info("Replied text to %s (ok=%s, len=%d)", name, ok, len(reply_text))
                for mp in media_paths:
                    fok = self.send_file_in_current_chat(wid, mp, chat_username=u)
                    sent_any = sent_any or fok
                    log.info("Replied file to %s (%s, ok=%s)", name, mp, fok)
                if sent_any:
                    self.status["handled"] += 1
                    # Advance cursor past our own newly sent message(s)
                    time.sleep(0.5)
                    after_msgs = self.wcdb.get_recent_messages(u, limit=1)
                    if after_msgs:
                        self.store.set_last_id(u, after_msgs[-1]["local_id"])

    def cleanup_old_media_loop(self):
        watch_dir = Path(
            self.cfg.get(
                "wal_watch_dir",
                "/home/ubuntu/services/wechat-selkies/config/xwechat_files",
            )
        )
        max_age = RETENTION_DAYS * 86400
        while True:
            try:
                cutoff = time.time() - max_age
                targets = [INBOX_HOST, OUTBOX_HOST]
                for sub in ("msg/file", "msg/attach", "msg/video", "cache"):
                    targets.extend(watch_dir.glob(f"*/{sub}"))
                removed = 0
                for d in targets:
                    if not d.exists():
                        continue
                    for p in d.rglob("*"):
                        if p.is_file():
                            try:
                                if p.stat().st_mtime < cutoff:
                                    p.unlink()
                                    removed += 1
                            except OSError:
                                pass
                if removed:
                    log.info("Cleaned up %d media files older than %d days", removed, RETENTION_DAYS)
            except Exception as e:
                log.warning("Media cleanup error: %s", e)
            time.sleep(6 * 3600)

    def jielong_scheduler_loop(self):
        while True:
            try:
                due = self.store.claim_due_jielongs(time.time())
                if due:
                    jitter_max = max(2.0, float(self.cfg.get("jielong_schedule_jitter_max_seconds", 12.0)))
                    jitter = random.uniform(2.0, jitter_max)
                    log.info("Scheduler found %d due #接龙 job(s); waiting %.2fs jitter", len(due), jitter)
                    time.sleep(jitter)
                for job in due:
                    log.info("Scheduler claiming #接龙 job %s -> %s", job["id"], job["chat"])
                    self.send_queue.put(
                        {
                            "kind": "jielong",
                            "job_id": job["id"],
                            "chat": job["chat"],
                            "body": job["body"],
                            "first_item": job["first_item"],
                        }
                    )
                if due:
                    self.trigger_event.set()
            except Exception as e:
                log.warning("Jielong scheduler error: %s", e)
            human_sleep(5.0, 0.25)

    def wal_watcher_loop(self):
        watch_dir = self.cfg.get(
            "wal_watch_dir",
            "/home/ubuntu/services/wechat-selkies/config/xwechat_files",
        )
        mtimes: dict[str, float] = {}
        while True:
            try:
                changed = False
                for p in Path(watch_dir).rglob("*.db-wal"):
                    if p.name not in ("message_0.db-wal", "session.db-wal"):
                        continue
                    mt = p.stat().st_mtime
                    key = str(p)
                    if key in mtimes and mt > mtimes[key]:
                        changed = True
                    mtimes[key] = mt
                if changed and (time.time() - self.last_send_ts > 2.5):
                    self.trigger_event.set()
            except Exception as e:
                log.warning("WAL watcher error: %s", e)
            time.sleep(1.0)

    def main_loop(self):
        fallback_sec = self.cfg.get("fallback_poll_seconds", 15)
        debounce_sec = self.cfg.get("debounce_seconds", 1.5)
        # Check GUI state once at startup
        try:
            with self.ui_lock:
                self.ensure_wechat_ready()
        except Exception:
            pass
        while True:
            wait_sec = random.uniform(fallback_sec * 0.8, fallback_sec * 1.25)
            triggered = self.trigger_event.wait(timeout=wait_sec)
            if triggered:
                human_sleep(debounce_sec, 0.35, min_sec=0.5)
                self.trigger_event.clear()
            try:
                self.check_and_handle_messages()
            except Exception as e:
                log.exception("Bridge loop error: %s", e)


def start_http_server(bridge: WeChatBridge, port: int):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            log.info("HTTP " + fmt, *args)

        def _json(self, code: int, obj: dict):
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            sp = urllib.parse.urlsplit(self.path)
            if sp.path == "/status":
                self._json(200, {"ok": True, **bridge.status})
            elif sp.path == "/jielong":
                qs = urllib.parse.parse_qs(sp.query)
                chat = (qs.get("chat", [""])[0] or "").strip()
                include_done = (qs.get("all", ["0"])[0] or "0").lower() in ("1", "true", "yes")
                jobs = bridge.store.list_jielongs(chat=chat, include_done=include_done)
                tz = ZoneInfo("Asia/Shanghai")
                for j in jobs:
                    j["run_at_iso"] = datetime.fromtimestamp(j["run_at"], tz).isoformat()
                self._json(200, {"ok": True, "jobs": jobs})
            else:
                self._json(404, {"ok": False, "error": "not found"})

        def do_POST(self):
            sp = urllib.parse.urlsplit(self.path)
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            if sp.path == "/send":
                chat = payload.get("chat", "").strip()
                text = payload.get("text", "").strip()
                preserve_newlines = bool(payload.get("preserve_newlines", False))
                files = payload.get("files", [])
                if isinstance(files, str):
                    files = [files]
                if payload.get("file"):
                    files.append(payload["file"])
                if not chat or (not text and not files):
                    self._json(400, {"ok": False, "error": "chat and (text or files) required"})
                    return
                bridge.send_queue.put({"chat": chat, "text": text, "files": files, "preserve_newlines": preserve_newlines})
                bridge.trigger_event.set()
                self._json(200, {"ok": True, "queued": True, "chat": chat, "files": len(files), "preserve_newlines": preserve_newlines})
            elif sp.path == "/jielong":
                chat = str(payload.get("chat", "")).strip()
                jbody = str(payload.get("body", "")).strip()
                first_item = str(payload.get("first_item", "小凤") or "小凤").strip()
                created_by = str(payload.get("created_by", "") or "").strip()
                raw_run_at = payload.get("run_at")
                if not chat or not jbody:
                    self._json(400, {"ok": False, "error": "chat and body required"})
                    return
                tz = ZoneInfo("Asia/Shanghai")
                now = time.time()
                if raw_run_at is None or str(raw_run_at).strip() == "":
                    run_ts = now
                elif isinstance(raw_run_at, (int, float)):
                    run_ts = float(raw_run_at)
                else:
                    s = str(raw_run_at).strip().replace("T", " ")
                    dt = datetime.fromisoformat(s)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=tz)
                    run_ts = dt.timestamp()
                job_id = "jl-" + uuid.uuid4().hex[:8]
                immediate = run_ts <= now + 2.0
                status = "queued" if immediate else "pending"
                rec = bridge.store.add_jielong(
                    job_id, chat, jbody, first_item, run_ts, status=status, created_by=created_by
                )
                rec["run_at_iso"] = datetime.fromtimestamp(run_ts, tz).isoformat()
                if immediate:
                    bridge.send_queue.put(
                        {
                            "kind": "jielong",
                            "job_id": job_id,
                            "chat": chat,
                            "body": jbody,
                            "first_item": first_item,
                        }
                    )
                    bridge.trigger_event.set()
                    self._json(200, {"ok": True, "mode": "immediate", **rec})
                else:
                    self._json(200, {"ok": True, "mode": "scheduled", **rec})
            elif sp.path == "/jielong/cancel":
                job_id = str(payload.get("id", "")).strip()
                chat = str(payload.get("chat", "")).strip()
                if not job_id and not chat:
                    self._json(400, {"ok": False, "error": "id or chat required"})
                    return
                n = bridge.store.cancel_jielong(job_id=job_id, chat=chat)
                self._json(200, {"ok": True, "cancelled": n})
            elif sp.path == "/images/fetch-originals":
                chat = str(payload.get("chat", "")).strip()
                if not chat:
                    self._json(400, {"ok": False, "error": "chat is required"})
                    return
                limit = int(payload.get("limit", 60) or 60)
                sender = str(payload.get("sender", "") or "").strip()
                hours = float(payload.get("hours", 24.0) if payload.get("hours") is not None else 24.0)
                burst_only = bool(payload.get("burst_only", True))
                fetch_originals = bool(payload.get("fetch_originals", True))
                timeout_sec = float(payload.get("timeout", 90.0) or 90.0)
                try:
                    res = bridge.fetch_chat_images(
                        chat,
                        limit=limit,
                        sender=sender,
                        hours=hours,
                        burst_only=burst_only,
                        fetch_originals=fetch_originals,
                        timeout_sec=timeout_sec,
                    )
                    self._json(200 if res.get("ok") else 404, res)
                except Exception as e:
                    log.exception("/images/fetch-originals failed: %s", e)
                    self._json(500, {"ok": False, "error": str(e)})
            else:
                self._json(404, {"ok": False, "error": "not found"})

    class ReuseTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
        allow_reuse_address = True
        daemon_threads = True

    srv = ReuseTCPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log.info("Local HTTP API listening on http://127.0.0.1:%d", port)


def main():
    cfg = load_config()
    bridge = WeChatBridge(cfg)
    start_http_server(bridge, cfg.get("http_port", 18790))
    threading.Thread(target=bridge.jielong_scheduler_loop, daemon=True).start()
    threading.Thread(target=bridge.wal_watcher_loop, daemon=True).start()
    threading.Thread(target=bridge.cleanup_old_media_loop, daemon=True).start()
    log.info("WeChat-Hermes bridge (v2: wcdb+pelorus) started.")
    bridge.main_loop()


if __name__ == "__main__":
    main()
