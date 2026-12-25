#!/usr/bin/env python3
"""
Read-only WCDB (SQLCipher 4 + WAL + zstd) reader for Linux WeChat 4.1+.
Decrypts contact.db, session.db, and message_*.db into /dev/shm (RAM) on demand,
resolving exact senders, group names, files, and quote replies without touching WeChat GUI.
"""

import hashlib
import html
import json
import os
import re
import sqlite3
import struct
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import zstandard
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

PAGE_SZ = 4096
RESERVE_SZ = 80
SQLITE_HDR = b"SQLite format 3\x00"
SHM_DIR = Path("/dev/shm/wechat-bridge-ro")
ZSTD_DCTX = zstandard.ZstdDecompressor()


def _decrypt_page(enc_key: bytes, page: bytes, pgno: int) -> bytes:
    iv = page[PAGE_SZ - RESERVE_SZ : PAGE_SZ - RESERVE_SZ + 16]
    dec = Cipher(algorithms.AES(enc_key), modes.CBC(iv)).decryptor()
    if pgno == 1:
        pt = dec.update(page[16 : PAGE_SZ - RESERVE_SZ]) + dec.finalize()
        return SQLITE_HDR + pt + b"\x00" * RESERVE_SZ
    pt = dec.update(page[: PAGE_SZ - RESERVE_SZ]) + dec.finalize()
    return pt + b"\x00" * RESERVE_SZ


def decrypt_db_with_wal(src_path: str, dst_path: Path, enc_key: bytes) -> None:
    raw = Path(src_path).read_bytes()
    num_pages = len(raw) // PAGE_SZ
    buf = bytearray(num_pages * PAGE_SZ)
    for i in range(num_pages):
        pg = raw[i * PAGE_SZ : (i + 1) * PAGE_SZ]
        buf[i * PAGE_SZ : (i + 1) * PAGE_SZ] = _decrypt_page(enc_key, pg, i + 1)

    wal_path = Path(src_path + "-wal")
    if wal_path.exists() and wal_path.stat().st_size > 32:
        wal = wal_path.read_bytes()
        wal_salt1, wal_salt2 = struct.unpack(">II", wal[16:24])
        off = 32
        while off + 24 + PAGE_SZ <= len(wal):
            pgno, _db_sz, s1, s2 = struct.unpack(">IIII", wal[off : off + 16])
            if s1 != wal_salt1 or s2 != wal_salt2 or pgno < 1:
                break
            frame_pg = wal[off + 24 : off + 24 + PAGE_SZ]
            dec_pg = _decrypt_page(enc_key, frame_pg, pgno)
            if pgno * PAGE_SZ > len(buf):
                buf.extend(b"\x00" * (pgno * PAGE_SZ - len(buf)))
            buf[(pgno - 1) * PAGE_SZ : pgno * PAGE_SZ] = dec_pg
            off += 24 + PAGE_SZ

    tmp = dst_path.with_suffix(".tmp")
    tmp.write_bytes(buf)
    os.replace(tmp, dst_path)


def _decode_content(raw_content, ct_flag: int) -> str:
    if raw_content is None:
        return ""
    if isinstance(raw_content, bytes):
        if ct_flag == 4 or raw_content[:4] == b"\x28\xb5\x2f\xfd":
            try:
                raw_content = ZSTD_DCTX.decompress(raw_content)
            except Exception:
                return "[二进制内容]"
        return raw_content.decode("utf-8", errors="replace")
    return str(raw_content)


def _extract_packed_dat_stem(packed_info) -> str | None:
    if not packed_info:
        return None
    raw_packed = (
        packed_info.encode("utf-8", errors="ignore")
        if isinstance(packed_info, str)
        else bytes(packed_info)
    )
    m_dat = re.search(rb"([0-9a-fA-F]{32})", raw_packed)
    return m_dat.group(1).decode("ascii").lower() if m_dat else None


