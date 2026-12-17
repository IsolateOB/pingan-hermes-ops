import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


ROOT = Path("/home/ubuntu/.hermes")
UV = ROOT / "bin/uv"
PYTHON = ROOT / "tools/python-3.14.9+20261021-linux-x64/bin/python3"
ZONE = ZoneInfo("Asia/Shanghai")
DM = re.compile(r"[A-Za-z0-9_-]+@im\.wechat")
PROFILE = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}")
DECISION = ROOT / "cron/workday-checkin-day.json"
BRIDGE_URL = "http://127.0.0.1:18790"
BRIDGE_GROUPS = ("凤鸣九霄部家族办公室",)
CALENDAR_URLS = (
    "https://raw.githubusercontent.com/NateScarlet/holiday-cn/master/{year}.json",
    "https://cdn.jsdelivr.net/gh/NateScarlet/holiday-cn@master/{year}.json",
)


def parse_calendar(payload, year, *, annual):
    if not isinstance(payload, dict) or type(payload.get("year")) is not int or payload["year"] != year:
        raise ValueError("unexpected calendar year")
    papers = payload.get("papers")
    if not isinstance(papers, list) or not any(
        isinstance(paper, str) and urlsplit(paper).scheme == "https"
        and urlsplit(paper).hostname in {"www.gov.cn", "gov.cn"}
        for paper in papers
    ):
        raise ValueError("missing official notice")
    records = payload.get("days")
    if not isinstance(records, list) or len(records) > 150:
        raise ValueError("invalid calendar records")
    days = {}
    for record in records:
        day = date.fromisoformat(record["date"])
        off = record["isOffDay"]
        if abs(day.year - year) > 1 or type(off) is not bool or (day in days and days[day] != off):
            raise ValueError("invalid calendar day")
        days[day] = off
    if annual and not any(day.year == year and day.month == 10 and off for day, off in days.items()):
        raise ValueError("annual notice not yet available")
    return days


def online_calendar(year, *, annual):
    missing = []
    for template in CALENDAR_URLS:
        try:
            request = Request(template.format(year=year), headers={"Accept": "application/json",
                                                                   "Cache-Control": "no-cache"})
            with urlopen(request, timeout=8) as response:
                body = response.read(131073)
            if len(body) > 131072:
                raise ValueError("calendar too large")
            return parse_calendar(json.loads(body), year, annual=annual)
        except HTTPError as exc:
            missing.append(exc.code == 404)
        except (OSError, ValueError, TypeError, KeyError):
            missing.append(False)
    if missing and all(missing):
        raise FileNotFoundError("calendar not published")
    raise ValueError("could not load a valid calendar")


def online_overrides(day):
    days = online_calendar(day.year, annual=True)
    # The following year's published notice can include a date in late December.
    if day.month == 12:
        try:
            days.update(online_calendar(day.year + 1, annual=False))
        except FileNotFoundError:
            pass
    return days


def online_workday(day):
    days = online_overrides(day)
    return not days[day] if day in days else day.weekday() < 5


def refresh(day):
    try:
        value = online_workday(day)
        status = "checked"
    except (OSError, ValueError):
        value = None
        status = "calendar_unavailable"
    result = {"date": day.isoformat(), "workday": value, "status": status}
    with NamedTemporaryFile("w", encoding="utf-8", dir=DECISION.parent,
                            prefix=".workday-checkin-", delete=False) as stream:
        pending = Path(stream.name)
        json.dump(result, stream)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        pending.replace(DECISION)
    finally:
        pending.unlink(missing_ok=True)
    return result


def saved_workday(day):
    try:
        record = json.loads(DECISION.read_text(encoding="utf-8"))
        if record.get("date") == day.isoformat() and type(record.get("workday")) is bool:
            return record["workday"]
    except (OSError, ValueError, AttributeError):
        pass
    return None


def registered_profiles():
    state = json.loads((ROOT / "gateway_state.json").read_text(encoding="utf-8"))
    if state.get("gateway_state") not in {"running", "degraded"}:
        raise RuntimeError("Gateway not available")
    served = set(state.get("served_profiles") or [])
    return sorted({name for key, adapter in state["platforms"].items()
                   if key.endswith(":weixin") and (name := key.rsplit(":", 1)[0]) in served
                   and PROFILE.fullmatch(name) and adapter.get("state") == "connected"})


