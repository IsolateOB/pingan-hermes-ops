#!/usr/bin/env python3
"""Pure-HTTP CLI for lingbi.chat (REST + SSE).

Supports password login, enterprise account selection, context inspection,
SSE sample drafting & follow-up revision, batch employee article generation,
article assignment, and enterprise inspiration distribution.

Run on Windows with:
    uv run --no-project --with httpx python lingbi_cli.py --help
"""

from __future__ import annotations

import argparse
import concurrent.futures
import html.parser
import ipaddress
import json
import mimetypes
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import httpx

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

SKILL_DIR = Path(__file__).resolve().parent.parent
DEFAULT_BASE_URL = "https://lingbi.chat"
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
FAKEIP_NET = ipaddress.ip_network("198.18.0.0/15")
KNOWN_SSE_EVENTS = {"start", "delta", "message", "success", "error", "done"}
TERMINAL_SSE_EVENTS = {"done", "error"}


def load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def is_hermes_profile() -> bool:
    hermes_home = os.environ.get("HERMES_HOME")
    if not hermes_home:
        return False
    try:
        return Path(hermes_home).resolve().parent.name == "profiles"
    except OSError:
        return False


def profile_mode_label() -> str:
    return "isolated_profile" if is_hermes_profile() else "shared_root"


def default_state_dir() -> Path:
    env_dir = os.environ.get("LINGBI_STATE_DIR")
    if env_dir:
        return Path(env_dir)
    if is_hermes_profile():
        return Path(os.environ["HERMES_HOME"]).resolve() / "lingbi"
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        return Path(local_app) / "lingbi-cli"
    return Path.home() / ".config" / "lingbi-cli"


def default_session_path() -> Path:
    env_path = os.environ.get("LINGBI_SESSION_FILE")
    if env_path:
        return Path(env_path)
    return default_state_dir() / "session.json"


def default_bindings_path() -> Path:
    env_path = os.environ.get("LINGBI_BINDINGS_FILE")
    if env_path:
        return Path(env_path)
    return default_state_dir() / "bindings.json"


def resolve_bindings_path(args: argparse.Namespace) -> Path:
    return Path(args.bindings_file) if getattr(args, "bindings_file", None) else default_bindings_path()


def _chmod_private_dir(path: Path) -> None:
    if os.name == "posix" and (is_hermes_profile() or path.name == "lingbi"):
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass


def _chmod_private_file(path: Path) -> None:
    if os.name == "posix":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def die(msg: str, code: int = 1) -> None:
    print(f"[ERROR] {msg}", file=sys.stderr)
    raise SystemExit(code)


def parse_csv_ints(value: str | None) -> list[int]:
    if not value:
        return []
    out: list[int] = []
    for part in value.split(","):
        p = part.strip()
        if p:
            out.append(int(p))
    return out


def parse_targets(value: str | None) -> list[dict[str, Any]]:
    if not value:
        return []
    targets: list[dict[str, Any]] = []
    for part in value.split(","):
        p = part.strip()
        if not p:
            continue
        if ":" not in p:
            die(f"Invalid --targets entry '{p}'. Expected format: employee_user_id:persona_id")
        uid_s, pid_s = p.split(":", 1)
        targets.append({"employee_user_id": int(uid_s.strip()), "persona_id": pid_s.strip()})
    return targets


def read_text_arg(text: str | None, file_path: str | None, label: str) -> str:
    if text is not None and file_path is not None:
        die(f"Specify either inline {label} or its file argument, not both.")
    if file_path is not None:
        return Path(file_path).read_text(encoding="utf-8")
    return text or ""


def load_sample_file(path: str | None, title: str | None, content: str | None, content_file: str | None) -> tuple[str, str]:
    s_title = title or ""
    s_content = content if content is not None else ""
    if content_file:
        s_content = Path(content_file).read_text(encoding="utf-8")
    if path:
        obj = json.loads(Path(path).read_text(encoding="utf-8"))
        if not title:
            s_title = str(obj.get("title", ""))
        if content is None and not content_file:
            s_content = str(obj.get("content", ""))
    return s_title, s_content


def extract_api_error(resp: httpx.Response) -> str:
    try:
        j = resp.json()
    except Exception:
        return f"HTTP {resp.status_code}: {resp.text[:300]}"
    err = j.get("error") if isinstance(j, dict) else None
    if isinstance(err, dict):
        msg = err.get("message") or err.get("code") or f"HTTP {resp.status_code}"
        details = err.get("details")
        if details:
            return f"HTTP {resp.status_code} {msg} | details={json.dumps(details, ensure_ascii=False)}"
        return f"HTTP {resp.status_code} {msg}"
    return f"HTTP {resp.status_code}: {json.dumps(j, ensure_ascii=False)[:300]}"


class LingbiSession:
    def __init__(self, session_path: Path, base_url: str | None = None, timeout: float = 30.0):
        self.session_path = session_path
        self.data: dict[str, Any] = {}
        if session_path.is_file():
            try:
                self.data = json.loads(session_path.read_text(encoding="utf-8"))
            except Exception:
                self.data = {}
        self.base_url = (base_url or self.data.get("base_url") or os.environ.get("LINGBI_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout
        self.client = httpx.Client(
            base_url=self.base_url,
            headers={"User-Agent": DEFAULT_UA},
            timeout=timeout,
            follow_redirects=True,
        )
        refresh_cookie = self.data.get("refresh_cookie")
        if refresh_cookie:
            self.client.cookies.set("quill_refresh", refresh_cookie, domain=urlparse(self.base_url).hostname or "")

    def close(self) -> None:
        self.client.close()

    def save(self) -> None:
        self.session_path.parent.mkdir(parents=True, exist_ok=True)
        _chmod_private_dir(self.session_path.parent)
        self.data["base_url"] = self.base_url
        refresh_val = self.client.cookies.get("quill_refresh")
        if refresh_val:
            self.data["refresh_cookie"] = refresh_val
        self.session_path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        _chmod_private_file(self.session_path)

    def delete_session_file(self) -> bool:
        if self.session_path.is_file():
            self.session_path.unlink()
            return True
        return False

    def _auth_headers(self) -> dict[str, str]:
        tok = self.data.get("access_token")
        return {"Authorization": f"Bearer {tok}"} if tok else {}

    def _send_with_retry(self, method: str, path: str, retries: int = 2, **kwargs: Any) -> httpx.Response:
        idempotent = method.upper() in ("GET", "HEAD")
        attempts = retries + 1 if idempotent else 2
        last_err: Exception | None = None
        for i in range(attempts):
            try:
                return self.client.request(method, path, **kwargs)
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout) as e:
                last_err = e
                if i < attempts - 1 and (idempotent or isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout))):
                    time.sleep(0.5 * (i + 1))
                    continue
                raise
        raise last_err  # pragma: no cover

    def refresh(self, persist: bool = True) -> dict[str, Any]:
        if not self.client.cookies.get("quill_refresh"):
            die("No refresh cookie available. Run 'login' first.")
        r = self._send_with_retry("POST", "/api/v1/auth/refresh")
        if r.status_code != 200:
            die(f"Token refresh failed: {extract_api_error(r)}")
        payload = r.json()
        d = payload.get("data") or {}
        access_token = d.get("access_token")
        if not access_token:
            die("Token refresh returned no access_token.")
        expires_in = int(d.get("expires_in", 900))
        self.data["access_token"] = access_token
        self.data["expires_at"] = int(time.time()) + expires_in
        if persist:
            self.save()
        return {"expires_in": expires_in, "expires_at": self.data["expires_at"]}

    def ensure_token(self) -> None:
        if not self.data.get("access_token"):
            if self.client.cookies.get("quill_refresh"):
                self.refresh(persist=True)
            else:
                mode = profile_mode_label()
                if is_hermes_profile():
                    die(
                        f"Not logged in (profile_mode={mode}, session_file={self.session_path}). "
                        "In iLink DM, ask the user for their own lingbi.chat phone and password and run 'login' "
                        "(do NOT use the admin account)."
                    )
                die(f"Not logged in (profile_mode={mode}, session_file={self.session_path}). Run 'login' first.")
        elif int(self.data.get("expires_at", 0)) - int(time.time()) < 60:
            if self.client.cookies.get("quill_refresh"):
                self.refresh(persist=True)

    def api(self, method: str, path: str, auth: bool = True, **kwargs: Any) -> Any:
        if auth:
            self.ensure_token()
        headers = dict(kwargs.pop("headers", {}) or {})
        if auth:
            headers.update(self._auth_headers())
        r = self._send_with_retry(method, path, headers=headers, **kwargs)
        if auth and r.status_code == 401 and self.client.cookies.get("quill_refresh"):
            self.refresh(persist=True)
            headers.update(self._auth_headers())
            r = self._send_with_retry(method, path, headers=headers, **kwargs)
        if r.status_code >= 400:
            die(extract_api_error(r))
        j = r.json()
        if isinstance(j, dict) and j.get("success") is False:
            die(extract_api_error(r))
        return j.get("data") if isinstance(j, dict) and "data" in j else j

    def sse(self, path: str, body: dict[str, Any], timeout: float = 180.0, progress: bool = True) -> dict[str, str]:
        self.ensure_token()
        headers = {
            **self._auth_headers(),
            "Accept": "text/event-stream",
            "Content-Type": "application/json",
        }
        retried = False
        while True:
            with self.client.stream("POST", path, json=body, headers=headers, timeout=timeout) as r:
                if r.status_code == 401 and not retried and self.client.cookies.get("quill_refresh"):
                    retried = True
                    self.refresh(persist=True)
                    headers.update(self._auth_headers())
                    continue
                if r.status_code >= 400:
                    raw = r.read().decode("utf-8", "ignore")
                    msg = raw[:400]
                    try:
                        ej = json.loads(raw)
                        err = ej.get("error") or {}
                        msg = err.get("message") or ej.get("message") or ej.get("detail") or msg
                    except Exception:
                        pass
                    if r.status_code == 403:
                        msg = f"没有可用生成次数或权限不足 (403): {msg}"
                    die(f"SSE HTTP {r.status_code}: {msg}")

                title = ""
                content = ""
                draft_id: str | None = None
                saw_success = False
                err_msg: str | None = None
                event_name = ""
                data_lines: list[str] = []
                last_len = 0

                def flush_event() -> bool:
                    nonlocal title, content, draft_id, saw_success, err_msg, event_name, data_lines, last_len
                    if not event_name and not data_lines:
                        return False
                    ev = event_name or "message"
                    raw_data = "\n".join(data_lines)
                    event_name = ""
                    data_lines = []
                    if ev not in KNOWN_SSE_EVENTS:
                        return False
                    payload: dict[str, Any] = {}
                    if raw_data:
                        try:
                            payload = json.loads(raw_data)
                        except Exception:
                            payload = {}
                    if isinstance(payload, dict) and isinstance(payload.get("draft_id"), str) and payload["draft_id"].strip():
                        draft_id = payload["draft_id"].strip()
                    if ev == "error":
                        err_obj = payload.get("error") if isinstance(payload, dict) else None
                        if isinstance(err_obj, dict):
                            details = err_obj.get("details") if isinstance(err_obj.get("details"), dict) else {}
                            err_msg = str(err_obj.get("message") or details.get("reason") or "生成失败")
                        else:
                            err_msg = str(payload.get("message") or raw_data[:200] or "生成失败")
                        return True
                    if ev in ("delta", "message", "success"):
                        inner = payload.get("data") if ev == "message" and isinstance(payload.get("data"), dict) else payload
                        if isinstance(inner, dict):
                            if isinstance(inner.get("title"), str):
                                title = inner["title"]
                            if isinstance(inner.get("content"), str):
                                content = inner["content"]
                        if ev == "delta":
                            if progress and len(content) - last_len >= 120:
                                last_len = len(content)
                                print(f"[SSE] delta len={len(content)} title={title[:30]!r}", file=sys.stderr)
                        else:
                            saw_success = True
                            if progress:
                                print(f"[SSE] {ev} len={len(content)} title={title[:40]!r}", file=sys.stderr)
                    elif ev == "done" and not saw_success and content.strip():
                        saw_success = True
                        if progress:
                            print(f"[SSE] done len={len(content)} title={title[:40]!r}", file=sys.stderr)
                    return ev in TERMINAL_SSE_EVENTS

                for line in r.iter_lines():
                    if line == "":
                        if flush_event():
                            break
                    elif line.startswith(":"):
                        continue
                    elif line.startswith("event:"):
                        event_name = line[6:].strip()
                    elif line.startswith("data:"):
                        data_lines.append(line[5:].lstrip())
                else:
                    flush_event()

                if err_msg:
                    die(f"SSE error: {err_msg}")
                if not saw_success:
                    die("SSE stream ended before receiving 'success' event.")
                out: dict[str, str] = {"title": title, "content": content}
                if draft_id:
                    out["draft_id"] = draft_id
                return out


