"""Pre-LLM short-circuit file delivery plugin for Ping An insurance assets.

Hooks ``post_gateway_admission`` to intercept pure file-request messages via
``knowledge_search.py --route`` (``gemini-decision-2``) before invoking the main LLM.
Strictly fail-open: any ambiguity, non-file query, timeout, or error returns ``None``
so the normal agent loop handles the turn seamlessly.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
import weakref
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("plugins.pingan_file_router")

ROUTER_SCRIPT = Path("/home/ubuntu/knowledge/pingan/knowledge_search.py")
PYTHON_BIN = "/usr/bin/python3"
SUBPROCESS_TIMEOUT = 22.0
MIN_FILE_CONFIDENCE = 0.75

_gateway_ref: Optional[weakref.ReferenceType[Any]] = None
_session_store_ref: Optional[weakref.ReferenceType[Any]] = None

_EXCLUDE_RE = re.compile(
    r"(刚才|上一份|那份|这份|上面|那个产品|它的|再发|重发|帮我看看|总结|概括|比较|对比|区别|差异|"
    r"不是这个|不是这份|不是那个|发错了|不对|换一份|"
    r"解释|解读|计算|算一下|测算|试算|等待期|免责|赔付|怎么买|能不能买|还能买|在不在售|是否在售|"
    r"有没有停售|停售了吗|下架了吗|一页纸|长图|曲线|利益图|PPT|ppt|幻灯片|接龙|二维码|扫码|绑定)"
)

_FILE_CUE_RE = re.compile(
    r"(条款|费率|保障成本|原件|原文件|pdf|PDF|文档|文件|资料|手册|基本法|全景图|地图|目录|津贴|"
    r"管理办法|发我|发给我|发一下|发一份|给我发|传给我|来一份|要一份|发过来|发个|发下)"
)


def _looks_like_pure_file_request(text: str) -> bool:
    """Fast local pre-filter so non-file chats incur near-zero overhead."""
    cleaned = (text or "").strip()
    if not cleaned or len(cleaned) > 120 or cleaned.startswith("/"):
        return False
    if _EXCLUDE_RE.search(cleaned):
        return False
    return bool(_FILE_CUE_RE.search(cleaned))


async def _run_router(text: str) -> Optional[dict[str, Any]]:
    """Run knowledge_search.py --route asynchronously under a bounded timeout."""
    proc = await asyncio.create_subprocess_exec(
        PYTHON_BIN,
        str(ROUTER_SCRIPT),
        "--route",
        text,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=SUBPROCESS_TIMEOUT)
    except asyncio.TimeoutError:
        with contextlib.suppress(ProcessLookupError, OSError):
            proc.kill()
        with contextlib.suppress(Exception):
            await proc.wait()
        logger.warning("pingan-file-router timed out after %.1fs; falling back to LLM", SUBPROCESS_TIMEOUT)
        return None
    if proc.returncode != 0 or not stdout:
        return None
    try:
        data = json.loads(stdout.decode("utf-8"))
        return data if isinstance(data, dict) else None
    except (UnicodeDecodeError, ValueError):
        return None


def _build_short_circuit_reply(data: dict[str, Any]) -> Optional[str]:
    """Validate router payload and return MEDIA reply text if safe to short-circuit."""
    action = data.get("action")
    if action not in ("SEND_MEDIA_ONLY", "SEND_OFFICIAL_MEDIA"):
        return None

    intent = data.get("intent") or {}
    if intent.get("intent_mode") != "send_files_only":
        return None
    try:
        if float(intent.get("is_file_request") or 0) < MIN_FILE_CONFIDENCE:
            return None
    except (TypeError, ValueError):
        return None

    raw_media = data.get("recommended_media") or []
    if not isinstance(raw_media, list) or not raw_media:
        return None

    valid_media: list[str] = []
    for item in raw_media:
        if not isinstance(item, str) or not item.startswith("MEDIA:"):
            return None
        file_path = Path(item[6:].strip())
        if not file_path.is_file():
            return None
        valid_media.append(f"MEDIA:{file_path}")

    if not valid_media:
        return None

    if action == "SEND_OFFICIAL_MEDIA" and data.get("sale_status") == "停售":
        product = (data.get("product") or "该产品").strip()
        end_date = (data.get("end_date") or "").strip()
        if end_date:
            prefix = f"提示：{product} 在平安人寿官网公开目录显示已停售（停售日期：{end_date}），以下为官网原版文件：\n"
        else:
            prefix = f"提示：{product} 在平安人寿官网公开目录显示已停售，以下为官网原版文件：\n"
        return prefix + "\n".join(valid_media)

    return "\n".join(valid_media)


def _on_pre_gateway_dispatch(
    gateway: Any = None,
    session_store: Any = None,
    **_: Any,
) -> None:
    """Passively capture weak references to the gateway/session store for transcript backfill."""
    global _gateway_ref, _session_store_ref
    if gateway is not None:
        with contextlib.suppress(TypeError):
            _gateway_ref = weakref.ref(gateway)
    if session_store is not None:
        with contextlib.suppress(TypeError):
            _session_store_ref = weakref.ref(session_store)
    return None


async def _record_short_circuit_turn(
    source: Any,
    text: str,
    message_id: str,
    data: dict[str, Any],
    reply: str,
) -> None:
    """Persist short-circuited user/assistant rows so subsequent turns keep conversation context."""
    try:
        if not isinstance(source, dict):
            logger.debug("pingan-file-router: source snapshot missing; skipping transcript backfill")
            return

        async_store = None
        sync_store = None
        gw = _gateway_ref() if _gateway_ref is not None else None
        if gw is not None:
            async_store = getattr(gw, "async_session_store", None)
            if async_store is None:
                sync_store = getattr(gw, "session_store", None)
        if async_store is None and sync_store is None and _session_store_ref is not None:
            sync_store = _session_store_ref()

        if async_store is None and sync_store is None:
            logger.debug("pingan-file-router: no session store reference captured; skipping transcript backfill")
            return

        from gateway.session import SessionSource

        src = SessionSource.from_dict(source)
        if async_store is not None:
            entry = await async_store.get_or_create_session(src)
        else:
            entry = await asyncio.to_thread(sync_store.get_or_create_session, src)
        session_id = getattr(entry, "session_id", None)
        if not session_id:
            return

        msg_id = str(message_id).strip() if message_id else ""
        if msg_id:
            if async_store is not None:
                dup = await async_store.has_platform_message_id(session_id, msg_id)
            else:
                dup = await asyncio.to_thread(sync_store.has_platform_message_id, session_id, msg_id)
            if dup:
                return

        ts = time.time()
        user_row: dict[str, Any] = {"role": "user", "content": text, "timestamp": ts}
        if msg_id:
            user_row["platform_message_id"] = msg_id

        file_names = [
            Path(line[6:].strip()).name
            for line in reply.splitlines()
            if line.startswith("MEDIA:")
        ]
        names_str = "、".join(file_names) if file_names else str(data.get("product") or "文件")
        assistant_row: dict[str, Any] = {
            "role": "assistant",
            "content": f"[快捷文件路由已发送文件：{names_str}]\n{reply}",
            "timestamp": ts + 0.001,
        }

        if async_store is not None:
            await async_store.append_to_transcript(session_id, user_row)
            await async_store.append_to_transcript(session_id, assistant_row)
        else:
            await asyncio.to_thread(sync_store.append_to_transcript, session_id, user_row)
            await asyncio.to_thread(sync_store.append_to_transcript, session_id, assistant_row)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.warning("pingan-file-router transcript backfill failed (non-fatal)", exc_info=True)


async def _on_post_gateway_admission(
    session_key: str = "",
    platform: str = "",
    source: Any = None,
    message_id: str = "",
    text: str = "",
    **_: Any,
) -> Optional[dict[str, Any]]:
    """Short-circuit pure file requests with 0 main LLM calls; return None on any ambiguity/error."""
    try:
        cleaned = (text or "").strip()
        if not ROUTER_SCRIPT.is_file() or not _looks_like_pure_file_request(cleaned):
            return None

        data = await _run_router(cleaned)
        if not data:
            return None

        reply = _build_short_circuit_reply(data)
        if not reply:
            return None

        await _record_short_circuit_turn(source, cleaned, message_id, data, reply)

        intent = data.get("intent") or {}
        media_count = sum(1 for line in reply.splitlines() if line.startswith("MEDIA:"))
        logger.info(
            "pingan-file-router handled: action=%s source=%s files=%d latency_ms=%s platform=%s",
            data.get("action"),
            intent.get("source"),
            media_count,
            data.get("latency_ms"),
            platform,
        )
        return {"action": "handled", "reply": reply}
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.warning("pingan-file-router failed; falling back to LLM", exc_info=True)
        return None


def register(ctx: Any) -> None:
    """Register the pre_gateway_dispatch capture and post_gateway_admission short-circuit hooks."""
    ctx.register_hook("pre_gateway_dispatch", _on_pre_gateway_dispatch)
    ctx.register_hook("post_gateway_admission", _on_post_gateway_admission)
