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
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("plugins.pingan_file_router")

ROUTER_SCRIPT = Path("/home/ubuntu/knowledge/pingan/knowledge_search.py")
PYTHON_BIN = "/usr/bin/python3"
SUBPROCESS_TIMEOUT = 22.0
MIN_FILE_CONFIDENCE = 0.75

_EXCLUDE_RE = re.compile(
    r"(刚才|上一份|那份|这份|上面|那个产品|它的|再发|重发|帮我看看|总结|概括|比较|对比|区别|差异|"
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
    """Register the post_gateway_admission short-circuit hook."""
    ctx.register_hook("post_gateway_admission", _on_post_gateway_admission)