def select_account_from_list(
    accounts: list[dict[str, Any]],
    account_name: str | None,
    account_id: int | None,
    company_id: int | None,
) -> dict[str, Any]:
    if account_id is not None:
        for a in accounts:
            if int(a.get("id", -1)) == account_id:
                return a
        die(f"No account matched account_id={account_id}. Available: {accounts}")
    if company_id is not None:
        for a in accounts:
            if a.get("company_id") is not None and int(a["company_id"]) == company_id:
                return a
        die(f"No account matched company_id={company_id}. Available: {accounts}")
    if account_name:
        target = account_name.strip().lower()
        for a in accounts:
            label = (a.get("company_name") or a.get("account_label") or "").lower()
            if label == target:
                return a
        for a in accounts:
            label = (a.get("company_name") or a.get("account_label") or "").lower()
            if target in label:
                return a
        die(f"No account matched '{account_name}'. Available: {accounts}")
    if len(accounts) == 1:
        return accounts[0]
    die(
        "Multiple accounts available; specify --account, --account-id, or --company-id. "
        f"Available: {json.dumps(accounts, ensure_ascii=False)}"
    )


def build_sample_base(args: argparse.Namespace) -> dict[str, Any]:
    fav_ids = parse_csv_ints(getattr(args, "favorite_ids", None))[:2]
    return {
        "source_topic_id": args.source_topic_id,
        "source_topic_title": args.source_topic_title,
        "source_topic_content": read_text_arg(
            getattr(args, "source_topic_content", None),
            getattr(args, "source_topic_content_file", None),
            "--source-topic-content",
        ) or None,
        "prompt_id": args.prompt_id,
        "first_employee_user_id": args.first_employee_user_id,
        "first_persona_id": str(args.first_persona_id),
        "favorite_ids": fav_ids,
    }


def add_sample_base_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--first-employee-user-id", type=int, required=True)
    p.add_argument("--first-persona-id", required=True)
    p.add_argument("--source-topic-id", type=int, default=None)
    p.add_argument("--source-topic-title", default=None)
    p.add_argument("--source-topic-content", default=None)
    p.add_argument("--source-topic-content-file", default=None)
    p.add_argument("--prompt-id", type=int, default=None)
    p.add_argument("--favorite-ids", default=None, help="Comma-separated favorite IDs (max 2)")


def cmd_check_network(args: argparse.Namespace) -> None:
    base_url = (args.base_url or os.environ.get("LINGBI_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
    host = urlparse(base_url).hostname or "lingbi.chat"
    ips: list[str] = []
    fakeip = False
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        ips = sorted({info[4][0] for info in infos})
        for ip in ips:
            try:
                if ipaddress.ip_address(ip) in FAKEIP_NET:
                    fakeip = True
            except ValueError:
                pass
    except Exception as e:
        die(f"DNS lookup failed for {host}: {e}")

    status_code = None
    http_err = None
    try:
        with httpx.Client(timeout=10.0, follow_redirects=True, headers={"User-Agent": DEFAULT_UA}) as c:
            r = c.get(base_url + "/")
            status_code = r.status_code
    except Exception as e:
        http_err = str(e)

    result = {
        "host": host,
        "base_url": base_url,
        "resolved_ips": ips,
        "is_fake_ip": fakeip,
        "http_status": status_code,
        "http_error": http_err,
    }
    print_json(result)
    if fakeip:
        print(
            "[WARN] Resolved IP is in 198.18.0.0/15 (proxy Fake-IP). "
            "Add lingbi.chat to router DIRECT rules to avoid TLS timeouts.",
            file=sys.stderr,
        )
    if http_err or status_code != 200:
        raise SystemExit(2)


def cmd_login(args: argparse.Namespace) -> None:
    phone = args.phone or os.environ.get("LINGBI_PHONE")
    password = args.password or os.environ.get("LINGBI_PASSWORD")
    account_name = args.account or os.environ.get("LINGBI_ACCOUNT")
    if not phone or not password:
        die("Missing credentials. Provide --phone/--password or set LINGBI_PHONE and LINGBI_PASSWORD.")

    sess = LingbiSession(Path(args.session_file) if args.session_file else default_session_path(), args.base_url)
    try:
        r = sess._send_with_retry(
            "POST",
            "/api/v1/auth/login",
            data={"username": phone, "password": password},
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        if r.status_code >= 400:
            die(f"Login failed: {extract_api_error(r)}")
        payload = r.json()
        data = payload.get("data") or {}
        selected_account = None

        if data.get("status") == "account_selection_required":
            accounts = data.get("accounts") or []
            selected_account = select_account_from_list(accounts, account_name, args.account_id, args.company_id)
            sr = sess.client.post(
                "/api/v1/auth/select-account",
                json={"selection_token": data["selection_token"], "account_id": selected_account["id"]},
            )
            if sr.status_code >= 400:
                die(f"Account selection failed: {extract_api_error(sr)}")
            data = (sr.json() or {}).get("data") or {}

        access_token = data.get("access_token")
        if not access_token:
            die("Login flow did not return access_token.")
        expires_in = int(data.get("expires_in", 900))
        user = data.get("user") or {}
        sess.data = {
            "base_url": sess.base_url,
            "access_token": access_token,
            "expires_at": int(time.time()) + expires_in,
            "user": user,
            "account": selected_account,
        }
        has_refresh = bool(sess.client.cookies.get("quill_refresh"))
        if not args.no_save_session:
            sess.save()

        binding_summary: dict[str, Any] = {
            "default_persona_id": None,
            "bound_personas": [],
            "needs_default_selection": False,
        }
        bindings_path = resolve_bindings_path(args)
        if not args.no_save_session:
            try:
                sync_res = _sync_account_bindings(sess, bindings_path, user_info=user)
                binding_summary = {
                    "default_persona_id": sync_res.get("default_persona_id"),
                    "bound_personas": sync_res.get("personas", []),
                    "needs_default_selection": sync_res.get("needs_default_selection", False),
                }
            except SystemExit:
                binding_summary["sync_warning"] = "persona sync exited unexpectedly"
            except Exception as exc:
                binding_summary["sync_warning"] = str(exc)

        print_json({
            "status": "authenticated",
            "profile_mode": profile_mode_label(),
            "saved_session": not args.no_save_session,
            "session_file": str(sess.session_path) if not args.no_save_session else None,
            "bindings_file": str(bindings_path) if not args.no_save_session else None,
            "has_refresh_cookie": has_refresh,
            "expires_in": expires_in,
            "user_id": user.get("id"),
            "phone": user.get("phone"),
            "company_id": user.get("company_id"),
            "company_role": user.get("company_role"),
            "account_label": (selected_account or {}).get("account_label") or (selected_account or {}).get("company_name"),
            "is_vip_active": user.get("is_vip_active"),
            "is_company_vip": user.get("is_company_vip"),
            **binding_summary,
        })
    finally:
        sess.close()


def with_session(args: argparse.Namespace, fn: Callable[[LingbiSession], None]) -> None:
    sess = LingbiSession(
        Path(args.session_file) if args.session_file else default_session_path(),
        args.base_url,
        timeout=getattr(args, "timeout", 30.0),
    )
    try:
        fn(sess)
    finally:
        sess.close()


def cmd_whoami(args: argparse.Namespace) -> None:
    def run(sess: LingbiSession) -> None:
        me = sess.api("GET", "/api/v1/auth/me")
        accounts = sess.api("GET", "/api/v1/auth/accounts")
        print_json({"user": me, "accounts": accounts.get("accounts", []) if isinstance(accounts, dict) else accounts})
    with_session(args, run)


def cmd_refresh(args: argparse.Namespace) -> None:
    def run(sess: LingbiSession) -> None:
        res = sess.refresh(persist=True)
        print_json({"status": "refreshed", **res})
    with_session(args, run)


def cmd_switch_account(args: argparse.Namespace) -> None:
    def run(sess: LingbiSession) -> None:
        d = sess.api("POST", "/api/v1/auth/switch-account", json={"account_id": args.account_id})
        if isinstance(d, dict) and d.get("access_token"):
            expires_in = int(d.get("expires_in", 900))
            sess.data["access_token"] = d["access_token"]
            sess.data["expires_at"] = int(time.time()) + expires_in
            if d.get("user"):
                sess.data["user"] = d["user"]
            sess.save()
        user = (d or {}).get("user") if isinstance(d, dict) else {}
        binding_summary: dict[str, Any] = {}
        try:
            sync_res = _sync_account_bindings(sess, resolve_bindings_path(args), user_info=user or None)
            binding_summary = {
                "default_persona_id": sync_res.get("default_persona_id"),
                "bound_personas": sync_res.get("personas", []),
                "needs_default_selection": sync_res.get("needs_default_selection", False),
            }
        except SystemExit:
            binding_summary["sync_warning"] = "persona sync exited unexpectedly"
        except Exception as exc:
            binding_summary["sync_warning"] = str(exc)
        print_json({
            "status": "switched",
            "profile_mode": profile_mode_label(),
            "user_id": (user or {}).get("id"),
            "company_id": (user or {}).get("company_id"),
            "company_role": (user or {}).get("company_role"),
            **binding_summary,
        })
    with_session(args, run)


def cmd_logout(args: argparse.Namespace) -> None:
    def run(sess: LingbiSession) -> None:
        status = None
        if sess.data.get("access_token") or sess.client.cookies.get("quill_refresh"):
            r = sess.client.post("/api/v1/auth/logout", headers=sess._auth_headers())
            status = r.status_code
        removed = sess.delete_session_file()
        print_json({"status": "logged_out", "http_status": status, "session_removed": removed})
    with_session(args, run)


def cmd_simple_get(path: str) -> Callable[[argparse.Namespace], None]:
    def handler(args: argparse.Namespace) -> None:
        with_session(args, lambda sess: print_json(sess.api("GET", path)))
    return handler


def cmd_topics(args: argparse.Namespace) -> None:
    params: dict[str, Any] = {"page": args.page, "page_size": args.page_size}
    if args.keyword:
        params["keyword"] = args.keyword
    with_session(args, lambda sess: print_json(sess.api("GET", "/api/v1/company/topics", params=params)))


_IMAGE_EXT_BY_MIME = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/bmp": ".bmp",
}


def _detect_image_meta(path: Path, data: bytes) -> tuple[str, str]:
    if not data:
        die(f"Image file is empty: {path}")
    mime: str | None = None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif data.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    elif data[:6] in (b"GIF87a", b"GIF89a"):
        mime = "image/gif"
    elif len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        mime = "image/webp"
    elif data.startswith(b"BM"):
        mime = "image/bmp"
    else:
        guessed, _ = mimetypes.guess_type(path.name)
        if guessed and guessed.startswith("image/"):
            mime = guessed
    if not mime:
        die(f"Unsupported or unrecognized image file: {path} (expected PNG/JPEG/WEBP/GIF/BMP)")
    ext = _IMAGE_EXT_BY_MIME.get(mime, path.suffix.lower() or ".jpg")
    name = path.name
    if not path.suffix or (path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}):
        name = f"{path.stem or 'image'}{ext}"
    return name, mime


def cmd_images(args: argparse.Namespace) -> None:
    params = {"page": args.page, "page_size": args.page_size}
    with_session(args, lambda sess: print_json(sess.api("GET", "/api/v1/company/images", params=params)))


def _fetch_chat_originals_from_bridge(
    chat: str,
    *,
    bridge_url: str = "http://127.0.0.1:18790",
    limit: int = 60,
    sender: str = "",
    hours: float = 24.0,
    burst_only: bool = True,
    timeout: float = 150.0,
) -> dict[str, Any]:
    url = bridge_url.rstrip("/") + "/images/fetch-originals"
    body = {
        "chat": chat,
        "limit": limit,
        "sender": sender,
        "hours": hours,
        "burst_only": burst_only,
        "fetch_originals": True,
    }
    try:
        r = httpx.post(url, json=body, timeout=timeout)
    except Exception as e:
        die(f"Failed to contact local WeChat bridge at {url}: {e}")
    if r.status_code >= 400:
        die(f"Bridge /images/fetch-originals HTTP {r.status_code}: {r.text[:400]}")
    data = r.json()
    if not isinstance(data, dict) or not data.get("ok"):
        die(f"Bridge /images/fetch-originals failed: {json.dumps(data, ensure_ascii=False)[:400]}")
    return data


def _upload_image_paths_chunked(
    sess: LingbiSession,
    file_paths: list[Path],
    *,
    max_files_per_batch: int = 3,
    max_bytes_per_batch: int = 18 * 1024 * 1024,
) -> list[Any]:
    prepared: list[tuple[str, bytes, str]] = []
    for p in file_paths:
        if not p.is_file():
            die(f"File not found: {p}")
        data = p.read_bytes()
        upload_name, mime = _detect_image_meta(p, data)
        prepared.append((upload_name, data, mime))

    batches: list[list[tuple[str, bytes, str]]] = []
    cur_batch: list[tuple[str, bytes, str]] = []
    cur_bytes = 0
    for item in prepared:
        item_sz = len(item[1])
        if cur_batch and (
            len(cur_batch) >= max_files_per_batch or cur_bytes + item_sz > max_bytes_per_batch
        ):
            batches.append(cur_batch)
            cur_batch = []
            cur_bytes = 0
        cur_batch.append(item)
        cur_bytes += item_sz
    if cur_batch:
        batches.append(cur_batch)

    merged: list[Any] = []
    for batch in batches:
        files_arg = [("files", item) for item in batch]
        res = sess.api("POST", "/api/v1/company/images", files=files_arg, timeout=180.0)
        if isinstance(res, list):
            merged.extend(res)
        elif res is not None:
            merged.append(res)
    return merged


def cmd_upload_images(args: argparse.Namespace) -> None:
    from_chat = (getattr(args, "from_chat", "") or "").strip()
    raw_files = list(getattr(args, "files", []) or [])
    if not from_chat and not raw_files:
        die("Provide image file paths or --from-chat <chat_name>.")

    bridge_meta: dict[str, Any] | None = None
    if from_chat:
        bridge_meta = _fetch_chat_originals_from_bridge(
            from_chat,
            bridge_url=getattr(args, "bridge_url", "http://127.0.0.1:18790"),
            limit=int(getattr(args, "limit", 60) or 60),
            sender=str(getattr(args, "sender", "") or ""),
            hours=float(getattr(args, "hours", 24.0) or 24.0),
            burst_only=not bool(getattr(args, "all_recent", False)),
        )
        raw_files = list(bridge_meta.get("paths") or [])
        if getattr(args, "dry_run", False):
            print_json(bridge_meta)
            return
        if not raw_files:
            print_json({**bridge_meta, "uploaded": []})
            return

    paths = [Path(p) for p in raw_files]

    def run(sess: LingbiSession) -> None:
        uploaded = _upload_image_paths_chunked(sess, paths)
        if bridge_meta is not None:
            print_json(
                {
                    "chat": bridge_meta.get("chat"),
                    "total": bridge_meta.get("total", len(paths)),
                    "originals_count": bridge_meta.get("originals_count", 0),
                    "compressed_only_count": bridge_meta.get("compressed_only_count", 0),
                    "hydration": bridge_meta.get("hydration"),
                    "uploaded_count": len(uploaded),
                    "uploaded": uploaded,
                    "images": bridge_meta.get("images", []),
                }
            )
        else:
            print_json(uploaded)

    with_session(args, run)


def cmd_delete_image(args: argparse.Namespace) -> None:
    def run(sess: LingbiSession) -> None:
        res = sess.api("DELETE", f"/api/v1/company/images/{args.image_id}")
        print_json({"deleted": True, "image_id": args.image_id, "result": res})
    with_session(args, run)


def cmd_list_productions(args: argparse.Namespace) -> None:
    params: dict[str, Any] = {"page": args.page, "page_size": args.page_size}
    if args.keyword:
        params["keyword"] = args.keyword
    with_session(args, lambda sess: print_json(sess.api("GET", "/api/v1/company/content-productions", params=params)))


def cmd_get_production(args: argparse.Namespace) -> None:
    with_session(args, lambda sess: print_json(sess.api("GET", f"/api/v1/company/content-productions/{args.production_id}")))


def cmd_generate_sample(args: argparse.Namespace) -> None:
    body = build_sample_base(args)
    def run(sess: LingbiSession) -> None:
        res = sess.sse("/api/v1/company/content-productions/sample/generate", body, timeout=args.timeout)
        if args.out:
            Path(args.out).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        print_json(res)
    with_session(args, run)


def cmd_followup_sample(args: argparse.Namespace) -> None:
    prev_title, prev_content = load_sample_file(args.sample_file, args.previous_title, args.previous_content, args.previous_content_file)
    if not prev_content:
        die("Provide previous sample content via --sample-file or --previous-content/--previous-content-file.")
    body = {
        **build_sample_base(args),
        "message": args.message,
        "previous_ai_title": prev_title or None,
        "previous_ai_content": prev_content,
    }
    def run(sess: LingbiSession) -> None:
        res = sess.sse("/api/v1/company/content-productions/sample/follow-up", body, timeout=args.timeout)
        if args.out:
            Path(args.out).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        print_json(res)
    with_session(args, run)


def cmd_create_production(args: argparse.Namespace) -> None:
    s_title, s_content = load_sample_file(args.sample_file, args.sample_title, args.sample_content, args.sample_content_file)
    if not s_title or not s_content:
        die("Both sample title and sample content are required.")
    body = {**build_sample_base(args), "sample_title": s_title, "sample_content": s_content}
    with_session(args, lambda sess: print_json(sess.api("POST", "/api/v1/company/content-productions", json=body)))


def _sanitize_filename_part(text: str, max_len: int = 48) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\u201c\u201d\u2018\u2019\r\n\t]+', "", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._")
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(" ._")
    return cleaned or "未命名"