def _parse_message_text(
    local_type: int, raw_text: str, is_group: bool
) -> tuple[str, str | None, str, str | None]:
    """
    Return (display_text, file_name_or_none, kind, media_url_or_none).
    kind is one of: text, file, image, sticker, voice, video, quote, other.
    """
    base_type = local_type & 0xFFFFFFFF
    sub_type = (local_type >> 32) & 0xFFFFFFFF

    # Strip group prefix "wxid_xxx:\n"
    text = raw_text
    if is_group and ":\n" in text:
        prefix, rest = text.split(":\n", 1)
        if len(prefix) <= 64 and "\n" not in prefix:
            text = rest

    if base_type == 1:
        return text.strip(), None, "text", None
    if base_type == 3:
        m_md5 = re.search(r'md5="([0-9a-fA-F]{32})"', text)
        img_md5 = m_md5.group(1).lower() if m_md5 else None
        return "[图片]", None, "image", img_md5
    if base_type == 34:
        return "[语音]", None, "voice", None
    if base_type == 43:
        return "[视频]", None, "video", None
    if base_type == 47:
        m_url = re.search(r'cdnurl="([^"]+)"', text)
        cdn_url = html.unescape(m_url.group(1)) if m_url else None
        return "[动画表情]", None, "sticker", cdn_url
    if base_type == 49:
        # XML appmsg (file=6, quote=57, link=5, etc.)
        xml_start = text.find("<msg")
        if xml_start == -1:
            xml_start = text.find("<appmsg")
        if xml_start != -1:
            try:
                root = ET.fromstring(text[xml_start:])
                appmsg = root.find("appmsg") if root.tag == "msg" else root
                if appmsg is not None:
                    title = (appmsg.findtext("title") or "").strip()
                    t_str = (appmsg.findtext("type") or "").strip()
                    app_t = int(t_str) if t_str.isdigit() else sub_type
                    if app_t == 6:  # File
                        return f"[文件] {title}", title, "file", None
                    if app_t == 57:  # Quote reply
                        ref = appmsg.find("refermsg")
                        ref_type = (ref.findtext("type") or "").strip() if ref is not None else ""
                        ref_user = (ref.findtext("displayname") or "").strip() if ref is not None else ""
                        content_el = ref.find("content") if ref is not None else None
                        ref_content = (content_el.text or "").strip() if content_el is not None else ""
                        if content_el is not None and len(content_el) > 0:
                            nested_title = (
                                content_el.findtext(".//appmsg/title")
                                or content_el.findtext(".//title")
                                or ""
                            ).strip()
                            if nested_title:
                                ref_content = nested_title
                            else:
                                ref_content = ET.tostring(content_el, encoding="unicode")
                        if ref_type == "3" or ("<img " in ref_content and "md5=" in ref_content):
                            m_md5 = re.search(r'md5="([0-9a-fA-F]{32})"', ref_content)
                            ref_media = m_md5.group(1).lower() if m_md5 else None
                            ref_display = "[图片]"
                            txt = (
                                f"{title}（引用 {ref_user}: {ref_display}）"
                                if ref_user
                                else f"{title}（引用: {ref_display}）"
                            )
                            return txt, None, "quote", ref_media
                        if ref_type == "47" or "cdnurl=" in ref_content:
                            m_url = re.search(r'cdnurl="([^"]+)"', ref_content)
                            ref_media = html.unescape(m_url.group(1)) if m_url else None
                            ref_display = "[动画表情]"
                            txt = (
                                f"{title}（引用 {ref_user}: {ref_display}）"
                                if ref_user
                                else f"{title}（引用: {ref_display}）"
                            )
                            return txt, None, "quote", ref_media
                        # Extract nested appmsg XML inside quoted <refermsg><content> (e.g. native #接龙 type=53)
                        if ref_type == "49" or any(tag in ref_content for tag in ("<appmsg", "<msg", "&lt;appmsg", "&lt;msg")):
                            cand_xml = ref_content if ("<appmsg" in ref_content or "<msg" in ref_content) else html.unescape(ref_content)
                            x0 = cand_xml.find("<msg")
                            if x0 == -1:
                                x0 = cand_xml.find("<appmsg")
                            if x0 != -1:
                                try:
                                    rroot = ET.fromstring(cand_xml[x0:])
                                    rapp = rroot.find("appmsg") if rroot.tag == "msg" else rroot
                                    if rapp is not None:
                                        rtitle = (rapp.findtext("title") or "").strip()
                                        if rtitle:
                                            ref_content = rtitle
                                except Exception:
                                    pass
                        if "#接龙" in ref_content:
                            if len(ref_content) > 8000:
                                ref_content = ref_content[:8000] + "..."
                            if ref_user:
                                return f"{title}（引用 {ref_user} 的接龙：\n{ref_content}\n）", None, "quote", None
                            return f"{title}（引用接龙：\n{ref_content}\n）", None, "quote", None
                        if len(ref_content) > 120:
                            ref_content = ref_content[:120] + "..."
                        if ref_user or ref_content:
                            return f"{title}（引用 {ref_user}: {ref_content}）", None, "quote", None
                        return title, None, "quote", None
                    if title:
                        return f"[卡片/链接] {title}", None, "other", None
            except Exception:
                pass
        return "[应用消息]", None, "other", None
    if base_type == 10000:
        return f"[系统消息] {re.sub(r'<[^>]+>', '', text).strip()}", None, "other", None
    return f"[消息 type={base_type}]", None, "other", None