def _unique_established_dm(home, pconfig):
    account = str((pconfig.extra or {}).get("account_id") or "")
    if not re.fullmatch(r"[A-Za-z0-9_.@-]+", account):
        return None
    cache = home / "weixin/accounts" / (account + ".context-tokens.json")
    if not cache.is_file():
        return None
    peers = [peer for peer, token in json.loads(cache.read_text(encoding="utf-8-sig")).items()
             if DM.fullmatch(peer) and isinstance(token, str) and token]
    return peers[0] if len(peers) == 1 else None


def reminder_text(attempt):
    assert attempt in (1, 2)
    return (f"\u6253\u5361\u63d0\u9192\uff08\u7b2c {attempt} \u6b21\uff09\uff1a"
            "\u8fd8\u6ca1\u6253\u5361\u7684\u8bdd\uff0c\u8bb0\u5f97\u6253\u5361\u3002")


def evening_text(day, kind):
    label = {"makeup": "\u8865\u73ed", "holiday": "\u653e\u5047"}[kind]
    return (f"{label}\u63d0\u9192\uff1a\u660e\u5929\uff08{day.month}\u6708{day.day}\u65e5\uff09"
            f"{label}\u3002")


def evening_kind(day):
    try:
        days = online_overrides(day)
    except (OSError, ValueError):
        return None
    if days.get(day) is False:
        return "makeup"
    if days.get(day) is True and days.get(day - timedelta(days=1)) is not True:
        return "holiday"
    return ""