def _export_production_articles(
    prod: dict[str, Any],
    out_dir: Path,
    article_ids_filter: set[int] | None = None,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        try:
            os.chmod(out_dir, 0o755)
        except OSError:
            pass
    articles = prod.get("articles") or []
    selected = [
        a for a in articles
        if (article_ids_filter is None or int(a["id"]) in article_ids_filter)
        and (a.get("content") or "").strip()
    ]
    used_names: set[str] = set()
    exported: list[dict[str, Any]] = []
    media_lines: list[str] = []
    for a in selected:
        persona = _sanitize_filename_part(str(a.get("persona_name") or a.get("employee_display_name") or "未命名人设"), max_len=32)
        title_raw = str(a.get("title") or "无标题").strip()
        title_safe = _sanitize_filename_part(title_raw, max_len=48)
        fname = f"{persona}_{title_safe}.txt"
        if fname in used_names:
            fname = f"{persona}_{title_safe}_{a['id']}.txt"
        used_names.add(fname)
        fpath = out_dir / fname
        text = f"{title_raw}\n\n{(a.get('content') or '').strip()}\n"
        fpath.write_text(text, encoding="utf-8")
        if os.name == "posix":
            try:
                os.chmod(fpath, 0o644)
            except OSError:
                pass
        abs_str = str(fpath.resolve())
        exported.append({
            "article_id": a["id"],
            "employee": a.get("employee_display_name"),
            "persona": a.get("persona_name"),
            "title": title_raw,
            "path": abs_str,
            "bytes": fpath.stat().st_size,
        })
        media_lines.append(f"MEDIA:{abs_str}")
    return {
        "production_id": prod.get("id"),
        "out_dir": str(out_dir.resolve()),
        "count": len(exported),
        "files": exported,
        "media_lines": media_lines,
    }


def _stream_article_sse(base_url: str, token: str, production_id: int, article_id: int, timeout: float) -> dict[str, Any]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "text/event-stream",
        "Content-Type": "application/json",
        "User-Agent": DEFAULT_UA,
    }
    title, content, saw_success, err_msg = "", "", False, None
    ev, data_lines = "", []
    with httpx.Client(base_url=base_url, timeout=timeout, follow_redirects=True) as c:
        with c.stream(
            "POST",
            f"/api/v1/company/content-productions/{production_id}/articles/{article_id}/regenerate",
            json={},
            headers=headers,
        ) as r:
            if r.status_code >= 400:
                return {"article_id": article_id, "ok": False, "error": f"HTTP {r.status_code}: {r.read().decode('utf-8', 'ignore')[:200]}"}

            def flush() -> bool:
                nonlocal title, content, saw_success, err_msg, ev, data_lines
                if not ev and not data_lines:
                    return False
                name = ev
                raw = "\n".join(data_lines)
                ev, data_lines = "", []
                if name not in KNOWN_SSE_EVENTS:
                    return False
                try:
                    payload = json.loads(raw) if raw else {}
                except Exception:
                    payload = {}
                if name == "error":
                    err_msg = str(payload.get("message") or "生成失败")
                    return True
                if name in ("delta", "success"):
                    if isinstance(payload.get("title"), str):
                        title = payload["title"]
                    if isinstance(payload.get("content"), str):
                        content = payload["content"]
                    if name == "success":
                        saw_success = True
                return name in TERMINAL_SSE_EVENTS

            for line in r.iter_lines():
                if line == "":
                    if flush():
                        break
                elif line.startswith(":"):
                    continue
                elif line.startswith("event:"):
                    ev = line[6:].strip()
                elif line.startswith("data:"):
                    data_lines.append(line[5:].lstrip())
            else:
                flush()
    if err_msg:
        return {"article_id": article_id, "ok": False, "error": err_msg}
    if not saw_success:
        return {"article_id": article_id, "ok": False, "error": "stream ended before success event"}
    return {"article_id": article_id, "ok": True, "title": title, "len": len(content)}


def cmd_generate_articles(args: argparse.Namespace) -> None:
    def run(sess: LingbiSession) -> None:
        if args.all_personas:
            pdata = sess.api("GET", "/api/v1/company/current/employee-personas")
            items = pdata.get("items", []) if isinstance(pdata, dict) else []
            # Deduplicate by member_user_id, keeping the highest persona_id (latest active persona)
            best_by_member: dict[int, dict[str, Any]] = {}
            for x in items:
                uid = int(x["member_user_id"])
                if uid not in best_by_member or int(x["persona_id"]) > int(best_by_member[uid]["persona_id"]):
                    best_by_member[uid] = x
            targets = [
                {"employee_user_id": uid, "persona_id": str(best_by_member[uid]["persona_id"])}
                for uid in sorted(best_by_member)
            ]
        else:
            targets = parse_targets(args.targets)
        if not targets:
            die("Provide --targets 'uid:pid,...' or --all-personas.")
        body: dict[str, Any] = {"image_source": args.image_source, "targets": targets}
        if args.image_source == "company":
            if args.company_image_id is None:
                die("--company-image-id is required when --image-source company.")
            body["company_image_id"] = args.company_image_id
        if args.dry_run:
            print_json({"dry_run": True, "endpoint": f"POST /api/v1/company/content-productions/{args.production_id}/articles/generate", "body": body})
            return
        res = sess.api(
            "POST",
            f"/api/v1/company/content-productions/{args.production_id}/articles/generate",
            json=body,
            timeout=args.timeout,
        )
        rows = res if isinstance(res, list) else []
        if args.no_stream:
            print_json(res)
            return
        to_stream = [int(a["id"]) for a in rows if a.get("status") == "generating"]
        stream_results: list[dict[str, Any]] = []
        if to_stream:
            sess.ensure_token()
            token = sess.data["access_token"]
            print(f"[SSE] Streaming {len(to_stream)} article(s) concurrently...", file=sys.stderr)
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(to_stream))) as ex:
                stream_results = list(ex.map(
                    lambda aid: _stream_article_sse(sess.base_url, token, args.production_id, aid, args.timeout),
                    to_stream,
                ))
        prod = sess.api("GET", f"/api/v1/company/content-productions/{args.production_id}")
        failed = [sr for sr in stream_results if not sr.get("ok")]
        print_json({
            "production_id": args.production_id,
            "streamed_count": len(stream_results),
            "failed_count": len(failed),
            "stream_results": stream_results,
            "articles": prod.get("articles", []) if isinstance(prod, dict) else [],
        })
        if failed:
            raise SystemExit(2)
    with_session(args, run)


def cmd_export_articles(args: argparse.Namespace) -> None:
    def run(sess: LingbiSession) -> None:
        prod = sess.api("GET", f"/api/v1/company/content-productions/{args.production_id}")
        ids_filter = set(parse_csv_ints(args.article_ids)) if args.article_ids else None
        result = _export_production_articles(prod, Path(args.out_dir), ids_filter)
        if args.print_media:
            for line in result["media_lines"]:
                print(line)
        else:
            print_json(result)
    with_session(args, run)


def cmd_update_article(args: argparse.Namespace) -> None:
    content = read_text_arg(args.content, args.content_file, "--content")
    body: dict[str, Any] = {"title": args.title, "content": content, "image_source": args.image_source}
    if args.image_source == "company":
        if args.company_image_id is None:
            die("--company-image-id is required when --image-source company.")
        body["company_image_id"] = args.company_image_id
    with_session(args, lambda sess: print_json(sess.api("PATCH", f"/api/v1/company/content-productions/{args.production_id}/articles/{args.article_id}", json=body)))


def cmd_regenerate_article(args: argparse.Namespace) -> None:
    def run(sess: LingbiSession) -> None:
        res = sess.sse(f"/api/v1/company/content-productions/{args.production_id}/articles/{args.article_id}/regenerate", {}, timeout=args.timeout)
        if args.out:
            Path(args.out).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        print_json(res)
    with_session(args, run)


def cmd_delete_article(args: argparse.Namespace) -> None:
    with_session(args, lambda sess: print_json(sess.api("DELETE", f"/api/v1/company/content-productions/{args.production_id}/articles/{args.article_id}")))