def infer_v2_xor_key_from_dat(raw: bytes) -> int | None:
    """Infer the 1-byte V2 tail XOR key from JPEG/PNG/GIF trailer magic bytes."""
    if len(raw) < 17 or raw[:6] != b"\x07\x08V2\x08\x07":
        return None
    _aes_size, xor_size = struct.unpack("<II", raw[6:14])
    if xor_size <= 0 or xor_size > len(raw) - 15:
        return None
    if xor_size >= 2 and (raw[-2] ^ 0xFF) == (raw[-1] ^ 0xD9):
        return raw[-2] ^ 0xFF
    if xor_size >= 8:
        ks = {raw[-8 + i] ^ b for i, b in enumerate(b"IEND\xaeB\x60\x82")}
        if len(ks) == 1:
            return next(iter(ks))
    if xor_size >= 2 and (raw[-2] ^ 0x00) == (raw[-1] ^ 0x3B):
        return raw[-2] ^ 0x00
    return None


class WCDBReader:
    def __init__(self, keys_path: Path):
        self.keys_path = keys_path
        data = json.loads(keys_path.read_text(encoding="utf-8"))
        self.db_dir = Path(data["db_dir"])
        self.salt_map: dict[str, str] = data["dbs"]
        self.img_aes_key = (
            bytes.fromhex(data["img_v2_aes_key_hex"])
            if data.get("img_v2_aes_key_hex")
            else None
        )
        self.img_xor_key = data.get("img_v2_xor_key")
        # Infer own wxid from db_dir parent folder name (e.g. wxid_7p4qrdq3vs0t12_439c)
        acct_folder = self.db_dir.parent.name
        m = re.match(r"^(wxid_[a-zA-Z0-9]+)", acct_folder)
        self.self_wxid = m.group(1) if m else ""
        SHM_DIR.mkdir(parents=True, exist_ok=True)
        self._mtimes: dict[str, tuple[float, float]] = {}

    def _persist_img_xor_key(self, xor_key: int) -> None:
        """Best-effort atomic persistence of inferred img_v2_xor_key into wcdb_keys.json."""
        try:
            data = json.loads(self.keys_path.read_text(encoding="utf-8"))
            if data.get("img_v2_xor_key") == int(xor_key):
                return
            data["img_v2_xor_key"] = int(xor_key)
            tmp = self.keys_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.keys_path)
        except OSError:
            pass

    def _resolve_dat_candidates(self, img_id: str | None) -> list[str]:
        if not img_id:
            return []
        stem = img_id.strip().lower()
        if stem.endswith(".dat"):
            stem = stem[:-4]

        hd_cands: list[str] = []
        mid_cands: list[str] = []
        thumb_cands: list[str] = []
        seen: set[str] = set()

        def add_name(name: str):
            if name and name not in seen:
                seen.add(name)
                if name.endswith("_h.dat"):
                    hd_cands.append(name)
                elif name.endswith("_t.dat"):
                    thumb_cands.append(name)
                else:
                    mid_cands.append(name)

        def add_stem_variants(s: str):
            s = s.strip().lower()
            if s.endswith(".dat"):
                s = s[:-4]
            for suf in ("_t", "_h"):
                if s.endswith(suf):
                    s = s[: -len(suf)]
                    break
            add_name(f"{s}_h.dat")
            add_name(f"{s}.dat")
            add_name(f"{s}_t.dat")

        try:
            hl = self._ensure_decrypted("hardlink/hardlink.db")
            if hl:
                con = sqlite3.connect(f"file:{hl}?mode=ro", uri=True)
                try:
                    rows = con.execute(
                        "SELECT file_name FROM image_hardlink_info_v4 WHERE md5 = ? ORDER BY type ASC",
                        (stem,),
                    ).fetchall()
                    for (fn,) in rows:
                        if fn:
                            add_name(fn)
                            add_stem_variants(fn)
                finally:
                    con.close()
        except Exception:
            pass

        add_stem_variants(stem)
        return hd_cands + mid_cands + thumb_cands

    def has_hd_image(
        self, chat_username: str, img_md5: str | None, expected_hd_len: int = 0
    ) -> Path | None:
        """Return path to a complete local *_h.dat original image if present on disk."""
        if not img_md5:
            return None
        attach_root = self.db_dir.parent / "msg" / "attach"
        chat_hash = hashlib.md5(chat_username.encode("utf-8")).hexdigest()
        chat_dir = attach_root / chat_hash
        search_roots = [d for d in (chat_dir, attach_root) if d.exists()]
        if not search_roots:
            return None
        hd_cands = [c for c in self._resolve_dat_candidates(img_md5) if c.endswith("_h.dat")]
        for cand in hd_cands:
            for root in search_roots:
                for p in root.rglob(cand):
                    try:
                        sz = p.stat().st_size
                    except OSError:
                        continue
                    if sz < 100:
                        continue
                    if expected_hd_len > 0 and sz < expected_hd_len:
                        continue
                    return p
        return None

    def decrypt_chat_image(
        self, chat_username: str, img_md5: str | None, out_dir: Path
    ) -> str | None:
        """Decrypt a V2 .dat image for chat_username directly from msg/attach/ into out_dir (prefers *_h.dat originals)."""
        if not self.img_aes_key:
            return None
        attach_root = self.db_dir.parent / "msg" / "attach"
        chat_hash = hashlib.md5(chat_username.encode("utf-8")).hexdigest()
        chat_dir = attach_root / chat_hash
        search_roots = [d for d in (chat_dir, attach_root) if d.exists()]
        if not search_roots:
            return None

        target = None
        if img_md5:
            for cand in self._resolve_dat_candidates(img_md5):
                for root in search_roots:
                    matches = [p for p in root.rglob(cand) if p.is_file() and p.stat().st_size > 100]
                    if matches:
                        target = matches[0]
                        break
                if target is not None:
                    break
            if target is None:
                return None
        elif chat_dir.exists():
            dats = sorted(
                [p for p in chat_dir.rglob("*.dat") if p.name.endswith("_h.dat") and p.stat().st_size > 100],
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if not dats:
                dats = sorted(
                    [p for p in chat_dir.rglob("*.dat") if not p.name.endswith("_t.dat") and p.stat().st_size > 100],
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
            if not dats:
                dats = sorted(
                    [p for p in chat_dir.rglob("*.dat") if p.stat().st_size > 100],
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
            if dats:
                target = dats[0]
        if target is None:
            return None

        # Fast-path: reuse already-decrypted file if up-to-date
        target_mtime = target.stat().st_mtime
        for cached_ext in (".jpg", ".png", ".gif"):
            cached = out_dir / f"img_{target.stem}{cached_ext}"
            if cached.is_file() and cached.stat().st_size > 100 and cached.stat().st_mtime >= target_mtime:
                return str(cached)

        raw = target.read_bytes()
        if raw[:6] == b"\x07\x08V2\x08\x07":
            aes_size, xor_size = struct.unpack("<II", raw[6:14])
            if self.img_xor_key is None and xor_size > 0:
                inferred = infer_v2_xor_key_from_dat(raw)
                if inferred is None and attach_root.exists():
                    recent_dats = sorted(
                        (p for p in attach_root.rglob("*.dat") if p.is_file() and p.stat().st_size > 100),
                        key=lambda p: p.stat().st_mtime,
                        reverse=True,
                    )[:10]
                    for dp in recent_dats:
                        try:
                            inferred = infer_v2_xor_key_from_dat(dp.read_bytes())
                        except OSError:
                            inferred = None
                        if inferred is not None:
                            break
                if inferred is not None:
                    self.img_xor_key = inferred
                    self._persist_img_xor_key(inferred)
            if self.img_xor_key is None and xor_size > 0:
                return None
            aes_padded = aes_size + (16 - (aes_size % 16))
            dec = Cipher(algorithms.AES(self.img_aes_key), modes.ECB()).decryptor()
            aes_pt = dec.update(raw[15 : 15 + aes_padded]) + dec.finalize()
            pad_len = aes_pt[-1]
            if 1 <= pad_len <= 16 and aes_pt.endswith(bytes([pad_len]) * pad_len):
                aes_pt = aes_pt[:-pad_len]
            mid = raw[15 + aes_padded : len(raw) - xor_size]
            tail = bytes(b ^ self.img_xor_key for b in raw[len(raw) - xor_size :]) if xor_size > 0 else b""
            img_bytes = aes_pt + mid + tail
        else:
            if self.img_xor_key is None:
                return None
            img_bytes = bytes(b ^ self.img_xor_key for b in raw)

        # Decode WeChat proprietary WXGF (HEVC Annex-B container) directly via ffmpeg — zero screenshots!
        if img_bytes.startswith(b"wxgf"):
            hevc_idx = -1
            for marker in (b"\x00\x00\x00\x01\x40", b"\x00\x00\x00\x01\x42", b"\x00\x00\x00\x01\x26"):
                hevc_idx = img_bytes.find(marker)
                if hevc_idx != -1:
                    break
            if hevc_idx == -1:
                return None
            proc = subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-loglevel",
                    "error",
                    "-f",
                    "hevc",
                    "-i",
                    "pipe:0",
                    "-frames:v",
                    "1",
                    "-f",
                    "image2pipe",
                    "-vcodec",
                    "mjpeg",
                    "-q:v",
                    "2",
                    "pipe:1",
                ],
                input=img_bytes[hevc_idx:],
                capture_output=True,
                timeout=15,
            )
            if proc.returncode != 0 or not proc.stdout:
                return None
            img_bytes = proc.stdout

        if not img_bytes.startswith(
            (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a", b"RIFF")
        ):
            return None

        ext = ".png" if img_bytes.startswith(b"\x89PNG") else (".gif" if img_bytes.startswith(b"GIF8") else ".jpg")
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"img_{target.stem}{ext}"
        out_path.write_bytes(img_bytes)
        return str(out_path)

    def _ensure_decrypted(self, rel_path: str) -> Path | None:
        src = self.db_dir / rel_path
        if not src.exists():
            return None
        wal = Path(str(src) + "-wal")
        mt = (src.stat().st_mtime, wal.stat().st_mtime if wal.exists() else 0.0)
        dst = SHM_DIR / src.name
        if self._mtimes.get(rel_path) == mt and dst.exists():
            return dst
        salt = src.read_bytes()[:16].hex()
        enc_hex = self.salt_map.get(salt)
        if not enc_hex:
            return None
        decrypt_db_with_wal(str(src), dst, bytes.fromhex(enc_hex))
        self._mtimes[rel_path] = mt
        return dst

    def load_contacts(self) -> dict[str, str]:
        p = self._ensure_decrypted("contact/contact.db")
        if not p:
            return {}
        names: dict[str, str] = {}
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        try:
            for tbl in ("stranger", "contact"):
                for u, r, n in con.execute(f"SELECT username, remark, nick_name FROM {tbl}"):
                    if u:
                        names[u] = (r or n or u).strip()
        finally:
            con.close()
        return names

    def list_sessions(self) -> list[dict]:
        p = self._ensure_decrypted("session/session.db")
        if not p:
            return []
        contacts = self.load_contacts()
        rows = []
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        try:
            sql = (
                "SELECT username, unread_count, last_timestamp, summary, last_sender_display_name "
                "FROM SessionTable ORDER BY sort_timestamp DESC"
            )
            for u, unread, ts, summary, last_sender in con.execute(sql):
                if not u:
                    continue
                display = contacts.get(u) or ("文件传输助手" if u == "filehelper" else u)
                rows.append(
                    {
                        "username": u,
                        "name": display,
                        "is_group": u.endswith("@chatroom"),
                        "unread": int(unread or 0),
                        "last_timestamp": int(ts or 0),
                        "summary": str(summary or ""),
                        "last_sender": str(last_sender or ""),
                    }
                )
        finally:
            con.close()
        return rows

    def get_recent_messages(self, chat_username: str, limit: int = 10) -> list[dict]:
        p = self._ensure_decrypted("message/message_0.db")
        if not p:
            return []
        contacts = self.load_contacts()
        tbl = "Msg_" + hashlib.md5(chat_username.encode("utf-8")).hexdigest()
        is_group = chat_username.endswith("@chatroom")
        msgs = []
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        try:
            exists = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tbl,)
            ).fetchone()
            if not exists:
                return []
            id2name = {r[0]: r[1] for r in con.execute("SELECT rowid, user_name FROM Name2Id")}
            sql = (
                f'SELECT local_id, local_type, real_sender_id, create_time, '
                f'WCDB_CT_message_content, message_content, packed_info_data '
                f'FROM "{tbl}" ORDER BY local_id DESC LIMIT ?'
            )
            for lid, ltype, rsid, ctime, ct, content, packed_info in con.execute(sql, (limit,)):
                sender_wxid = id2name.get(rsid, "")
                # Fallback: extract wxid from group message prefix if Name2Id missed
                raw_text = _decode_content(content, int(ct or 0))
                if not sender_wxid and is_group and ":\n" in raw_text:
                    cand = raw_text.split(":\n", 1)[0].strip()
                    if len(cand) <= 64:
                        sender_wxid = cand
                sender_name = contacts.get(sender_wxid, sender_wxid or "未知")
                text, file_name, kind, media_url = _parse_message_text(
                    int(ltype or 0), raw_text, is_group
                )
                hd_length = 0
                if kind == "image":
                    stem = _extract_packed_dat_stem(packed_info)
                    if stem:
                        media_url = stem
                    m_hd = re.search(r'\bhdlength="(\d+)"', raw_text)
                    if m_hd:
                        try:
                            hd_length = int(m_hd.group(1))
                        except ValueError:
                            hd_length = 0
                elif kind == "quote":
                    m_svr = re.search(r"<refermsg>.*?<svrid>(\d+)</svrid>", raw_text, re.S)
                    if "[图片]" in text and m_svr:
                        ref_row = con.execute(
                            f'SELECT packed_info_data FROM "{tbl}" WHERE server_id = ? LIMIT 1',
                            (int(m_svr.group(1)),),
                        ).fetchone()
                        if ref_row:
                            stem = _extract_packed_dat_stem(ref_row[0])
                            if stem:
                                media_url = stem
                    elif m_svr and "#接龙" not in text:
                        ref_row = con.execute(
                            f'SELECT local_type, WCDB_CT_message_content, message_content FROM "{tbl}" WHERE server_id = ? LIMIT 1',
                            (int(m_svr.group(1)),),
                        ).fetchone()
                        if ref_row:
                            ref_raw = _decode_content(ref_row[2], int(ref_row[1] or 0))
                            ref_parsed, _, _, _ = _parse_message_text(int(ref_row[0] or 0), ref_raw, is_group)
                            if ref_parsed.startswith("[卡片/链接] "):
                                ref_parsed = ref_parsed[len("[卡片/链接] "):]
                            if "#接龙" in ref_parsed:
                                head_title = text.split("（引用", 1)[0].strip()
                                text = f"{head_title}（引用接龙：\n{ref_parsed[:8000]}\n）"
                msgs.append(
                    {
                        "local_id": int(lid),
                        "create_time": int(ctime or 0),
                        "sender_wxid": sender_wxid,
                        "sender_name": sender_name,
                        "is_self": (sender_wxid == self.self_wxid) and (chat_username != "filehelper"),
                        "kind": kind,
                        "text": text,
                        "file_name": file_name,
                        "media_url": media_url,
                        "hd_length": hd_length,
                    }
                )
        finally:
            con.close()
        msgs.reverse()
        return msgs