def run_profile(name, mode, attempt, evening):
    import asyncio

    assert PROFILE.fullmatch(name) and name in registered_profiles()
    home = ROOT if name == "default" else ROOT / "profiles" / name
    assert home.resolve(strict=True) == home
    os.environ["HERMES_HOME"] = str(home)
    os.environ["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
    repo = ROOT / "hermes-agent"
    sys.path.insert(0, str(repo))
    from pm.environments import activate_dependencies

    activate_dependencies(repo)
    from hermes_constants import get_hermes_home
    from hermes_cli.send_cmd import _load_hermes_env
    from hermes_cli.plugins import discover_plugins
    from gateway.config import Platform, load_gateway_config
    from gateway.outbound.send import _send_to_platform

    assert Path(get_hermes_home()) == home
    _load_hermes_env()
    discover_plugins()
    platform = Platform("weixin")
    config = load_gateway_config()
    if platform not in config.get_connected_platforms():
        return "not_configured"
    pconfig = config.platforms[platform]
    configured = config.get_home_channel(platform)
    target = str(getattr(configured, "chat_id", "") or os.environ.get("WEIXIN_HOME_CHANNEL", "")).strip()
    if not target:
        target = _unique_established_dm(home, pconfig) or ""
    if not DM.fullmatch(target):
        return "no_unique_recipient"
    if mode == "audit":
        return "ready"
    # Match the standalone native Weixin sender with a verified profile-local DM.
    message = evening_text(*evening) if evening else reminder_text(attempt)
    outcome = asyncio.run(_send_to_platform(platform, pconfig, target, message))
    if outcome.get("success") and outcome.get("message_id"):
        return "accepted"
    error = str(outcome.get("error") or "")
    return "session_not_ready" if re.search(r"session not ready|session expired|prepare failed", error, re.I) else "send_failed"


def worker(name, mode, attempt, evening):
    # Never forward the parent's scoped gateway flags/credentials to another profile.
    env = {key: value for key, value in os.environ.items()
           if key in {"HOME", "PATH", "LANG", "LC_ALL", "TZ", "UV_CACHE_DIR"}}
    stamp = hashlib.sha256(name.encode("ascii")).hexdigest()[:10]
    try:
        args = [str(UV), "run", "--offline", "--no-project", "--python", str(PYTHON),
                "python", str(Path(__file__).resolve()), "--profile", name, "--mode", mode]
        if attempt is not None:
            args += ["--attempt", str(attempt)]
        if evening:
            day, kind = evening
            args += ["--evening-date", day.isoformat(), "--evening-kind", kind]
        proc = subprocess.run(args,
                              capture_output=True, text=True, timeout=40, env=env)
        if proc.returncode == 0 and proc.stdout.strip().splitlines():
            return stamp, proc.stdout.strip().splitlines()[-1]
        return stamp, "worker_error"
    except subprocess.TimeoutExpired:
        return stamp, "timeout_unknown"


def run_bridge_group(chat_name, mode, message):
    """Audit or dispatch a reminder to a Docker WeChat group via wechat-bridge."""
    try:
        if mode == "audit":
            req = Request(f"{BRIDGE_URL}/status", headers={"Accept": "application/json"})
            with urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return "ready" if data.get("ok") is True and data.get("state") == "main" else "bridge_not_ready"
        payload = json.dumps({"chat": chat_name, "text": message}, ensure_ascii=False).encode("utf-8")
        req = Request(
            f"{BRIDGE_URL}/send",
            data=payload,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        with urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return "accepted" if data.get("ok") is True and data.get("queued") is True else "send_failed"
    except (OSError, ValueError, HTTPError):
        return "bridge_unreachable"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", type=date.fromisoformat)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--makeup-eve", action="store_true")
    parser.add_argument("--preview-evening", type=date.fromisoformat)
    parser.add_argument("--evening-date", type=date.fromisoformat)
    parser.add_argument("--evening-kind", choices=("makeup", "holiday"))
    parser.add_argument("--mode", choices=("audit", "send"), default="send")
    parser.add_argument("--profile")
    parser.add_argument("--attempt", type=int, choices=(1, 2))
    parser.add_argument("--preview-attempt", type=int, choices=(1, 2))
    args = parser.parse_args()
    if args.preview_evening is not None:
        day = args.preview_evening
        kind = evening_kind(day)
        print(json.dumps({"date": day.isoformat(), "kind": kind,
                          "message": evening_text(day, kind) if kind else kind}, ensure_ascii=False))
        return
    if args.preview_attempt is not None:
        print(reminder_text(args.preview_attempt))
        return
    if args.date is not None:
        try:
            value = online_workday(args.date)
        except (OSError, ValueError):
            value = None
        print(json.dumps({"date": args.date.isoformat(), "workday": value}))
        return
    if args.profile:
        evening = (args.evening_date, args.evening_kind) if args.evening_date and args.evening_kind else None
        print(run_profile(args.profile, args.mode, args.attempt, evening))
        return
    now = datetime.now(ZONE)
    today = now.date()
    if args.refresh:
        print(json.dumps(refresh(today)))
        return
    attempt = evening = None
    if args.makeup_eve:
        if now.hour != 19:
            print(json.dumps({"date": today.isoformat(), "sent": 0, "reason": "outside_evening_slot"}))
            return
        tomorrow = today + timedelta(days=1)
        kind = evening_kind(tomorrow)
        if not kind:
            print(json.dumps({"date": tomorrow.isoformat(), "sent": 0,
                              "reason": "calendar_unavailable" if kind is None else "no_evening_notice"}))
            return
        evening = (tomorrow, kind)
    elif args.mode == "send":
        decision = saved_workday(today)
        if decision is not True:
            print(json.dumps({"date": today.isoformat(), "sent": 0,
                              "reason": "non_workday" if decision is False else "no_current_day_decision"}))
            return
        attempt = {11: 1, 12: 2}.get(now.hour) if now.minute >= 30 else None
        if attempt is None:
            print(json.dumps({"date": today.isoformat(), "sent": 0, "reason": "outside_reminder_slot"}))
            return
    profiles = registered_profiles()
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda name: worker(name, args.mode, attempt, evening), profiles))
    bridge_msg = evening_text(*evening) if evening else (reminder_text(attempt) if attempt is not None else "")
    bridge_results = {chat: run_bridge_group(chat, args.mode, bridge_msg) for chat in BRIDGE_GROUPS}
    counts = {status: sum(value == status for _, value in results) for status in {value for _, value in results}}
    ok = "ready" if args.mode == "audit" else "accepted"
    print(json.dumps({"date": today.isoformat(), "mode": args.mode, "profiles": len(profiles),
                      "counts": counts, "exceptions": [r for r in results if r[1] != ok],
                      "bridge_groups": bridge_results}, ensure_ascii=False))


if __name__ == "__main__":
    main()
