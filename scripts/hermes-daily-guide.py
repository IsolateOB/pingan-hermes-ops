#!/usr/bin/env python3
"""
Weekday (Mon-Fri) rotating Hermes (小凤) usage guide dispatcher for 凤鸣九霄部家族办公室 via wechat-bridge.
Runs at 13:00 Asia/Shanghai (cron 0 13 * * 1-5, zero-LLM via --no-agent), rotating Mon (0) .. Fri (4).
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Asia/Shanghai")
BRIDGE_URL = "http://127.0.0.1:18790"
DEFAULT_TARGET = "凤鸣九霄部家族办公室"
ASSETS_DIR = Path(__file__).resolve().parent / "daily-guide-assets"

WEEKDAY_CN = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

GUIDES: dict[int, dict] = {
    0: {
        "topic": "产品条款秒发 & 在售核验 & 知识库问答",
        "capabilities": (
            "一键调取平安产品条款与费率表原版 PDF，实时核验产品当前是否在售或已停售，"
            "并可随时检索 2027 版基本法、核保规则及各类业务知识库。"
        ),
        "triggers": [
            "@小凤 发一下御享禧越分红的条款和费率表",
            "@小凤 御享金越2026现在还能买吗",
            "@小凤 查一下2027版基本法里区经理的晋升条件",
        ],
        "tip": "纯索要条款/费率 PDF 走零推理秒发通道，官网未入库产品也会自动实时拉取原件。",
        "assets": [],
    },
    1: {
        "topic": "保单收益曲线图（增额寿 / 养老年金 & 重疾综合曲线）",
        "capabilities": (
            "根据计划书 PDF 一键绘制双品牌高清曲线图：既支持增额寿 / 养老年金的「所交保费 vs 含红利生存总利益」收益曲线，"
            "也支持倍佑福等带重疾责任产品的「所交保费 / 生存总利益 / 身故总利益 / 重疾保险金」四线综合曲线。"
        ),
        "triggers": [
            "增额寿 / 养老年金：先发计划书 PDF 给小凤，再发 @小凤 按3.2%收益率帮我画一张收益曲线图（可指定其他收益率）",
            "增额寿绑定重疾（如倍佑福）：发计划书 PDF 后，再发 @小凤 画一张重疾保险金与生存总利益曲线图",
        ],
        "tip": "自动在每超过所交保费 1 倍时高亮标注关键节点（超2倍、超3倍……）；演示含红利利益，红利分配是不确定的，请以保单利益演示为准。两类案例图如下👇",
        "assets": ["02_life_benefit_curve.png", "03_life_ci_benefit_curve.png"],
    },
    2: {
        "topic": "产品权益一页纸（逐年利益表 / 保障摘要 + 自选权益）",
        "capabilities": (
            "将厚重的计划书、报价或保障表浓缩成高颜值手机长图：既支持年金险 8 列、增额寿 4 列逐年利益表，"
            "也支持重疾 / 医疗等保障型产品责任摘要图，并可在方案表下方按需叠加自选客户权益，一站式生成「产品权益一页纸」。"
        ),
        "triggers": [
            "发计划书 PDF + @小凤 做一张年金险逐年利益明细表",
            "发计划书 PDF + @小凤 做一张增额寿4列逐年利益表",
            "发计划书 / 保障表 + @小凤 做一张产品权益一页纸，下方加上平安居家v1（或指定其他权益）",
        ],
        "tip": "年金 8 列表与增额寿 4 列表每次生存总利益超总保费 1 倍自动暖金标注；保障型自动提炼责任、保额/限额与给付条件，也可按需在顶部展示佣金。表格案例如下👇",
        "assets": ["04a_annuity_8col_table.png", "04b_wholelife_4col_table.png"],
    },
    3: {
        "topic": "纯客户权益一页纸（43 档预制菜秒出）",
        "capabilities": (
            "无需计划书，直接从平安居家、臻颐年康养、家办、VIP、臻享家医等 43 档预制权益模块中极速拼装"
            "高清纯客户权益一页纸长图，省去翻手册核对。"
        ),
        "triggers": [
            "@小凤 出一张康养v3+家办至尊的客户权益一页纸",
            "@小凤 生成一份平安居家v2优享权益图",
            "@小凤 客户新单总保费500万，帮我配一张康养权益图",
            "@小凤 客户单件新单总保费60万，帮我配一张臻享家医权益图",
        ],
        "tip": "支持指定任意档位自选拼装（每档均自带达标条件），也可按保费自动定级（如单件新单 30万/40万/60万 起配臻享家医 V1–V3，新单 500万 起配康养各档位），成图可直接发客户确认。案例图如下👇",
        "assets": ["05a_rights_kangyang_fo.png", "05b_rights_jujia_v2.png"],
    },
    4: {
        "topic": "微信群原生 #接龙 & 绑定个人专属小凤",
        "capabilities": (
            "支持在群内发起可点击「参与接龙」的原生微信接龙卡片、精准统计接龙人数，"
            "也可一键申请绑定你的个人专属小凤。"
        ),
        "triggers": [
            "@小凤 在群里发一个明天早会报名接龙",
            "引用群内接龙消息后回复：@小凤 统计一下这个接龙有多少人",
            "@小凤 给我发一个专属小凤绑定二维码",
        ],
        "tip": "支持立即或定时发起原生接龙；扫码绑定专属小凤前先报姓名即可实名建档，私聊直接发需求无需 @。",
        "assets": [],
    },
}


def build_message(weekday: int) -> str:
    guide = GUIDES[weekday]
    day_label = WEEKDAY_CN[weekday]
    triggers_text = "\n".join(f"• {item}" for item in guide["triggers"])
    return (
        f"【小凤 AI 助手每日指南｜{day_label} · {guide['topic']}】\n\n"
        f"📌 能做什么\n{guide['capabilities']}\n\n"
        f"🎯 怎么触发（直接复制可用）\n{triggers_text}\n\n"
        f"💡 小贴士\n{guide['tip']}\n\n"
        f"👉 私聊专属小凤直接发需求，群内请 @小凤；切换新话题发 /new"
    )


def resolve_assets(weekday: int) -> list[Path]:
    return [ASSETS_DIR / name for name in GUIDES[weekday]["assets"]]


def check_bridge() -> str:
    try:
        req = Request(f"{BRIDGE_URL}/status", headers={"Accept": "application/json"})
        with urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return "ready" if data.get("ok") is True and data.get("state") == "main" else "bridge_not_ready"
    except (OSError, ValueError, HTTPError, URLError):
        return "bridge_unreachable"


def audit_assets() -> tuple[list[dict], list[str]]:
    checked: list[dict] = []
    missing: list[str] = []
    seen: set[str] = set()
    for weekday in sorted(GUIDES):
        for name in GUIDES[weekday]["assets"]:
            if name in seen:
                continue
            seen.add(name)
            path = ASSETS_DIR / name
            if path.is_file() and path.stat().st_size > 0:
                checked.append({"name": name, "size": path.stat().st_size})
            else:
                missing.append(name)
    return checked, missing


def send_message(chat_name: str, text: str, files: list[Path]) -> tuple[bool, dict]:
    payload = json.dumps(
        {
            "chat": chat_name,
            "text": text,
            "files": [str(p) for p in files],
            "preserve_newlines": True,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    req = Request(
        f"{BRIDGE_URL}/send",
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        ok = data.get("ok") is True and data.get("queued") is True
        return ok, data
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return False, {"error": f"HTTP {exc.code}: {body}"}
    except (OSError, ValueError, URLError) as exc:
        return False, {"error": str(exc)}


def main() -> None:
    parser = argparse.ArgumentParser(description="Weekday rotating Hermes usage guide dispatcher")
    parser.add_argument("--mode", choices=("send", "audit", "preview"), default="send")
    parser.add_argument("--weekday", type=int, choices=range(7), default=None, help="0=Mon..6=Sun (default: Asia/Shanghai now)")
    parser.add_argument("--all", action="store_true", help="With --mode preview, print all Mon-Fri days")
    parser.add_argument("--chat", default=DEFAULT_TARGET, help="Target WeChat group/chat name")
    args = parser.parse_args()

    now = datetime.now(ZONE)
    weekday = args.weekday if args.weekday is not None else now.weekday()

    if args.mode == "audit":
        status = check_bridge()
        checked, missing = audit_assets()
        ok = status == "ready" and not missing
        out = {
            "mode": "audit",
            "target": args.chat,
            "bridge": status,
            "assets_dir": str(ASSETS_DIR),
            "assets_ok": len(checked),
            "assets": checked,
            "missing_assets": missing,
            "ok": ok,
        }
        print(json.dumps(out, ensure_ascii=False))
        if not ok:
            sys.exit(1)
        return

    if args.mode == "preview":
        if args.all:
            items = []
            for wd in sorted(GUIDES):
                files = resolve_assets(wd)
                items.append(
                    {
                        "weekday": wd,
                        "day": WEEKDAY_CN[wd],
                        "topic": GUIDES[wd]["topic"],
                        "assets": [str(p) for p in files],
                        "message": build_message(wd),
                    }
                )
            print(json.dumps({"mode": "preview", "target": args.chat, "days": items}, ensure_ascii=False, indent=2))
            return
        if weekday not in GUIDES:
            print(
                json.dumps(
                    {
                        "date": now.date().isoformat(),
                        "mode": args.mode,
                        "target": args.chat,
                        "weekday": weekday,
                        "day": WEEKDAY_CN[weekday],
                        "sent": 0,
                        "reason": "weekend_skipped",
                    },
                    ensure_ascii=False,
                )
            )
            return
        files = resolve_assets(weekday)
        print(
            json.dumps(
                {
                    "mode": "preview",
                    "target": args.chat,
                    "weekday": weekday,
                    "day": WEEKDAY_CN[weekday],
                    "topic": GUIDES[weekday]["topic"],
                    "assets": [str(p) for p in files],
                    "message": build_message(weekday),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return

    if weekday not in GUIDES:
        print(
            json.dumps(
                {
                    "date": now.date().isoformat(),
                    "mode": args.mode,
                    "target": args.chat,
                    "weekday": weekday,
                    "day": WEEKDAY_CN[weekday],
                    "sent": 0,
                    "reason": "weekend_skipped",
                },
                ensure_ascii=False,
            )
        )
        return

    files = resolve_assets(weekday)
    missing = [str(p) for p in files if not (p.is_file() and p.stat().st_size > 0)]
    if missing:
        print(
            json.dumps(
                {
                    "date": now.date().isoformat(),
                    "mode": "send",
                    "target": args.chat,
                    "weekday": weekday,
                    "ok": False,
                    "error": "missing_assets",
                    "missing_assets": missing,
                },
                ensure_ascii=False,
            )
        )
        sys.exit(1)

    message = build_message(weekday)
    ok, detail = send_message(args.chat, message, files)
    out = {
        "date": now.date().isoformat(),
        "mode": "send",
        "target": args.chat,
        "weekday": weekday,
        "day": WEEKDAY_CN[weekday],
        "topic": GUIDES[weekday]["topic"],
        "files": [p.name for p in files],
        "ok": ok,
        "detail": detail,
    }
    print(json.dumps(out, ensure_ascii=False))
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
