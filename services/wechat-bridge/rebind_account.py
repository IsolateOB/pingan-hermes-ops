#!/usr/bin/env python3
"""
One-click Docker WeChat account rebind & V2 key extraction tool.

Subcommands:
  status       Non-destructive health check for Docker WeChat, Pelorus, keys, and bridge.
  extract-v2   Zero-ptrace extraction of V2 image AES/XOR keys for the active WeChat process.
  rebind       Clean old account state, start Docker QR, hook passphrase on first scan,
               derive all SQLCipher + V2 keys, verify WCDBReader, and start wechat-bridge.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import re
import shutil

try:
    import pwd
except ImportError:  # Windows local dev/tests
    pwd = None  # type: ignore[assignment]
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BRIDGE_DIR = Path("/home/ubuntu/services/wechat-bridge")
SELKIES_DIR = Path("/home/ubuntu/services/wechat-selkies")
SELKIES_CFG = SELKIES_DIR / "config"
KEYS_PATH = BRIDGE_DIR / "wcdb_keys.json"
CONFIG_PATH = BRIDGE_DIR / "config.json"
SHM_DIR = Path("/dev/shm/wechat-bridge-ro")
PELORUS_TOOL_URL = "http://127.0.0.1:13000/api/pelorus/tool"
BRIDGE_STATUS_URL = "http://127.0.0.1:18790/status"

# Pinned Linux WeChat 4.1.13.29 offsets for zero-ptrace V2 AES key read
SERVICE_CENTER_GLOBAL_OFF = 0xACEF7D0
ACCOUNT_MGR_FIELD_OFF = 0x68
V2_AES_STR_OFF = 0x228
V2_AES_XOR_MASK = bytes.fromhex(
    "109bb0be640bf75181eb93376fff1dcdad42b637ab0b6f276c6f3117607b5fc3"
)


def deobfuscate_v2_aes_key(obf_bytes: bytes) -> tuple[str, str]:
    """XOR-decode 32-byte AccountMgr+0x228 string into (32-char hex ascii, 16-byte key hex)."""
    if len(obf_bytes) != len(V2_AES_XOR_MASK):
        raise ValueError(
            f"Expected {len(V2_AES_XOR_MASK)} obfuscated bytes, got {len(obf_bytes)}"
        )
    decoded = bytes(b ^ m for b, m in zip(obf_bytes, V2_AES_XOR_MASK))
    if not re.fullmatch(rb"[0-9a-f]{32}", decoded):
        raise ValueError(
            f"Decoded V2 key is not 32-char lowercase hex ASCII: {decoded!r}"
        )
    full_ascii = decoded.decode("ascii")
    # Linux WeChat 4.1.13.29 truncates the key buffer to its first 16 ASCII bytes for AES-128-ECB.
    first16_hex = decoded[:16].hex()
    return full_ascii, first16_hex


def _find_wechat_pid_and_base() -> tuple[int, int]:
    pid = None
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            exe = os.readlink(f"/proc/{entry}/exe")
            if exe.endswith("/wechat"):
                pid = int(entry)
                break
        except OSError:
            continue
    if pid is None:
        raise RuntimeError("No running /usr/bin/wechat process found")

    base = None
    for line in Path(f"/proc/{pid}/maps").read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) >= 6 and parts[5].endswith("/wechat"):
            try:
                if int(parts[2], 16) == 0:
                    base = int(parts[0].split("-")[0], 16)
                    break
            except ValueError:
                continue
    if base is None:
        raise RuntimeError(f"Could not find offset=0 PIE base for WeChat PID {pid}")
    return pid, base


def _read_proc_mem(mem, addr: int, size: int) -> bytes:
    mem.seek(addr)
    data = mem.read(size)
    if len(data) != size:
        raise OSError(f"Short read at {hex(addr)}: expected {size}, got {len(data)}")
    return data


def _read_libcpp_string(mem, addr: int) -> bytes:
    hdr = _read_proc_mem(mem, addr, 24)
    b0 = hdr[0]
    if (b0 & 1) == 0:
        ln = b0 >> 1
        return hdr[1 : 1 + ln]
    ln = struct.unpack_from("<Q", hdr, 8)[0]
    ptr = struct.unpack_from("<Q", hdr, 16)[0]
    if ln == 0 or ln > 256 or not (0x10000000 < ptr < 0x7FFFFFFFFFFF):
        raise ValueError(f"Invalid heap std::string header at {hex(addr)} (ln={ln}, ptr={hex(ptr)})")
    return _read_proc_mem(mem, ptr, ln)


def extract_v2_aes_key_from_ram(pid: int) -> tuple[str, str]:
    """Zero-ptrace read of AccountMgr+0x228 from /proc/<pid>/mem."""
    base = None
    for line in Path(f"/proc/{pid}/maps").read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) >= 6 and parts[5].endswith("/wechat"):
            try:
                if int(parts[2], 16) == 0:
                    base = int(parts[0].split("-")[0], 16)
                    break
            except ValueError:
                continue
    if base is None:
        raise RuntimeError(f"Could not locate PIE base for PID {pid}")

    with open(f"/proc/{pid}/mem", "rb") as mem:
        sc = struct.unpack("<Q", _read_proc_mem(mem, base + SERVICE_CENTER_GLOBAL_OFF, 8))[0]
        if not (0x10000000 < sc < 0x7FFFFFFFFFFF):
            raise RuntimeError(f"ServiceCenter* not initialized yet ({hex(sc)})")
        mgr = struct.unpack("<Q", _read_proc_mem(mem, sc + ACCOUNT_MGR_FIELD_OFF, 8))[0]
        if not (0x10000000 < mgr < 0x7FFFFFFFFFFF):
            raise RuntimeError(f"AccountMgr* not initialized yet ({hex(mgr)})")
        obf_bytes = _read_libcpp_string(mem, mgr + V2_AES_STR_OFF)
    return deobfuscate_v2_aes_key(obf_bytes)


def infer_v2_xor_key_from_dir(attach_root: Path) -> int | None:
    """Scan recent .dat files under msg/attach/ to infer the 1-byte V2 XOR key."""
    if not attach_root.exists():
        return None
    from wcdb_reader import infer_v2_xor_key_from_dat

    dats = sorted(
        (p for p in attach_root.rglob("*.dat") if p.is_file() and p.stat().st_size > 100),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:20]
    for dp in dats:
        try:
            k = infer_v2_xor_key_from_dat(dp.read_bytes())
        except OSError:
            k = None
        if k is not None:
            return k
    return None


def build_wcdb_keys_payload(
    db_dir: str,
    salt_to_enc: dict[str, str],
    img_aes_hex: str | None,
    img_xor_key: int | None,
) -> dict:
    """Build JSON structure expected by WCDBReader."""
    payload: dict = {
        "db_dir": db_dir,
        "dbs": dict(salt_to_enc),
    }
    if img_aes_hex:
        payload["img_v2_aes_key_hex"] = img_aes_hex
    if img_xor_key is not None:
        payload["img_v2_xor_key"] = int(img_xor_key)
    return payload


def _get_pelorus_auth() -> str:
    env_file = SELKIES_DIR / ".env"
    user = "wechat"
    pwd_val = ""
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k in ("WECHAT_WEB_PASSWORD", "PASSWORD", "PASSWD"):
                pwd_val = v
            elif k in ("CUSTOM_USER", "WECHAT_WEB_USER"):
                user = v
    return base64.b64encode(f"{user}:{pwd_val}".encode()).decode()


def _pelorus_call(name: str, arguments: dict, timeout: int = 12) -> dict:
    payload = json.dumps({"name": name, "arguments": arguments}).encode("utf-8")
    req = urllib.request.Request(
        PELORUS_TOOL_URL,
        data=payload,
        headers={
            "Authorization": f"Basic {_get_pelorus_auth()}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _get_tracer_pid(pid: int) -> int:
    try:
        for line in Path(f"/proc/{pid}/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("TracerPid:"):
                return int(line.split(":", 1)[1].strip())
    except (OSError, ValueError):
        pass
    return -1


def _chown_ubuntu(path: Path) -> None:
    if pwd is None:
        return
    try:
        pw = pwd.getpwnam("ubuntu")
        os.chown(path, pw.pw_uid, pw.pw_gid)
    except (KeyError, PermissionError, OSError):
        pass


def _write_keys_atomic(path: Path, payload: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    _chown_ubuntu(tmp)
    os.replace(tmp, path)
    os.chmod(path, 0o600)
    _chown_ubuntu(path)


def _find_active_db_dir() -> Path | None:
    if KEYS_PATH.exists():
        try:
            d = Path(json.loads(KEYS_PATH.read_text(encoding="utf-8"))["db_dir"])
            if d.exists():
                return d
        except Exception:
            pass
    xw = SELKIES_CFG / "xwechat_files"
    if xw.exists():
        for cand in sorted(xw.glob("wxid_*/db_storage")):
            if (cand / "message" / "message_0.db").exists():
                return cand
    return None


def _verify_v2_decryption(db_dir: Path, img_aes_hex: str, img_xor: int | None) -> str:
    attach_root = db_dir.parent / "msg" / "attach"
    if not attach_root.exists():
        return "no msg/attach directory yet"
    dats = sorted(
        (p for p in attach_root.rglob("*.dat") if p.is_file() and p.stat().st_size > 100),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not dats:
        return "no .dat files yet"
    if img_xor is None:
        return "xor key not yet inferred (will auto-infer on first chat image)"
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from PIL import Image

    aes_key = bytes.fromhex(img_aes_hex)
    for dp in dats[:5]:
        raw = dp.read_bytes()
        if raw[:6] != b"\x07\x08V2\x08\x07":
            continue
        aes_size, xor_size = struct.unpack("<II", raw[6:14])
        aes_padded = aes_size + (16 - (aes_size % 16))
        dec = Cipher(algorithms.AES(aes_key), modes.ECB()).decryptor()
        aes_pt = dec.update(raw[15 : 15 + aes_padded]) + dec.finalize()
        pad_len = aes_pt[-1]
        if 1 <= pad_len <= 16 and aes_pt.endswith(bytes([pad_len]) * pad_len):
            aes_pt = aes_pt[:-pad_len]
        mid = raw[15 + aes_padded : len(raw) - xor_size]
        tail = bytes(b ^ img_xor for b in raw[len(raw) - xor_size :]) if xor_size > 0 else b""
        img_bytes = aes_pt + mid + tail
        if img_bytes.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a", b"RIFF")):
            with Image.open(io.BytesIO(img_bytes)) as im:
                return f"verified {dp.name} -> {im.format} {im.size}"
    return "no verifiable V2 JPEG/PNG .dat matched"


def cmd_status(_args: argparse.Namespace) -> int:
    docker_out = subprocess.run(
        ["docker", "ps", "-a", "--filter", "name=wechat-selkies-wechat-1", "--format", "{{.Names}}\t{{.Status}}"],
        capture_output=True,
        text=True,
    )
    print("=== DOCKER ===")
    print((docker_out.stdout or docker_out.stderr).strip() or "(none)")

    print("=== PELORUS ===")
    try:
        top = _pelorus_call("look", {})["text"]
        print(top.strip())
    except Exception as e:
        print(f"unavailable: {e}")

    print("=== WECHAT PROC ===")
    try:
        pid, base = _find_wechat_pid_and_base()
        print(f"PID={pid} PIE_base={hex(base)} TracerPid={_get_tracer_pid(pid)}")
    except Exception as e:
        print(f"not running: {e}")

    print("=== KEYS ===")
    if KEYS_PATH.exists():
        try:
            kd = json.loads(KEYS_PATH.read_text(encoding="utf-8"))
            print(
                f"db_dir={kd.get('db_dir')} salts={len(kd.get('dbs', {}))} "
                f"has_img_aes={bool(kd.get('img_v2_aes_key_hex'))} "
                f"img_xor_key={kd.get('img_v2_xor_key')}"
            )
        except Exception as e:
            print(f"unreadable: {e}")
    else:
        print("missing")

    print("=== BRIDGE SERVICE ===")
    svc = subprocess.run(
        ["systemctl", "is-active", "wechat-bridge.service"],
        capture_output=True,
        text=True,
    )
    print(svc.stdout.strip() or svc.stderr.strip())
    try:
        with urllib.request.urlopen(BRIDGE_STATUS_URL, timeout=3) as r:
            print("http_status:", r.read().decode("utf-8"))
    except Exception as e:
        print(f"http_status: unavailable ({e})")
    return 0


def cmd_extract_v2(args: argparse.Namespace) -> int:
    if os.geteuid() != 0:
        raise SystemExit("extract-v2 requires root (sudo) to read /proc/<pid>/mem")

    pid, _base = _find_wechat_pid_and_base()
    full_ascii, img_aes_hex = extract_v2_aes_key_from_ram(pid)
    db_dir = _find_active_db_dir()
    attach_root = (db_dir.parent / "msg" / "attach") if db_dir else None
    img_xor = infer_v2_xor_key_from_dir(attach_root) if attach_root else None

    print(f"PID={pid}")
    print(f"img_v2_aes_full={full_ascii}")
    print(f"img_v2_aes_key_hex={img_aes_hex}")
    print(f"img_v2_xor_key={img_xor}")
    if db_dir:
        print("verify:", _verify_v2_decryption(db_dir, img_aes_hex, img_xor))
    print(f"TracerPid={_get_tracer_pid(pid)}")

    if args.write:
        if not KEYS_PATH.exists():
            raise SystemExit(f"Cannot --write: {KEYS_PATH} does not exist")
        data = json.loads(KEYS_PATH.read_text(encoding="utf-8"))
        data["img_v2_aes_key_hex"] = img_aes_hex
        if img_xor is not None:
            data["img_v2_xor_key"] = int(img_xor)
        _write_keys_atomic(KEYS_PATH, data)
        print(f"Updated {KEYS_PATH}")
    return 0


def _move_or_delete(paths: list[Path], backup_dir: Path | None) -> None:
    if backup_dir is not None:
        backup_dir.mkdir(parents=True, exist_ok=True)
    for p in paths:
        if not p.exists():
            continue
        if backup_dir is not None:
            dst = backup_dir / p.name
            if dst.exists():
                dst = backup_dir / f"{p.name}.{int(time.time())}"
            shutil.move(str(p), str(dst))
            print(f"Backed up {p} -> {dst}")
        else:
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink()
            print(f"Deleted {p}")


def _capture_qr_image(qr_out: Path, win_box: tuple[int, int, int, int] | None) -> None:
    from PIL import Image

    shot = _pelorus_call("screenshot", {}, timeout=15)
    img_b64 = shot.get("image")
    if not img_b64:
        raise RuntimeError("Pelorus screenshot returned empty image")
    raw = base64.b64decode(img_b64)
    qr_out.parent.mkdir(parents=True, exist_ok=True)
    if win_box is not None:
        x, y, w, h = win_box
        pad = 40
        im = Image.open(io.BytesIO(raw))
        left = max(0, x - pad)
        top = max(0, y - pad)
        right = min(im.width, x + w + pad)
        bottom = min(im.height, y + h + pad)
        if right > left and bottom > top:
            im.crop((left, top, right, bottom)).save(qr_out, "PNG")
            return
    qr_out.write_bytes(raw)


def cmd_rebind(args: argparse.Namespace) -> int:
    if os.geteuid() != 0:
        raise SystemExit("rebind requires root (sudo)")

    import wcdb_key_tool
    from wcdb_reader import WCDBReader

    print("[1/7] Stopping wechat-bridge.service and tearing down wechat-selkies...")
    subprocess.run(["systemctl", "stop", "wechat-bridge.service"], check=False)
    subprocess.run(["docker", "compose", "down"], cwd=str(SELKIES_DIR), check=True)

    print("[2/7] Cleaning old account databases, keys, and container profile state...")
    backup_dir = Path(args.backup_dir) if args.backup_dir else None
    targets = [
        BRIDGE_DIR / "state.db",
        BRIDGE_DIR / "state.db-wal",
        BRIDGE_DIR / "state.db-shm",
        BRIDGE_DIR / "wechat_history.sqlite",
        BRIDGE_DIR / "wechat_history.sqlite-wal",
        BRIDGE_DIR / "wechat_history.sqlite-shm",
        KEYS_PATH,
        SHM_DIR,
        SELKIES_CFG / "xwechat_files",
        SELKIES_CFG / ".xwechat",
        SELKIES_CFG / "inbox",
        SELKIES_CFG / "outbox",
        Path("/root/.wcdb-key-tool/wechat-passphrase.json"),
        Path("/home/ubuntu/.wcdb-key-tool/wechat-passphrase.json"),
    ]
    _move_or_delete(targets, backup_dir)
    for d in (SELKIES_CFG / "inbox", SELKIES_CFG / "outbox"):
        d.mkdir(parents=True, exist_ok=True)
        _chown_ubuntu(d)

    print("[3/7] Starting fresh wechat-selkies container and waiting for QR window...")
    subprocess.run(["docker", "compose", "up", "-d"], cwd=str(SELKIES_DIR), check=True)

    win_box = None
    for _ in range(30):
        try:
            top = _pelorus_call("look", {})["text"]
            m = re.search(
                r'#(\d+)\s+"(?:微信|WeChat)"\s+\(wechat\).*?at\s+(\d+),(\d+)\s+size\s+(\d+)x(\d+)',
                top,
            )
            if m:
                win_box = (int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5)))
                break
        except Exception:
            pass
        time.sleep(2.0)
    if win_box is None:
        raise RuntimeError("Timed out waiting for WeChat login window")

    time.sleep(2.5)
    qr_out = Path(args.qr_out)
    _capture_qr_image(qr_out, win_box)
    print(f"\n>>> QR code saved to: {qr_out}")
    print(f">>> Scan this QR code once with the new WeChat account within {args.timeout}s.\n")

    print("[4/7] Arming GDB passphrase breakpoint before scan...")
    pid, _base = _find_wechat_pid_and_base()
    passphrase_hex = wcdb_key_tool.capture_passphrase(pid=pid, timeout=args.timeout)
    wcdb_key_tool.save_passphrase(passphrase_hex)
    print("[+] Passphrase captured on first login!")

    print("[5/7] Waiting for main WeChat window and db_storage files...")
    db_dir = None
    for _ in range(30):
        xw = SELKIES_CFG / "xwechat_files"
        if xw.exists():
            for cand in sorted(xw.glob("wxid_*/db_storage")):
                if (
                    (cand / "contact" / "contact.db").exists()
                    and (cand / "session" / "session.db").exists()
                    and (cand / "message" / "message_0.db").exists()
                ):
                    db_dir = cand
                    break
        if db_dir is not None:
            try:
                top = _pelorus_call("look", {})["text"]
                if re.search(r'"(?:微信|WeChat)"\s+\(wechat\).*?size\s+\d+x\d+', top):
                    break
            except Exception:
                pass
        time.sleep(1.5)
    if db_dir is None:
        raise RuntimeError("Timed out waiting for db_storage SQLite files after login")
    time.sleep(2.0)

    print("[6/7] Deriving SQLCipher DB keys and reading V2 image key from RAM...")
    db_files, salt_to_dbs = wcdb_key_tool.collect_db_files(str(db_dir))
    key_map = wcdb_key_tool._derive_keys_from_passphrase(
        bytes.fromhex(passphrase_hex), db_files, salt_to_dbs
    )
    if not key_map:
        raise RuntimeError("Failed to derive any SQLCipher DB keys from captured passphrase")

    img_aes_hex = None
    try:
        _full_ascii, img_aes_hex = extract_v2_aes_key_from_ram(pid)
        print(f"[+] Extracted V2 image AES key from AccountMgr+0x228: {img_aes_hex}")
    except Exception as e:
        print(f"[!] Warning: could not read V2 AES key yet ({e}); run extract-v2 --write later.")

    img_xor = infer_v2_xor_key_from_dir(db_dir.parent / "msg" / "attach")
    payload = build_wcdb_keys_payload(str(db_dir), key_map, img_aes_hex, img_xor)
    _write_keys_atomic(KEYS_PATH, payload)
    print(f"[+] Saved {len(key_map)} DB keys to {KEYS_PATH}")

    print("[7/7] Smoke-testing WCDBReader & starting bridge...")
    reader = WCDBReader(KEYS_PATH)
    sessions = reader.list_sessions()
    print(f"WCDBReader OK: self_wxid={reader.self_wxid}, sessions={len(sessions)}")
    for s in sessions[:8]:
        print(f"  - {s['name']} ({s['username']}) group={s['is_group']}")
    if CONFIG_PATH.exists():
        cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        print(f"Configured mention_triggers: {cfg.get('mention_triggers')}")

    if not args.no_start_bridge:
        subprocess.run(["systemctl", "start", "wechat-bridge.service"], check=True)
        time.sleep(4.0)
        svc = subprocess.run(
            ["systemctl", "is-active", "wechat-bridge.service"],
            capture_output=True,
            text=True,
        )
        print("wechat-bridge.service:", svc.stdout.strip())
        with urllib.request.urlopen(BRIDGE_STATUS_URL, timeout=5) as r:
            print("bridge /status:", r.read().decode("utf-8"))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Docker WeChat account rebind & V2 key helper")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show Docker, Pelorus, WeChat, keys, and bridge status")

    p_v2 = sub.add_parser("extract-v2", help="Zero-ptrace extraction of V2 image AES/XOR keys")
    p_v2.add_argument("--write", action="store_true", help="Write extracted V2 keys to wcdb_keys.json")

    p_rebind = sub.add_parser("rebind", help="Wipe old account state and rebind a new WeChat account")
    p_rebind.add_argument("--backup-dir", default="", help="Move old state to this directory instead of deleting")
    p_rebind.add_argument("--qr-out", default="/tmp/wechat_login_qr.png", help="Path to save login QR PNG")
    p_rebind.add_argument("--timeout", type=int, default=300, help="Seconds to wait for QR scan & passphrase")
    p_rebind.add_argument("--no-start-bridge", action="store_true", help="Leave wechat-bridge.service stopped")

    args = parser.parse_args()
    if args.cmd == "status":
        return cmd_status(args)
    if args.cmd == "extract-v2":
        return cmd_extract_v2(args)
    if args.cmd == "rebind":
        return cmd_rebind(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