def cmd_assign_articles(args: argparse.Namespace) -> None:
    def run(sess: LingbiSession) -> None:
        if args.all_unassigned:
            prod = sess.api("GET", f"/api/v1/company/content-productions/{args.production_id}")
            articles = prod.get("articles", []) if isinstance(prod, dict) else []
            article_ids = [int(a["id"]) for a in articles if a.get("status") != "assigned"]
        else:
            article_ids = parse_csv_ints(args.article_ids)
        if not article_ids:
            die("No article IDs to assign.")
        body = {"article_ids": article_ids}
        if args.dry_run:
            print_json({"dry_run": True, "endpoint": f"POST /api/v1/company/content-productions/{args.production_id}/articles/assign", "body": body, "export_dir": args.export_dir})
            return
        res = sess.api("POST", f"/api/v1/company/content-productions/{args.production_id}/articles/assign", json=body)
        if args.export_dir:
            prod = sess.api("GET", f"/api/v1/company/content-productions/{args.production_id}")
            assigned_ids = {int(it["article_id"]) for it in (res.get("items") or []) if it.get("success")}
            exp = _export_production_articles(prod, Path(args.export_dir), assigned_ids or set(article_ids))
            print_json({**(res if isinstance(res, dict) else {"result": res}), "exported": exp})
        else:
            print_json(res)
    with_session(args, run)


