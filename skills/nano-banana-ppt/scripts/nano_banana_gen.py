#!/usr/bin/env python3
"""Generate or style-matched-edit presentation images using Google Gemini Nano Banana 3."""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

VALID_ASPECTS = ("1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9")
VALID_SIZES = ("1K", "2K", "4K")
API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


def _load_gemini_api_key() -> str:
    env_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_key:
        return env_key

    candidates = []
    hermes_home = os.environ.get("HERMES_HOME", "").strip()
    if hermes_home:
        candidates.append(Path(hermes_home) / ".env")
    candidates.append(Path.home() / ".hermes" / ".env")

    for env_path in candidates:
        if not env_path.is_file():
            continue
        for raw_line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            if k.startswith("export "):
                k = k[7:].strip()
            if k != "GEMINI_API_KEY":
                continue
            val = v.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
                val = val[1:-1]
            if val:
                return val
    return ""


def _guess_mime(path: Path) -> str:
    mime, _ = mimetypes.guess_type(str(path))
    if mime and mime.startswith("image/"):
        return mime
    ext = path.suffix.lower()
    if ext in (".jpg", ".jpeg"):
        return "image/jpeg"
    if ext == ".webp":
        return "image/webp"
    return "image/png"


def _pick_image_part(payload: dict) -> tuple[bytes, str] | None:
    candidates = payload.get("candidates") or []
    parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
    fallback_item: tuple[bytes, str] | None = None

    for part in parts:
        if not isinstance(part, dict):
            continue
        inline = part.get("inlineData") or part.get("inline_data")
        if not isinstance(inline, dict) or not inline.get("data"):
            continue
        raw = base64.b64decode(inline["data"])
        mime = str(inline.get("mimeType") or inline.get("mime_type") or "image/png")
        fallback_item = (raw, mime)
        if not part.get("thought"):
            return raw, mime

    return fallback_item


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate slide artwork via Gemini Nano Banana 3 REST API.")
    parser.add_argument("--prompt", required=True, help="Image generation/editing prompt.")
    parser.add_argument("--out", required=True, help="Output image file path.")
    parser.add_argument("--aspect", default="16:9", choices=VALID_ASPECTS, help="Aspect ratio (default: 16:9).")
    parser.add_argument("--size", default="2K", choices=VALID_SIZES, help="Resolution tier (default: 2K).")
    parser.add_argument("--model", default="gemini-nano-banana-3", help="Model ID (default: gemini-nano-banana-3).")
    parser.add_argument("--ref", action="append", default=[], help="Optional reference image path (repeatable).")
    parser.add_argument("--timeout", type=float, default=180.0, help="HTTP timeout in seconds (default: 180).")
    args = parser.parse_args()

    api_key = _load_gemini_api_key()
    if not api_key:
        print(json.dumps({"ok": False, "error": "GEMINI_API_KEY not found in env or ~/.hermes/.env"}, ensure_ascii=False))
        return 1

    parts: list[dict] = []
    for ref_raw in args.ref:
        ref_path = Path(ref_raw)
        if not ref_path.is_file():
            print(json.dumps({"ok": False, "error": f"Reference image not found: {ref_raw}"}, ensure_ascii=False))
            return 1
        parts.append({
            "inlineData": {
                "mimeType": _guess_mime(ref_path),
                "data": base64.b64encode(ref_path.read_bytes()).decode("ascii"),
            }
        })
    parts.append({"text": args.prompt})

    body = json.dumps({
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "responseModalities": ["IMAGE"],
            "imageConfig": {
                "aspectRatio": args.aspect,
                "imageSize": args.size,
            },
        },
    }).encode("utf-8")

    url = f"{API_BASE}/{args.model}:generateContent"
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=args.timeout) as resp:
            resp_data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_detail = exc.read().decode("utf-8", errors="replace")[:500]
        print(json.dumps({"ok": False, "status": exc.code, "error": err_detail}, ensure_ascii=False))
        return 1
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 1

    picked = _pick_image_part(resp_data)
    if not picked:
        print(json.dumps({"ok": False, "error": "No image data returned in Gemini response"}, ensure_ascii=False))
        return 1

    img_bytes, mime_type = picked
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(out_path.parent), prefix=".nb3.", suffix=out_path.suffix or ".png")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(img_bytes)
        os.replace(tmp_name, out_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise

    print(json.dumps({
        "ok": True,
        "path": str(out_path),
        "model": args.model,
        "aspect": args.aspect,
        "size": args.size,
        "mime_type": mime_type,
        "bytes": len(img_bytes),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