class _TextExtractorHTMLParser(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr"):
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip > 0:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if self._skip == 0:
            self.parts.append(data)


def _extract_docx_text(path: Path) -> str:
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    lines: list[str] = []
    with zipfile.ZipFile(path) as zf:
        root = ET.fromstring(zf.read("word/document.xml"))
    body = root.find("w:body", ns)
    if body is None:
        return ""
    for child in body:
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            txt = "".join(t.text or "" for t in child.findall(".//w:t", ns)).strip()
            if txt:
                lines.append(txt)
        elif tag == "tbl":
            for tr in child.findall(".//w:tr", ns):
                cells = [
                    "".join(t.text or "" for t in tc.findall(".//w:t", ns)).strip()
                    for tc in tr.findall("./w:tc", ns)
                ]
                row_txt = " | ".join(c for c in cells if c)
                if row_txt:
                    lines.append(row_txt)
    return "\n\n".join(lines)


def _extract_pdf_text(path: Path) -> str:
    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        proc = subprocess.run([pdftotext, "-layout", str(path), "-"], capture_output=True, text=True, timeout=60)
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    try:
        import pymupdf  # type: ignore
        with pymupdf.open(str(path)) as doc:
            return "\n\n".join(page.get_text("text").strip() for page in doc if page.get_text("text").strip())
    except ImportError:
        pass
    die("Cannot extract PDF text: neither 'pdftotext' nor 'pymupdf' is available.")


def _extract_text_from_file(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in (".txt", ".md", ".markdown", ".csv", ".json"):
        raw = path.read_bytes()
        for enc in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                return raw.decode(enc).strip()
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace").strip()
    if ext == ".docx":
        return _extract_docx_text(path)
    if ext == ".pdf":
        return _extract_pdf_text(path)
    if ext in (".html", ".htm"):
        parser = _TextExtractorHTMLParser()
        parser.feed(path.read_text(encoding="utf-8", errors="replace"))
        return re.sub(r"\n{3,}", "\n\n", "".join(parser.parts)).strip()
    die(f"Unsupported file type '{ext}'. Supported: .txt, .md, .markdown, .csv, .json, .docx, .pdf, .html, .htm")


def cmd_ingest_file(args: argparse.Namespace) -> None:
    path = Path(args.file_path)
    if not path.is_file():
        die(f"File not found: {path}")
    stem = path.stem
    # Strip wechat-bridge staging prefix YYYYMMDD_HHMMSS_<hash>_ if present
    stem = re.sub(r"^\d{8}_\d{6}_[0-9a-fA-F]{4,}_", "", stem).strip()
    # Strip Hermes iLink document cache prefix doc_<hex>_ if present
    stem = re.sub(r"^doc_[0-9a-fA-F]{8,}_", "", stem).strip()
    title = (args.title or stem or path.name).strip()[:255]
    content = _extract_text_from_file(path)
    if not content:
        die(f"No readable text could be extracted from {path.name}.")

    def run(sess: LingbiSession) -> None:
        duplicate_id = None
        if not args.allow_duplicate:
            favs = sess.api("GET", "/api/v1/company/favorites")
            items = favs.get("items", []) if isinstance(favs, dict) else (favs if isinstance(favs, list) else [])
            for it in items:
                if (it.get("title") or "").strip() == title:
                    duplicate_id = it.get("id")
                    break
        if args.dry_run:
            print_json({
                "dry_run": True,
                "file": str(path.resolve()),
                "title": title,
                "char_count": len(content),
                "duplicate_favorite_id": duplicate_id,
                "preview": content[:300],
            })
            return
        if duplicate_id is not None:
            print_json({
                "status": "skipped_duplicate",
                "existing_favorite_id": duplicate_id,
                "title": title,
                "char_count": len(content),
            })
            return
        res = sess.api("POST", "/api/v1/company/favorites/manual", json={"title": title, "description": content})
        print_json({
            "status": "uploaded",
            "id": res.get("id"),
            "title": res.get("title"),
            "char_count": len(content),
            "source": res.get("source"),
            "created_at": res.get("created_at"),
        })
    with_session(args, run)


def cmd_list_favorites(args: argparse.Namespace) -> None:
    params = {"title": args.title} if args.title else None
    with_session(args, lambda sess: print_json(sess.api("GET", "/api/v1/company/favorites", params=params)))


def cmd_add_favorite_url(args: argparse.Namespace) -> None:
    with_session(args, lambda sess: print_json(sess.api("POST", "/api/v1/company/favorites", json={"url": args.url})))


def cmd_add_favorite_manual(args: argparse.Namespace) -> None:
    desc = read_text_arg(args.description, args.description_file, "--description")
    with_session(args, lambda sess: print_json(sess.api("POST", "/api/v1/company/favorites/manual", json={"title": args.title, "description": desc})))


def cmd_update_favorite(args: argparse.Namespace) -> None:
    desc = read_text_arg(args.description, args.description_file, "--description")
    with_session(args, lambda sess: print_json(sess.api("PUT", f"/api/v1/company/favorites/{args.favorite_id}", json={"title": args.title, "description": desc})))


def cmd_delete_favorite(args: argparse.Namespace) -> None:
    with_session(args, lambda sess: print_json(sess.api("DELETE", f"/api/v1/company/favorites/{args.favorite_id}")))


def cmd_distribute_favorites(args: argparse.Namespace) -> None:
    fav_ids = parse_csv_ints(args.favorite_ids)
    if not fav_ids:
        die("Provide --favorite-ids.")
    if args.target_mode == "selected":
        member_ids = parse_csv_ints(args.member_user_ids)
        if not member_ids:
            die("--member-user-ids is required when --target-mode selected.")
        body: dict[str, Any] = {"favorite_ids": fav_ids, "target_mode": "selected", "member_user_ids": member_ids}
    else:
        body = {"favorite_ids": fav_ids, "target_mode": "all", "member_user_ids": None}
    if args.dry_run:
        print_json({"dry_run": True, "endpoint": "POST /api/v1/company/favorites/distribute", "body": body})
        return
    with_session(args, lambda sess: print_json(sess.api("POST", "/api/v1/company/favorites/distribute", json=body)))


def cmd_update_profile(args: argparse.Namespace) -> None:
    p = Path(args.file)
    if not p.is_file():
        die(f"Profile JSON file not found: {p}")
    body = json.loads(p.read_text(encoding="utf-8"))
    if args.dry_run:
        print_json({"dry_run": True, "endpoint": "PUT /api/v1/company/current/overall-profile", "body": body})
        return
    with_session(args, lambda sess: print_json(sess.api("PUT", "/api/v1/company/current/overall-profile", json=body)))


def cmd_create_template(args: argparse.Namespace) -> None:
    body = {
        "name": args.name,
        "business_focus_index": args.business_focus_index,
        "target_user_index": args.target_user_index,
        "kos_persona_index": args.kos_persona_index,
    }
    with_session(args, lambda sess: print_json(sess.api("POST", "/api/v1/company/current/persona-templates", json=body)))


def cmd_update_template(args: argparse.Namespace) -> None:
    body: dict[str, Any] = {}
    if args.name is not None:
        body["name"] = args.name
    if args.business_focus_index is not None:
        body["business_focus_index"] = args.business_focus_index
    if args.target_user_index is not None:
        body["target_user_index"] = args.target_user_index
    if args.kos_persona_index is not None:
        body["kos_persona_index"] = args.kos_persona_index
    if not body:
        die("Provide at least one field to update (--name or --*-index).")
    with_session(args, lambda sess: print_json(sess.api("PATCH", f"/api/v1/company/current/persona-templates/{args.template_id}", json=body)))


def cmd_delete_template(args: argparse.Namespace) -> None:
    with_session(args, lambda sess: print_json(sess.api("DELETE", f"/api/v1/company/current/persona-templates/{args.template_id}")))


def cmd_update_persona(args: argparse.Namespace) -> None:
    p = Path(args.file)
    if not p.is_file():
        die(f"Persona JSON file not found: {p}")
    body = json.loads(p.read_text(encoding="utf-8"))
    with_session(args, lambda sess: print_json(sess.api("PATCH", f"/api/v1/company/current/employee-personas/{args.persona_id}", json=body)))


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load_bindings(path: Path) -> dict[str, Any]:
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                if not isinstance(data.get("accounts"), dict):
                    data["accounts"] = {}
                if not isinstance(data.get("wechat_bindings"), dict):
                    data["wechat_bindings"] = {}
                return data
        except Exception:
            pass
    return {"version": 1, "active_user_id": None, "accounts": {}, "wechat_bindings": {}}


def _save_bindings(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _chmod_private_dir(path.parent)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    _chmod_private_file(path)


def _persona_source(p: dict[str, Any]) -> str:
    acc_info = p.get("account_info")
    if isinstance(acc_info, dict) and acc_info.get("source"):
        return str(acc_info["source"])
    return "user" if p.get("user_id") is not None else "system"


def _fetch_user_personas(sess: LingbiSession, include_system: bool = False) -> list[dict[str, Any]]:
    data = sess.api("GET", "/api/v1/persona/all")
    raw_list = data.get("personas", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
    if include_system:
        return [p for p in raw_list if isinstance(p, dict)]
    return [p for p in raw_list if isinstance(p, dict) and p.get("user_id") is not None]


def _get_current_user(sess: LingbiSession, user_info: dict[str, Any] | None = None) -> dict[str, Any]:
    if isinstance(user_info, dict) and user_info.get("id") is not None:
        return user_info
    sess_user = sess.data.get("user")
    if isinstance(sess_user, dict) and sess_user.get("id") is not None:
        return sess_user
    me = sess.api("GET", "/api/v1/auth/me")
    if isinstance(me, dict):
        sess.data["user"] = me
        return me
    die("Unable to determine current user.")


def _sync_account_bindings(
    sess: LingbiSession,
    bindings_path: Path,
    user_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    user = _get_current_user(sess, user_info)
    uid = user.get("id")
    if uid is None:
        die("Current user has no id.")
    uid_key = str(uid)
    server_personas = _fetch_user_personas(sess, include_system=False)
    bindings = _load_bindings(bindings_path)
    existing_acc = bindings.get("accounts", {}).get(uid_key) or {}
    existing_by_id = {
        str(item.get("persona_id")): item
        for item in (existing_acc.get("personas") or [])
        if isinstance(item, dict) and item.get("persona_id") is not None
    }
    now = _now_iso()
    merged: list[dict[str, Any]] = []
    for sp in server_personas:
        pid = str(sp.get("id") or sp.get("persona_id") or "").strip()
        if not pid:
            continue
        prev = existing_by_id.get(pid) or {}
        aliases = [str(a).strip() for a in (prev.get("aliases") or []) if str(a).strip()]
        tags = sp.get("persona_tags") or []
        intro = sp.get("persona_intro") or []
        merged.append({
            "persona_id": pid,
            "persona_name": str(sp.get("persona_name") or sp.get("name") or "").strip(),
            "aliases": aliases,
            "source": _persona_source(sp),
            "is_server_default": bool(sp.get("is_default")),
            "tags": tags if isinstance(tags, list) else [str(tags)],
            "intro": intro if isinstance(intro, list) else [str(intro)],
            "bound_at": prev.get("bound_at") or now,
        })

    valid_pids = {m["persona_id"] for m in merged}
    prev_default = str(existing_acc.get("default_persona_id")) if existing_acc.get("default_persona_id") else None
    if prev_default and prev_default in valid_pids:
        default_pid: str | None = prev_default
    elif len(merged) == 1:
        default_pid = merged[0]["persona_id"]
    else:
        server_defaults = [m["persona_id"] for m in merged if m["is_server_default"]]
        default_pid = server_defaults[0] if len(server_defaults) == 1 else None

    account_rec = {
        "user_id": int(uid) if str(uid).isdigit() else uid,
        "phone": user.get("phone"),
        "company_id": user.get("company_id"),
        "company_name": (sess.data.get("account") or {}).get("company_name") or user.get("company_name"),
        "company_role": user.get("company_role"),
        "default_persona_id": default_pid,
        "personas": merged,
        "updated_at": now,
    }
    bindings["version"] = 1
    bindings["active_user_id"] = uid_key
    bindings.setdefault("accounts", {})[uid_key] = account_rec
    _save_bindings(bindings_path, bindings)
    return {
        "user_id": account_rec["user_id"],
        "default_persona_id": default_pid,
        "personas": merged,
        "needs_default_selection": len(merged) > 1 and default_pid is None,
        "bindings_file": str(bindings_path),
    }


def _match_personas(personas: list[dict[str, Any]], selector: str) -> list[dict[str, Any]]:
    sel = selector.strip()
    sel_low = sel.lower()
    exact_id = [p for p in personas if str(p.get("persona_id")) == sel]
    if exact_id:
        return exact_id
    exact_alias = [
        p for p in personas
        if any(str(a).strip().lower() == sel_low for a in (p.get("aliases") or []))
    ]
    if exact_alias:
        return exact_alias
    exact_name = [p for p in personas if str(p.get("persona_name") or "").strip().lower() == sel_low]
    if exact_name:
        return exact_name
    substr = [
        p for p in personas
        if sel_low in str(p.get("persona_name") or "").lower()
        or any(sel_low in str(a).lower() for a in (p.get("aliases") or []))
    ]
    return substr


def _resolve_persona_for_account(
    sess: LingbiSession,
    bindings_path: Path,
    selector: str | None,
) -> dict[str, Any]:
    user = _get_current_user(sess)
    uid_key = str(user.get("id"))
    bindings = _load_bindings(bindings_path)
    acc = bindings.get("accounts", {}).get(uid_key)
    if not acc:
        _sync_account_bindings(sess, bindings_path, user_info=user)
        bindings = _load_bindings(bindings_path)
        acc = bindings.get("accounts", {}).get(uid_key) or {}

    personas: list[dict[str, Any]] = list(acc.get("personas") or [])
    if selector:
        matches = _match_personas(personas, selector)
        if not matches:
            _sync_account_bindings(sess, bindings_path, user_info=user)
            bindings = _load_bindings(bindings_path)
            acc = bindings.get("accounts", {}).get(uid_key) or {}
            personas = list(acc.get("personas") or [])
            matches = _match_personas(personas, selector)
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            print_json({
                "status": "ambiguous_multiple_personas",
                "message": f"匹配到多个与 '{selector}' 相关的人设，请指定精确的 persona_id 或人设名。",
                "selector": selector,
                "personas": matches,
            })
            raise SystemExit(2)
        die(f"No bound persona matched '{selector}' for user_id={uid_key}. Run 'my-personas' or 'sync-personas' to check.")

    default_pid = str(acc.get("default_persona_id")) if acc.get("default_persona_id") else None
    if default_pid:
        for p in personas:
            if str(p.get("persona_id")) == default_pid:
                return p
    if len(personas) == 1:
        return personas[0]
    server_defaults = [p for p in personas if p.get("is_server_default")]
    if len(server_defaults) == 1:
        return server_defaults[0]
    if not personas:
        _sync_account_bindings(sess, bindings_path, user_info=user)
        bindings = _load_bindings(bindings_path)
        acc = bindings.get("accounts", {}).get(uid_key) or {}
        personas = list(acc.get("personas") or [])
        if len(personas) == 1:
            return personas[0]
        if not personas:
            die(
                f"当前账号 (user_id={uid_key}) 在灵笔上还没有配置任何个人人设，"
                "请先在灵笔网页端创建或由管理员分配人设后重试。"
            )
    print_json({
        "status": "ambiguous_multiple_personas",
        "message": "当前账号绑定了多个人设且未设默认，请指定人设名/ID/别名或先用 bind-persona --default 绑定默认人设。",
        "user_id": acc.get("user_id", uid_key),
        "personas": personas,
    })
    raise SystemExit(2)


def cmd_my_personas(args: argparse.Namespace) -> None:
    bindings_path = resolve_bindings_path(args)
    def run(sess: LingbiSession) -> None:
        user = _get_current_user(sess)
        uid_key = str(user.get("id"))
        raw = _fetch_user_personas(sess, include_system=args.include_system)
        bindings = _load_bindings(bindings_path)
        acc = bindings.get("accounts", {}).get(uid_key) or {}
        default_pid = str(acc.get("default_persona_id")) if acc.get("default_persona_id") else None
        bound_by_id = {
            str(b.get("persona_id")): b
            for b in (acc.get("personas") or [])
            if isinstance(b, dict)
        }
        items = []
        for p in raw:
            pid = str(p.get("id") or p.get("persona_id") or "")
            b = bound_by_id.get(pid) or {}
            items.append({
                "persona_id": pid,
                "persona_name": p.get("persona_name") or p.get("name"),
                "source": _persona_source(p),
                "is_server_default": bool(p.get("is_default")),
                "is_bound_default": (default_pid == pid) if default_pid else False,
                "aliases": b.get("aliases") or [],
                "tags": p.get("persona_tags") or [],
                "intro": p.get("persona_intro") or [],
                "language_style": p.get("persona_language_style"),
            })
        print_json({
            "user_id": user.get("id"),
            "default_persona_id": default_pid,
            "personas": items,
        })
    with_session(args, run)


def cmd_sync_personas(args: argparse.Namespace) -> None:
    bindings_path = resolve_bindings_path(args)
    with_session(args, lambda sess: print_json({"status": "synced", **_sync_account_bindings(sess, bindings_path)}))


def cmd_bind_persona(args: argparse.Namespace) -> None:
    bindings_path = resolve_bindings_path(args)
    new_aliases = [a.strip() for a in (args.alias or "").split(",") if a.strip()]

    def run(sess: LingbiSession) -> None:
        sync_res = _sync_account_bindings(sess, bindings_path)
        uid_key = str(sync_res["user_id"])
        bindings = _load_bindings(bindings_path)
        acc = bindings["accounts"][uid_key]
        personas: list[dict[str, Any]] = acc.get("personas") or []
        matches = _match_personas(personas, args.persona)
        if not matches:
            die(f"No persona matched '{args.persona}' under user_id={uid_key}. Run 'my-personas' to inspect available personas.")
        if len(matches) > 1:
            print_json({
                "status": "ambiguous_multiple_personas",
                "message": f"匹配到多个与 '{args.persona}' 相关的人设，请传入精确 persona_id。",
                "personas": matches,
            })
            raise SystemExit(2)
        target = matches[0]
        if args.replace_aliases:
            target["aliases"] = list(dict.fromkeys(new_aliases))
        elif new_aliases:
            existing = list(target.get("aliases") or [])
            for a in new_aliases:
                if a not in existing:
                    existing.append(a)
            target["aliases"] = existing
        if args.default:
            acc["default_persona_id"] = target["persona_id"]
        if args.sync_server_default:
            sess.api("PATCH", f"/api/v1/persona/{target['persona_id']}/set-default")
            for p in personas:
                p["is_server_default"] = (p["persona_id"] == target["persona_id"])
        acc["updated_at"] = _now_iso()
        _save_bindings(bindings_path, bindings)
        print_json({
            "status": "bound",
            "user_id": acc["user_id"],
            "default_persona_id": acc["default_persona_id"],
            "persona": target,
            "synced_server_default": bool(args.sync_server_default),
            "bindings_file": str(bindings_path),
        })
    with_session(args, run)


def cmd_unbind_persona(args: argparse.Namespace) -> None:
    bindings_path = resolve_bindings_path(args)
    def run(sess: LingbiSession) -> None:
        user = _get_current_user(sess)
        uid_key = str(user.get("id"))
        bindings = _load_bindings(bindings_path)
        acc = bindings.get("accounts", {}).get(uid_key)
        if not acc:
            die(f"No bindings found for user_id={uid_key}.")
        personas: list[dict[str, Any]] = acc.get("personas") or []
        matches = _match_personas(personas, args.persona)
        if len(matches) != 1:
            die(f"Expected exactly 1 matching persona for '{args.persona}', found {len(matches)}.")
        target = matches[0]
        if args.alias:
            target["aliases"] = [a for a in (target.get("aliases") or []) if a.strip().lower() != args.alias.strip().lower()]
            action = "alias_removed"
        else:
            acc["personas"] = [p for p in personas if p.get("persona_id") != target.get("persona_id")]
            if acc.get("default_persona_id") == target.get("persona_id"):
                acc["default_persona_id"] = None
            action = "persona_unbound"
        acc["updated_at"] = _now_iso()
        _save_bindings(bindings_path, bindings)
        print_json({
            "status": action,
            "user_id": acc["user_id"],
            "default_persona_id": acc["default_persona_id"],
            "target": target,
        })
    with_session(args, run)


def cmd_list_bindings(args: argparse.Namespace) -> None:
    bindings_path = resolve_bindings_path(args)
    bindings = _load_bindings(bindings_path)
    if args.all_accounts:
        print_json({"bindings_file": str(bindings_path), "profile_mode": profile_mode_label(), **bindings})
        return
    uid_key = bindings.get("active_user_id")
    sess_path = Path(args.session_file) if args.session_file else default_session_path()
    if sess_path.is_file():
        try:
            sdata = json.loads(sess_path.read_text(encoding="utf-8"))
            su = sdata.get("user") or {}
            if su.get("id") is not None:
                uid_key = str(su["id"])
        except Exception:
            pass
    acc = (bindings.get("accounts") or {}).get(str(uid_key)) if uid_key is not None else None
    print_json({
        "bindings_file": str(bindings_path),
        "profile_mode": profile_mode_label(),
        "active_user_id": uid_key,
        "account": acc,
    })


def cmd_resolve_persona(args: argparse.Namespace) -> None:
    bindings_path = resolve_bindings_path(args)
    with_session(args, lambda sess: print_json({"status": "resolved", "persona": _resolve_persona_for_account(sess, bindings_path, args.persona)}))


def _extract_rsc_json_array(html_text: str, key: str) -> list[Any]:
    # Try both RSC-escaped (\"personaTopics\":[...]) and unescaped ("personaTopics":[...]) forms
    for escaped in (True, False):
        pat = (r'\\"' + re.escape(key) + r'\\":\s*\[') if escaped else (r'"' + re.escape(key) + r'":\s*\[')
        m = re.search(pat, html_text)
        if not m:
            continue
        start = m.end() - 1
        depth = 0
        in_str = False
        esc = False
        end = -1
        idx = start
        n = len(html_text)
        while idx < n:
            ch = html_text[idx]
            if escaped:
                if ch == "\\" and idx + 1 < n:
                    nxt = html_text[idx + 1]
                    if nxt == '"':
                        in_str = not in_str
                        idx += 2
                        continue
                    if nxt == "\\":
                        idx += 2
                        continue
            else:
                if esc:
                    esc = False
                    idx += 1
                    continue
                if ch == "\\":
                    esc = True
                    idx += 1
                    continue
                if ch == '"':
                    in_str = not in_str
                    idx += 1
                    continue
            if not in_str:
                if ch == "[":
                    depth += 1
                elif ch == "]":
                    depth -= 1
                    if depth == 0:
                        end = idx + 1
                        break
            idx += 1
        if end == -1:
            continue
        raw = html_text[start:end]
        if escaped:
            raw = raw.replace('\\"', '"').replace("\\\\", "\\")
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return parsed
        except Exception:
            continue
    return []


def _fetch_my_topics(
    sess: LingbiSession,
    persona_id: str | None,
    page: int = 1,
    page_size: int = 20,
    keyword: str | None = None,
) -> dict[str, Any]:
    sess.ensure_token()
    home_path = f"/?personaId={persona_id}" if persona_id else "/"
    persona_topics: list[Any] = []
    try:
        r = sess._send_with_retry("GET", home_path, headers=sess._auth_headers())
        if r.status_code == 200:
            persona_topics = _extract_rsc_json_array(r.text, "personaTopics")
    except Exception:
        persona_topics = []

    company_topics: list[Any] = []
    company_topics_error: str | None = None
    user = sess.data.get("user") or {}
    if user.get("company_id") is not None:
        params: dict[str, Any] = {"page": page, "page_size": page_size}
        if keyword:
            params["keyword"] = keyword
        try:
            rc = sess._send_with_retry("GET", "/api/v1/company/topics", params=params, headers=sess._auth_headers())
            if rc.status_code == 401 and sess.client.cookies.get("quill_refresh"):
                sess.refresh(persist=True)
                rc = sess._send_with_retry("GET", "/api/v1/company/topics", params=params, headers=sess._auth_headers())
            if rc.status_code < 400:
                payload = rc.json()
                data = payload.get("data") if isinstance(payload, dict) else {}
                items = data.get("items") if isinstance(data, dict) else []
                if isinstance(items, list):
                    company_topics = items
            else:
                company_topics_error = extract_api_error(rc)
        except Exception as exc:
            company_topics_error = str(exc)

    return {
        "persona_topics": persona_topics,
        "company_topics": company_topics,
        "company_topics_error": company_topics_error,
    }


def _export_single_article_txt(out_dir: Path, persona_name: str, title: str, content: str) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        try:
            os.chmod(out_dir, 0o755)
        except OSError:
            pass
    p_safe = _sanitize_filename_part(persona_name or "未命名人设", max_len=32)
    t_raw = (title or "无标题").strip()
    t_safe = _sanitize_filename_part(t_raw, max_len=48)
    fpath = out_dir / f"{p_safe}_{t_safe}.txt"
    fpath.write_text(f"{t_raw}\n\n{(content or '').strip()}\n", encoding="utf-8")
    if os.name == "posix":
        try:
            os.chmod(fpath, 0o644)
        except OSError:
            pass
    abs_str = str(fpath.resolve())
    return {
        "path": abs_str,
        "bytes": fpath.stat().st_size,
        "media_line": f"MEDIA:{abs_str}",
    }


def _resolve_default_prompt_id(sess: LingbiSession, explicit_prompt_id: int | None) -> int:
    if explicit_prompt_id is not None:
        return explicit_prompt_id
    try:
        pr = sess.api("GET", "/api/v1/user/topic-prompts")
        if isinstance(pr, dict):
            sel = pr.get("selected_prompt_id")
            if isinstance(sel, int):
                return sel
            prompts = pr.get("prompts") or []
            if isinstance(prompts, list) and prompts and isinstance(prompts[0].get("id"), int):
                return int(prompts[0]["id"])
    except SystemExit:
        pass
    except Exception:
        pass
    return 1


def cmd_my_topics(args: argparse.Namespace) -> None:
    bindings_path = resolve_bindings_path(args)
    def run(sess: LingbiSession) -> None:
        persona = None
        pid = None
        try:
            persona = _resolve_persona_for_account(sess, bindings_path, args.persona)
            pid = str(persona.get("persona_id"))
        except SystemExit as e:
            if args.persona or e.code != 2:
                raise
        res = _fetch_my_topics(sess, pid, page=args.page, page_size=args.page_size, keyword=args.keyword)
        print_json({"persona": persona, **res})
    with_session(args, run)


def cmd_draft_article(args: argparse.Namespace) -> None:
    bindings_path = resolve_bindings_path(args)
    fav_ids = parse_csv_ints(args.favorite_ids)[:2]

    def run(sess: LingbiSession) -> None:
        persona = _resolve_persona_for_account(sess, bindings_path, args.persona)
        pid = str(persona["persona_id"])
        pname = str(persona.get("persona_name") or "未命名人设")
        topic_id = args.topic_id
        topic_title = (args.topic_title or "").strip()

        if args.random_topic and not topic_title:
            tres = _fetch_my_topics(sess, pid, page=1, page_size=30)
            candidates: list[tuple[int | None, str, str]] = []
            for t in tres["persona_topics"]:
                if isinstance(t, dict):
                    txt = str(t.get("content") or t.get("title") or "").strip()
                    tid = t.get("id") if isinstance(t.get("id"), int) else None
                    if txt:
                        candidates.append((tid, txt, "persona_topic"))
            if not candidates:
                for t in tres["company_topics"]:
                    if isinstance(t, dict):
                        txt = str(t.get("title") or t.get("content") or "").strip()
                        tid = t.get("id") if isinstance(t.get("id"), int) else None
                        if txt:
                            candidates.append((tid, txt, "company_topic"))
            if not candidates:
                print_json({
                    "status": "no_topics_available",
                    "message": "当前人设暂无推荐选题且企业选题库不可用/为空，请根据 persona.intro 和 persona.tags 自拟一个 --topic-title 后重试。",
                    "persona": persona,
                })
                raise SystemExit(3)
            chosen_tid, chosen_title, chosen_src = random.choice(candidates)
            topic_id = chosen_tid
            topic_title = chosen_title
            topic_source = chosen_src
        else:
            topic_source = "manual" if topic_id is None else "topic_id"

        if not topic_title:
            die("Provide --topic-title or --random-topic.")

        prompt_id = _resolve_default_prompt_id(sess, args.prompt_id)

        draft_body = {
            "persona_id": pid,
            "topic_id": topic_id,
            "prompt_text": topic_title,
            "prompt_id": prompt_id,
            "favorite_ids": fav_ids,
        }
        if args.dry_run:
            print_json({
                "dry_run": True,
                "persona": persona,
                "topic_source": topic_source,
                "draft_request": draft_body,
            })
            return

        draft = sess.api("POST", "/api/v1/project-drafts", json=draft_body)
        draft_id = str(draft.get("id") or "").strip() if isinstance(draft, dict) else ""
        if not draft_id:
            die(f"Failed to create project draft: {json.dumps(draft, ensure_ascii=False)[:300]}")

        gen_body: dict[str, Any] = {
            "type": "initial_generate",
            "persona_id": pid,
            "topic_title": topic_title,
            "prompt_id": prompt_id,
            "favorite_ids": fav_ids,
        }
        if topic_id is not None:
            gen_body["topic_id"] = topic_id

        res = sess.sse(
            f"/api/v1/content/project-drafts/{draft_id}/generation-session",
            gen_body,
            timeout=args.timeout,
        )
        title_out = (res.get("title") or topic_title).strip()
        content_out = (res.get("content") or "").strip()
        payload = {
            "status": "generated",
            "draft_id": res.get("draft_id") or draft_id,
            "persona_id": pid,
            "persona_name": pname,
            "topic_id": topic_id,
            "topic_title": topic_title,
            "topic_source": topic_source,
            "prompt_id": prompt_id,
            "favorite_ids": fav_ids,
            "title": title_out,
            "content": content_out,
        }
        if args.out:
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            payload["saved_json"] = str(out_path.resolve())
        if args.out_dir:
            exp = _export_single_article_txt(Path(args.out_dir), pname, title_out, content_out)
            payload["exported_file"] = exp["path"]
            payload["bytes"] = exp["bytes"]
            payload["media_line"] = exp["media_line"]
        print_json(payload)
    with_session(args, run)


def cmd_followup_draft(args: argparse.Namespace) -> None:
    bindings_path = resolve_bindings_path(args)
    prev: dict[str, Any] = {}
    if args.draft_file:
        prev = json.loads(Path(args.draft_file).read_text(encoding="utf-8"))

    def run(sess: LingbiSession) -> None:
        persona_sel = args.persona or prev.get("persona_id")
        persona = _resolve_persona_for_account(sess, bindings_path, str(persona_sel) if persona_sel else None)
        pid = str(persona["persona_id"])
        pname = str(prev.get("persona_name") or persona.get("persona_name") or "未命名人设")
        topic_title = (args.topic_title or prev.get("topic_title") or "").strip()
        topic_id = args.topic_id if args.topic_id is not None else prev.get("topic_id")
        prompt_id = _resolve_default_prompt_id(sess, args.prompt_id if args.prompt_id is not None else prev.get("prompt_id"))
        fav_ids = parse_csv_ints(args.favorite_ids)[:2] if args.favorite_ids else list(prev.get("favorite_ids") or [])[:2]
        prev_title = args.previous_title if args.previous_title is not None else str(prev.get("title") or "")
        prev_content = args.previous_content if args.previous_content is not None else str(prev.get("content") or "")
        if not prev_content:
            die("Provide previous content via --draft-file or --previous-content.")

        body: dict[str, Any] = {
            "type": "follow_up",
            "persona_id": pid,
            "topic_title": topic_title or prev_title,
            "prompt_id": prompt_id,
            "favorite_ids": fav_ids,
            "message": args.message,
            "previous_ai_title": prev_title,
            "previous_ai_content": prev_content,
        }
        if topic_id is not None:
            body["topic_id"] = topic_id

        res = sess.sse(
            f"/api/v1/content/project-drafts/{args.draft_id}/generation-session",
            body,
            timeout=args.timeout,
        )
        title_out = (res.get("title") or prev_title).strip()
        content_out = (res.get("content") or "").strip()
        payload = {
            "status": "updated",
            "draft_id": res.get("draft_id") or args.draft_id,
            "persona_id": pid,
            "persona_name": pname,
            "topic_id": topic_id,
            "topic_title": topic_title,
            "prompt_id": prompt_id,
            "favorite_ids": fav_ids,
            "title": title_out,
            "content": content_out,
        }
        if args.out:
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            payload["saved_json"] = str(out_path.resolve())
        if args.out_dir:
            exp = _export_single_article_txt(Path(args.out_dir), pname, title_out, content_out)
            payload["exported_file"] = exp["path"]
            payload["bytes"] = exp["bytes"]
            payload["media_line"] = exp["media_line"]
        print_json(payload)
    with_session(args, run)


def cmd_open_assigned_draft(args: argparse.Namespace) -> None:
    bindings_path = resolve_bindings_path(args)

    def run(sess: LingbiSession) -> None:
        res = sess.api("POST", "/api/v1/project-drafts/from-creation", json={"creation_id": args.creation_id})
        draft_id = str((res or {}).get("id") or "").strip() if isinstance(res, dict) else ""
        if not draft_id:
            die(f"Failed to open draft from creation {args.creation_id}: {json.dumps(res, ensure_ascii=False)[:300]}")
        draft = sess.api("GET", f"/api/v1/project-drafts/{draft_id}")
        if not isinstance(draft, dict):
            draft = {}
        title = str(draft.get("title") or "").strip()
        content = str(draft.get("content") or "").strip()
        pid = str(draft.get("persona_id") or "").strip() or None
        if not content or not title or not pid:
            try:
                cr = sess.api("GET", f"/api/v1/creations/{args.creation_id}")
                if isinstance(cr, dict):
                    title = title or str(cr.get("title") or "").strip()
                    content = content or str(cr.get("content") or "").strip()
                    pid = pid or (str(cr.get("persona_id")).strip() if cr.get("persona_id") else None)
            except SystemExit:
                pass
        persona_name = ""
        if pid:
            bindings = _load_bindings(bindings_path)
            user = sess.data.get("user") or {}
            acc = (bindings.get("accounts") or {}).get(str(user.get("id"))) or {}
            for bp in (acc.get("personas") or []):
                if str(bp.get("persona_id")) == pid:
                    persona_name = str(bp.get("persona_name") or "").strip()
                    break
            if not persona_name:
                try:
                    for sp in _fetch_user_personas(sess, include_system=False):
                        if str(sp.get("id") or sp.get("persona_id")) == pid:
                            persona_name = str(sp.get("persona_name") or sp.get("name") or "").strip()
                            break
                except SystemExit:
                    pass
        payload = {
            "status": "opened",
            "draft_id": draft_id,
            "creation_id": args.creation_id,
            "persona_id": pid,
            "persona_name": persona_name or "未命名人设",
            "topic_id": draft.get("topic_id"),
            "topic_title": str(draft.get("prompt_text") or title).strip(),
            "prompt_id": draft.get("prompt_id"),
            "favorite_ids": list(draft.get("favorite_ids") or []),
            "title": title,
            "content": content,
        }
        if args.out:
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            payload["saved_json"] = str(out_path.resolve())
        print_json(payload)
    with_session(args, run)


def _fetch_company_employee_personas(sess: LingbiSession) -> list[dict[str, Any]]:
    data = sess.api("GET", "/api/v1/company/current/employee-personas")
    raw_items = data.get("items", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
    out: list[dict[str, Any]] = []
    for it in raw_items:
        if not isinstance(it, dict):
            continue
        pid = it.get("persona_id")
        uid = it.get("member_user_id")
        if pid is None or uid is None:
            continue
        out.append({
            "persona_id": str(pid),
            "employee_user_id": int(uid),
            "persona_name": str(it.get("name") or it.get("persona_name") or "").strip(),
            "nickname": str(it.get("nickname") or "").strip(),
            "template_name": str(it.get("template_name") or "").strip(),
        })
    return out


def _match_company_personas(personas: list[dict[str, Any]], selector: str) -> list[dict[str, Any]]:
    sel = selector.strip()
    sel_low = sel.lower()
    exact_id = [p for p in personas if str(p.get("persona_id")) == sel]
    if exact_id:
        return exact_id
    exact_name = [p for p in personas if str(p.get("persona_name") or "").strip().lower() == sel_low]
    if exact_name:
        return exact_name
    substr = [
        p for p in personas
        if sel_low in str(p.get("persona_name") or "").lower()
        or sel_low in str(p.get("nickname") or "").lower()
    ]
    return substr


def _resolve_wechat_binding(
    sess: LingbiSession,
    bindings_path: Path,
    wxid: str,
    selector: str | None = None,
) -> dict[str, Any]:
    wx_key = wxid.strip()
    bindings = _load_bindings(bindings_path)
    rec = (bindings.get("wechat_bindings") or {}).get(wx_key)
    personas: list[dict[str, Any]] = list((rec or {}).get("personas") or [])
    if not rec or not personas:
        avail = _fetch_company_employee_personas(sess)
        print_json({
            "status": "unbound_wechat",
            "wxid": wx_key,
            "message": "该微信号尚未绑定灵笔人设，请提示用户从以下企业人设中选择绑定（支持绑定多个人设并设默认）。",
            "available_personas": avail,
        })
        raise SystemExit(4)

    if selector:
        matches = _match_personas(personas, selector)
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            print_json({
                "status": "ambiguous_multiple_personas",
                "wxid": wx_key,
                "display_name": rec.get("display_name"),
                "message": f"匹配到多个与 '{selector}' 相关的已绑定人设，请指定精确的 persona_id 或人设名。",
                "personas": matches,
            })
            raise SystemExit(2)
        die(f"No bound persona matched '{selector}' for wxid={wx_key}.")

    default_pid = str(rec.get("default_persona_id")) if rec.get("default_persona_id") else None
    if default_pid:
        for p in personas:
            if str(p.get("persona_id")) == default_pid:
                return p
    if len(personas) == 1:
        return personas[0]
    print_json({
        "status": "ambiguous_multiple_personas",
        "wxid": wx_key,
        "display_name": rec.get("display_name"),
        "message": "该微信号绑定了多个人设且未设默认，请让用户选择本次要使用的人设（并询问是否设为默认）。",
        "personas": personas,
    })
    raise SystemExit(2)


def cmd_bind_wechat(args: argparse.Namespace) -> None:
    bindings_path = resolve_bindings_path(args)
    wx_key = args.wxid.strip()
    new_aliases = [a.strip() for a in (args.alias or "").split(",") if a.strip()]

    def run(sess: LingbiSession) -> None:
        company_personas = _fetch_company_employee_personas(sess)
        matches = _match_company_personas(company_personas, args.persona)
        if not matches:
            die(f"No company employee persona matched '{args.persona}'. Run 'personas' to inspect available personas.")
        if len(matches) > 1:
            print_json({
                "status": "ambiguous_multiple_personas",
                "message": f"匹配到多个与 '{args.persona}' 相关的企业人设，请传入精确 persona_id。",
                "personas": matches,
            })
            raise SystemExit(2)
        cp = matches[0]
        pid = cp["persona_id"]
        now = _now_iso()
        bindings = _load_bindings(bindings_path)
        wb = bindings.setdefault("wechat_bindings", {})
        rec = wb.get(wx_key) or {
            "wxid": wx_key,
            "display_name": (args.name or cp.get("nickname") or "").strip(),
            "default_persona_id": None,
            "personas": [],
            "updated_at": now,
        }
        if args.name:
            rec["display_name"] = args.name.strip()
        personas: list[dict[str, Any]] = list(rec.get("personas") or [])
        existing = next((p for p in personas if str(p.get("persona_id")) == pid), None)
        if existing is None:
            entry = {
                "persona_id": pid,
                "employee_user_id": cp["employee_user_id"],
                "persona_name": cp["persona_name"],
                "nickname": cp.get("nickname") or "",
                "aliases": list(dict.fromkeys(new_aliases)),
                "bound_at": now,
            }
            personas.append(entry)
        else:
            existing["employee_user_id"] = cp["employee_user_id"]
            existing["persona_name"] = cp["persona_name"]
            existing["nickname"] = cp.get("nickname") or ""
            if args.replace_aliases:
                existing["aliases"] = list(dict.fromkeys(new_aliases))
            elif new_aliases:
                al = list(existing.get("aliases") or [])
                for a in new_aliases:
                    if a not in al:
                        al.append(a)
                existing["aliases"] = al
            entry = existing
        rec["personas"] = personas
        if args.default or not rec.get("default_persona_id") or len(personas) == 1:
            rec["default_persona_id"] = pid
        rec["updated_at"] = now
        wb[wx_key] = rec
        _save_bindings(bindings_path, bindings)
        print_json({
            "status": "bound_wechat",
            "wxid": wx_key,
            "display_name": rec.get("display_name"),
            "default_persona_id": rec.get("default_persona_id"),
            "persona": entry,
            "personas": personas,
            "bindings_file": str(bindings_path),
        })
    with_session(args, run)


def cmd_unbind_wechat(args: argparse.Namespace) -> None:
    bindings_path = resolve_bindings_path(args)
    wx_key = args.wxid.strip()
    bindings = _load_bindings(bindings_path)
    wb = bindings.setdefault("wechat_bindings", {})
    rec = wb.get(wx_key)
    if not rec:
        die(f"No WeChat binding found for wxid={wx_key}.")
    now = _now_iso()
    if args.persona:
        personas: list[dict[str, Any]] = list(rec.get("personas") or [])
        matches = _match_personas(personas, args.persona)
        if len(matches) != 1:
            die(f"Expected exactly 1 bound persona matching '{args.persona}', found {len(matches)}.")
        target = matches[0]
        if args.alias:
            target["aliases"] = [a for a in (target.get("aliases") or []) if a.strip().lower() != args.alias.strip().lower()]
            action = "alias_removed"
        else:
            rec["personas"] = [p for p in personas if str(p.get("persona_id")) != str(target.get("persona_id"))]
            if str(rec.get("default_persona_id")) == str(target.get("persona_id")):
                rec["default_persona_id"] = rec["personas"][0]["persona_id"] if len(rec["personas"]) == 1 else None
            action = "persona_unbound"
        rec["updated_at"] = now
        wb[wx_key] = rec
        _save_bindings(bindings_path, bindings)
        print_json({"status": action, "wxid": wx_key, "record": rec})
    else:
        removed = wb.pop(wx_key)
        _save_bindings(bindings_path, bindings)
        print_json({"status": "wechat_unbound", "wxid": wx_key, "removed": removed})


def cmd_list_wechat_bindings(args: argparse.Namespace) -> None:
    bindings_path = resolve_bindings_path(args)
    bindings = _load_bindings(bindings_path)
    wb = bindings.get("wechat_bindings") or {}
    if args.wxid:
        print_json({"bindings_file": str(bindings_path), "wxid": args.wxid, "record": wb.get(args.wxid)})
        return
    print_json({"bindings_file": str(bindings_path), "wechat_bindings": wb})


def cmd_resolve_wechat(args: argparse.Namespace) -> None:
    bindings_path = resolve_bindings_path(args)
    with_session(
        args,
        lambda sess: print_json({
            "status": "resolved",
            "wxid": args.wxid.strip(),
            "persona": _resolve_wechat_binding(sess, bindings_path, args.wxid, args.persona),
        }),
    )


def cmd_group_single_article(args: argparse.Namespace) -> None:
    bindings_path = resolve_bindings_path(args)
    fav_ids = parse_csv_ints(args.favorite_ids)[:2]

    def run(sess: LingbiSession) -> None:
        persona = _resolve_wechat_binding(sess, bindings_path, args.wxid, args.persona)
        pid = str(persona["persona_id"])
        emp_uid = int(persona["employee_user_id"])
        pname = str(persona.get("persona_name") or "未命名人设")

        topic_id = args.topic_id
        topic_title = (args.topic_title or "").strip()
        topic_source = "manual" if topic_id is None else "topic_id"

        if args.random_topic and not topic_title:
            tres = sess.api("GET", "/api/v1/company/topics", params={"page": 1, "page_size": 50})
            items = tres.get("items", []) if isinstance(tres, dict) else []
            candidates = [
                (it.get("id"), str(it.get("title") or "").strip())
                for it in items
                if isinstance(it, dict) and str(it.get("title") or "").strip()
            ]
            if not candidates:
                print_json({
                    "status": "no_topics_available",
                    "message": "企业选题库为空，请自拟一个 --topic-title 后重试。",
                    "persona": persona,
                })
                raise SystemExit(3)
            topic_id, topic_title = random.choice(candidates)
            topic_source = "company_topic"

        if not topic_title:
            die("Provide --topic-title or --random-topic.")

        prompt_id = _resolve_default_prompt_id(sess, args.prompt_id)
        body = {
            "source_topic_id": topic_id,
            "source_topic_title": topic_title,
            "source_topic_content": (args.topic_content or None),
            "prompt_id": prompt_id,
            "first_employee_user_id": emp_uid,
            "first_persona_id": pid,
            "favorite_ids": fav_ids,
        }
        if args.dry_run:
            print_json({
                "dry_run": True,
                "wxid": args.wxid.strip(),
                "persona": persona,
                "topic_source": topic_source,
                "request": body,
            })
            return

        res = sess.sse("/api/v1/company/content-productions/sample/generate", body, timeout=args.timeout)
        title_out = (res.get("title") or topic_title).strip()
        content_out = (res.get("content") or "").strip()
        payload = {
            "status": "generated",
            "wxid": args.wxid.strip(),
            "employee_user_id": emp_uid,
            "persona_id": pid,
            "persona_name": pname,
            "topic_id": topic_id,
            "topic_title": topic_title,
            "topic_source": topic_source,
            "prompt_id": prompt_id,
            "favorite_ids": fav_ids,
            "title": title_out,
            "content": content_out,
        }
        if args.out:
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            payload["saved_json"] = str(out_path.resolve())
        if args.out_dir:
            exp = _export_single_article_txt(Path(args.out_dir), pname, title_out, content_out)
            payload["exported_file"] = exp["path"]
            payload["bytes"] = exp["bytes"]
            payload["media_line"] = exp["media_line"]
        print_json(payload)
    with_session(args, run)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Pure-HTTP CLI for lingbi.chat enterprise & personal iLink workflows.")
    p.add_argument("--base-url", default=None, help="Override API base URL (default: https://lingbi.chat)")
    p.add_argument("--session-file", default=None, help="Override session JSON path")
    p.add_argument("--bindings-file", default=None, help="Override bindings JSON path")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("check-network", help="Verify DNS (non-Fake-IP) and HTTPS reachability")
    s.set_defaults(func=cmd_check_network)

    s = sub.add_parser("login", help="Password login and optional enterprise workspace selection")
    s.add_argument("--phone", default=None)
    s.add_argument("--password", default=None)
    s.add_argument("--account", default=None, help="Match account_label/company_name substring")
    s.add_argument("--account-id", type=int, default=None)
    s.add_argument("--company-id", type=int, default=None)
    s.add_argument("--no-save-session", action="store_true")
    s.set_defaults(func=cmd_login)

    sub.add_parser("whoami", help="Show current user and linked accounts").set_defaults(func=cmd_whoami)
    sub.add_parser("refresh", help="Refresh access token using quill_refresh cookie").set_defaults(func=cmd_refresh)

    s = sub.add_parser("switch-account", help="Switch active account by account_id")
    s.add_argument("--account-id", type=int, required=True)
    s.set_defaults(func=cmd_switch_account)

    sub.add_parser("logout", help="Log out and remove local session file").set_defaults(func=cmd_logout)

    sub.add_parser("workspace", help="Show current company workspace and members").set_defaults(func=cmd_simple_get("/api/v1/company/current"))
    sub.add_parser("personas", help="List employee personas (needed for targets)").set_defaults(func=cmd_simple_get("/api/v1/company/current/employee-personas"))
    sub.add_parser("prompts", help="List available writing style prompts").set_defaults(func=cmd_simple_get("/api/v1/user/topic-prompts"))
    sub.add_parser("assigned-creations", help="List drafts assigned to current user by company").set_defaults(func=cmd_simple_get("/api/v1/creations/assigned-by-company"))
    sub.add_parser("my-favorites", help="List current user's personal favorites (includes distributed items)").set_defaults(func=cmd_simple_get("/api/v1/favorites"))

    s = sub.add_parser("topics", help="List enterprise topics")
    s.add_argument("--page", type=int, default=1)
    s.add_argument("--page-size", type=int, default=20)
    s.add_argument("--keyword", default=None)
    s.set_defaults(func=cmd_topics)

    s = sub.add_parser("images", help="List enterprise image library")
    s.add_argument("--page", type=int, default=1)
    s.add_argument("--page-size", type=int, default=24)
    s.set_defaults(func=cmd_images)

    s = sub.add_parser("upload-images", help="Upload images to enterprise image library (supports --from-chat full original batch)")
    s.add_argument("files", nargs="*")
    s.add_argument("--from-chat", default="", help="Fetch full recent image burst + true originals (*_h.dat) from local WeChat bridge")
    s.add_argument("--sender", default="", help="Filter --from-chat images by sender display name substring")
    s.add_argument("--limit", type=int, default=60, help="Lookback message count when using --from-chat (default 60)")
    s.add_argument("--hours", type=float, default=24.0, help="Lookback hours when using --from-chat (default 24)")
    s.add_argument("--all-recent", action="store_true", help="Include all matching images in --limit/--hours instead of latest contiguous burst")
    s.add_argument("--bridge-url", default="http://127.0.0.1:18790", help="Local wechat-bridge HTTP API base URL")
    s.add_argument("--dry-run", action="store_true", help="With --from-chat, only fetch/hydrate originals and print metadata without uploading")
    s.set_defaults(func=cmd_upload_images)

    s = sub.add_parser("delete-image", help="Delete an image from the enterprise image library")
    s.add_argument("image_id", type=int)
    s.set_defaults(func=cmd_delete_image)

    s = sub.add_parser("list-productions", help="List content production batches")
    s.add_argument("--page", type=int, default=1)
    s.add_argument("--page-size", type=int, default=20)
    s.add_argument("--keyword", default=None)
    s.set_defaults(func=cmd_list_productions)

    s = sub.add_parser("get-production", help="Get detail for a content production batch")
    s.add_argument("production_id", type=int)
    s.set_defaults(func=cmd_get_production)

    s = sub.add_parser("generate-sample", help="Generate sample draft via SSE")
    add_sample_base_args(s)
    s.add_argument("--timeout", type=float, default=180.0)
    s.add_argument("--out", default=None, help="Write {title, content} JSON to file")
    s.set_defaults(func=cmd_generate_sample)

    s = sub.add_parser("followup-sample", help="Revise sample draft via SSE")
    add_sample_base_args(s)
    s.add_argument("--message", required=True)
    s.add_argument("--sample-file", default=None)
    s.add_argument("--previous-title", default=None)
    s.add_argument("--previous-content", default=None)
    s.add_argument("--previous-content-file", default=None)
    s.add_argument("--timeout", type=float, default=180.0)
    s.add_argument("--out", default=None)
    s.set_defaults(func=cmd_followup_sample)

    s = sub.add_parser("create-production", help="Confirm sample and create production batch")
    add_sample_base_args(s)
    s.add_argument("--sample-file", default=None)
    s.add_argument("--sample-title", default=None)
    s.add_argument("--sample-content", default=None)
    s.add_argument("--sample-content-file", default=None)
    s.set_defaults(func=cmd_create_production)

    s = sub.add_parser("generate-articles", help="Batch generate employee articles (auto-streams SSE concurrently)")
    s.add_argument("production_id", type=int)
    s.add_argument("--targets", default=None, help="Comma-separated employee_user_id:persona_id pairs")
    s.add_argument("--all-personas", action="store_true", help="One latest active persona per member")
    s.add_argument("--image-source", choices=["none", "platform", "company"], default="none")
    s.add_argument("--company-image-id", type=int, default=None)
    s.add_argument("--no-stream", action="store_true", help="Only create generating stub rows without running SSE")
    s.add_argument("--timeout", type=float, default=180.0)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_generate_articles)

    s = sub.add_parser("export-articles", help="Export production articles as '{persona}_{title}.txt' files")
    s.add_argument("production_id", type=int)
    s.add_argument("--out-dir", required=True, help="Output directory for exported .txt files")
    s.add_argument("--article-ids", default=None, help="Comma-separated article IDs filter")
    s.add_argument("--print-media", action="store_true", help="Output only MEDIA:/abs/path lines")
    s.set_defaults(func=cmd_export_articles)

    s = sub.add_parser("update-article", help="Edit a generated employee article")
    s.add_argument("production_id", type=int)
    s.add_argument("article_id", type=int)
    s.add_argument("--title", required=True)
    s.add_argument("--content", default=None)
    s.add_argument("--content-file", default=None)
    s.add_argument("--image-source", choices=["none", "platform", "company"], default="none")
    s.add_argument("--company-image-id", type=int, default=None)
    s.set_defaults(func=cmd_update_article)

    s = sub.add_parser("regenerate-article", help="Regenerate an employee article via SSE")
    s.add_argument("production_id", type=int)
    s.add_argument("article_id", type=int)
    s.add_argument("--timeout", type=float, default=180.0)
    s.add_argument("--out", default=None)
    s.set_defaults(func=cmd_regenerate_article)

    s = sub.add_parser("delete-article", help="Delete a generated employee article")
    s.add_argument("production_id", type=int)
    s.add_argument("article_id", type=int)
    s.set_defaults(func=cmd_delete_article)

    s = sub.add_parser("assign-articles", help="Distribute generated articles to employees")
    s.add_argument("production_id", type=int)
    s.add_argument("--article-ids", default=None, help="Comma-separated article IDs")
    s.add_argument("--all-unassigned", action="store_true")
    s.add_argument("--export-dir", default=None, help="Also export assigned articles as '{persona}_{title}.txt' files")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_assign_articles)

    s = sub.add_parser("ingest-file", help="Extract text from PDF/DOCX/MD/TXT/HTML and upload to enterprise favorites")
    s.add_argument("file_path")
    s.add_argument("--title", default=None)
    s.add_argument("--allow-duplicate", action="store_true")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_ingest_file)

    s = sub.add_parser("my-personas", help="List current account's personas merged with local bindings")
    s.add_argument("--include-system", action="store_true")
    s.set_defaults(func=cmd_my_personas)

    sub.add_parser("sync-personas", help="Sync current account's personas into bindings.json").set_defaults(func=cmd_sync_personas)

    s = sub.add_parser("bind-persona", help="Bind aliases and/or default status to a persona of the current account")
    s.add_argument("persona", help="persona_id, exact persona_name, or existing alias")
    s.add_argument("--alias", default=None, help="Comma-separated alias(es) to attach")
    s.add_argument("--replace-aliases", action="store_true")
    s.add_argument("--default", action="store_true", help="Set as local default persona for this account")
    s.add_argument("--sync-server-default", action="store_true", help="Also call PATCH /api/v1/persona/{id}/set-default")
    s.set_defaults(func=cmd_bind_persona)

    s = sub.add_parser("unbind-persona", help="Remove a persona binding or one alias from bindings.json")
    s.add_argument("persona")
    s.add_argument("--alias", default=None)
    s.set_defaults(func=cmd_unbind_persona)

    s = sub.add_parser("list-bindings", help="Show bound personas and default persona for current (or all) accounts")
    s.add_argument("--all-accounts", action="store_true")
    s.set_defaults(func=cmd_list_bindings)

    s = sub.add_parser("resolve-persona", help="Resolve which persona to use for the current account")
    s.add_argument("--persona", default=None)
    s.set_defaults(func=cmd_resolve_persona)

    s = sub.add_parser("my-topics", help="Fetch persona-recommended topics and (if available) company topics")
    s.add_argument("--persona", default=None)
    s.add_argument("--page", type=int, default=1)
    s.add_argument("--page-size", type=int, default=20)
    s.add_argument("--keyword", default=None)
    s.set_defaults(func=cmd_my_topics)

    s = sub.add_parser("draft-article", help="Generate a personal article via project-drafts SSE for the current account")
    s.add_argument("--persona", default=None, help="persona_id, persona_name, or bound alias")
    s.add_argument("--topic-title", default=None)
    s.add_argument("--topic-id", type=int, default=None)
    s.add_argument("--random-topic", action="store_true")
    s.add_argument("--prompt-id", type=int, default=None)
    s.add_argument("--favorite-ids", default=None, help="Comma-separated personal favorite IDs (max 2)")
    s.add_argument("--out", default=None, help="Save generated draft JSON to file")
    s.add_argument("--out-dir", default=None, help="Export '{persona}_{title}.txt' and print media_line")
    s.add_argument("--timeout", type=float, default=180.0)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_draft_article)

    s = sub.add_parser("followup-draft", help="Revise a personal draft via generation-session SSE")
    s.add_argument("draft_id")
    s.add_argument("--message", required=True)
    s.add_argument("--draft-file", default=None)
    s.add_argument("--persona", default=None)
    s.add_argument("--topic-title", default=None)
    s.add_argument("--topic-id", type=int, default=None)
    s.add_argument("--prompt-id", type=int, default=None)
    s.add_argument("--favorite-ids", default=None)
    s.add_argument("--previous-title", default=None)
    s.add_argument("--previous-content", default=None)
    s.add_argument("--out", default=None)
    s.add_argument("--out-dir", default=None)
    s.add_argument("--timeout", type=float, default=180.0)
    s.set_defaults(func=cmd_followup_draft)

    s = sub.add_parser("open-assigned-draft", help="Open a company-assigned creation as an editable workbench draft")
    s.add_argument("creation_id", type=int)
    s.add_argument("--out", default=None, help="Save draft JSON for followup-draft")
    s.set_defaults(func=cmd_open_assigned_draft)

    s = sub.add_parser("bind-wechat", help="Bind a WeChat group member wxid to a company employee persona (supports multiple)")
    s.add_argument("wxid")
    s.add_argument("persona", help="persona_id, persona_name, or nickname substring")
    s.add_argument("--name", default=None, help="WeChat display name label")
    s.add_argument("--alias", default=None, help="Comma-separated alias(es)")
    s.add_argument("--replace-aliases", action="store_true")
    s.add_argument("--default", action="store_true", help="Set as default persona for this wxid")
    s.set_defaults(func=cmd_bind_wechat)

    s = sub.add_parser("unbind-wechat", help="Remove a WeChat wxid binding, persona, or alias")
    s.add_argument("wxid")
    s.add_argument("--persona", default=None)
    s.add_argument("--alias", default=None)
    s.set_defaults(func=cmd_unbind_wechat)

    s = sub.add_parser("list-wechat-bindings", help="List WeChat group wxid -> persona bindings")
    s.add_argument("--wxid", default=None)
    s.set_defaults(func=cmd_list_wechat_bindings)

    s = sub.add_parser("resolve-wechat", help="Resolve bound persona for a WeChat group wxid (exit 4 if unbound, 2 if ambiguous)")
    s.add_argument("wxid")
    s.add_argument("--persona", default=None)
    s.set_defaults(func=cmd_resolve_wechat)

    s = sub.add_parser("group-single-article", help="Generate one article in group mode for a bound wxid (exit 4 if unbound)")
    s.add_argument("--wxid", required=True)
    s.add_argument("--persona", default=None)
    s.add_argument("--topic-title", default=None)
    s.add_argument("--topic-id", type=int, default=None)
    s.add_argument("--topic-content", default=None)
    s.add_argument("--random-topic", action="store_true")
    s.add_argument("--prompt-id", type=int, default=None)
    s.add_argument("--favorite-ids", default=None, help="Comma-separated enterprise favorite IDs (max 2)")
    s.add_argument("--out", default=None)
    s.add_argument("--out-dir", default=None, help="Export '{persona}_{title}.txt' and print media_line")
    s.add_argument("--timeout", type=float, default=180.0)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_group_single_article)

    s = sub.add_parser("list-favorites", help="List enterprise favorites")
    s.add_argument("--title", default=None)
    s.set_defaults(func=cmd_list_favorites)

    s = sub.add_parser("add-favorite-url", help="Add enterprise favorite by URL")
    s.add_argument("url")
    s.set_defaults(func=cmd_add_favorite_url)

    s = sub.add_parser("add-favorite-manual", help="Add enterprise favorite manually")
    s.add_argument("--title", required=True)
    s.add_argument("--description", default=None)
    s.add_argument("--description-file", default=None)
    s.set_defaults(func=cmd_add_favorite_manual)

    s = sub.add_parser("update-favorite", help="Update enterprise favorite")
    s.add_argument("favorite_id", type=int)
    s.add_argument("--title", required=True)
    s.add_argument("--description", default=None)
    s.add_argument("--description-file", default=None)
    s.set_defaults(func=cmd_update_favorite)

    s = sub.add_parser("delete-favorite", help="Delete enterprise favorite")
    s.add_argument("favorite_id", type=int)
    s.set_defaults(func=cmd_delete_favorite)

    s = sub.add_parser("distribute-favorites", help="Distribute enterprise favorites to members")
    s.add_argument("--favorite-ids", required=True, help="Comma-separated favorite IDs")
    s.add_argument("--target-mode", choices=["selected", "all"], default="selected")
    s.add_argument("--member-user-ids", default=None, help="Comma-separated member user IDs (required for selected)")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_distribute_favorites)

    sub.add_parser("get-profile", help="Get current company overall profile").set_defaults(func=cmd_simple_get("/api/v1/company/current/overall-profile"))

    s = sub.add_parser("update-profile", help="Replace current company overall profile from JSON file")
    s.add_argument("--file", required=True, help="Path to JSON file containing overall-profile fields")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_update_profile)

    sub.add_parser("list-templates", help="List company persona templates").set_defaults(func=cmd_simple_get("/api/v1/company/current/persona-templates"))

    s = sub.add_parser("create-template", help="Create a company persona template using 0-based overall-profile indices")
    s.add_argument("--name", required=True)
    s.add_argument("--business-focus-index", type=int, required=True)
    s.add_argument("--target-user-index", type=int, required=True)
    s.add_argument("--kos-persona-index", type=int, required=True)
    s.set_defaults(func=cmd_create_template)

    s = sub.add_parser("update-template", help="Update a company persona template by ID")
    s.add_argument("template_id", type=int)
    s.add_argument("--name", default=None)
    s.add_argument("--business-focus-index", type=int, default=None)
    s.add_argument("--target-user-index", type=int, default=None)
    s.add_argument("--kos-persona-index", type=int, default=None)
    s.set_defaults(func=cmd_update_template)

    s = sub.add_parser("delete-template", help="Delete a company persona template by ID")
    s.add_argument("template_id", type=int)
    s.set_defaults(func=cmd_delete_template)

    s = sub.add_parser("update-persona", help="Update an assigned employee persona by ID")
    s.add_argument("persona_id", type=int)
    s.add_argument("--file", required=True, help="Path to JSON file containing persona fields")
    s.set_defaults(func=cmd_update_persona)

    return p


def main() -> None:
    load_dotenv(default_state_dir() / ".env")
    if not is_hermes_profile():
        load_dotenv(SKILL_DIR / ".env")
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
