#!/usr/bin/env python3
"""Zero-dependency CLI & library for Ping An pre-cooked customer rights catalog."""

import argparse
import copy
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import sys

VALID_TRACKS = {"medical", "eldercare", "family_office", "comprehensive"}
VALID_MODES = ("compact", "full")
VALID_BASES = {
    "new_policy_total",
    "new_or_total",
    "annual_combo",
    "specific_medical_product",
    "vip_std_premium",
    "vip_lifetime_paid",
}
BANNED_CLIENT_PATTERNS = (
    "非保险",
    "免责",
    "为准",
    "不构成",
    "不代表",
    "未披露",
    "测算",
    "参考",
    "请勿",
    "无法保证",
    "不能保证",
    "服务说明：",
    "重要说明：",
    "需核实",
    "另付费",
    "动态调整",
    "动态披露",
)
DEFAULT_SERVER_CATALOG = Path("/home/ubuntu/knowledge/pingan/rights_catalog")


def _norm(text):
    value = text.strip().lower()
    value = (
        value.replace("（", "(")
        .replace("）", ")")
        .replace("＋", "+")
        .replace("／", "/")
        .replace("·", "")
        .replace("・", "")
        .replace("—", "")
        .replace("-", "")
        .replace("_", "")
        .replace(" ", "")
        .replace("\t", "")
    )
    return value


# Explicit tier aliases (unconditionally resolve to the exact tier id, never overridden by premium).
_RAW_EXPLICIT_ALIASES = {
    # family_office
    "family_office.zhun": ["家办准会员", "家办准", "家族办公室准会员", "准会员"],
    "family_office.formal": ["家办正式会员", "家办正式", "家族办公室正式会员", "正式会员"],
    "family_office.zungui": ["家办尊贵会员", "家办尊贵", "家族办公室尊贵会员", "尊贵会员"],
    "family_office.zhizun": ["家办至尊会员", "家办至尊", "家族办公室至尊会员", "至尊会员"],
    # kangyang
    "kangyang.yixiang": ["康养逸享", "康养逸享会员", "逸享会员", "逸享"],
    "kangyang.yixiang_plus": ["康养逸享plus", "康养逸享+", "逸享plus", "逸享+", "逸享加"],
    "kangyang.yixiangjia": ["康养颐享家", "康养颐享家会员", "颐享家会员", "颐享家"],
    "kangyang.zhenxiang_v1": ["康养v1", "康养臻享v1", "臻享v1", "康养臻享1"],
    "kangyang.zhenxiang_v2": ["康养v2", "康养臻享v2", "臻享v2", "康养臻享2"],
    "kangyang.zhenxiang_v3": ["康养v3", "康养臻享v3", "臻享v3", "康养臻享3"],
    # jujia
    "jujia.v0": ["居家v0", "居家会员v0", "居家养老v0", "居家0"],
    "jujia.v1": ["居家v1", "居家会员v1", "居家养老v1", "居家1"],
    "jujia.v1_youxiang": ["居家v1优享", "居家会员v1优享", "居家养老v1优享", "居家v1+"],
    "jujia.v2": ["居家v2", "居家会员v2", "居家养老v2", "居家2"],
    "jujia.v2_youxiang": ["居家v2优享", "居家会员v2优享", "居家养老v2优享", "居家v2+"],
    # sidong_baojianyi
    "sidong_baojianyi.jinghua": ["私董京华", "私董京华版", "私董保健医京华", "私董保健医京华版", "京华版"],
    "sidong_baojianyi.fanhua": ["私董繁花", "私董繁花版", "私董保健医繁花", "私董保健医繁花版", "繁花版"],
    # yuxiang_guoyi
    "yuxiang_guoyi.standard": ["御享国医", "平安御享国医", "国医"],
    # zhenxiang_jiayi
    "zhenxiang_jiayi.v1": ["家医v1", "臻享家医v1", "家庭医生v1"],
    "zhenxiang_jiayi.v2": ["家医v2", "臻享家医v2", "家庭医生v2"],
    "zhenxiang_jiayi.v3": ["家医v3", "臻享家医v3", "家庭医生v3"],
    # jiuyitong
    "jiuyitong.standard": ["就医通", "平安就医通"],
    # anyouhu
    "anyouhu.domestic": ["安有护国内", "安有护国内版"],
    "anyouhu.international": ["安有护国际", "安有护国际版"],
    # anyouyi
    "anyouyi.huixiang": ["安有医惠享", "安有医惠享版", "e生保惠享", "e生保惠享版"],
    "anyouyi.yuexiang": ["安有医悦享", "安有医悦享版", "安医保悦享", "安医保悦享版", "e生保悦享", "e生保悦享版"],
    "anyouyi.zunxiang": ["安有医尊享", "安有医尊享版", "安医保尊享", "安医保尊享版"],
    "anyouyi.zunxiang_yihe": ["安有医尊享易核", "安有医尊享易核版", "安医保尊享易核", "安医保尊享易核版"],
    "anyouyi.yixiang": ["安有医颐享", "安有医颐享版", "安医保颐享", "安医保颐享版", "e生保颐享", "e生保颐享版"],
    "anyouyi.jiaxiang_plan1": ["安有医加享计划1", "加享版计划1", "加享计划1", "e生保加享计划1"],
    "anyouyi.jiaxiang_plan2": ["安有医加享计划2", "加享版计划2", "加享计划2", "e生保加享计划2"],
    "anyouyi.jiaxiang_plan345": [
        "安有医加享计划3",
        "安有医加享计划4",
        "安有医加享计划5",
        "安有医加享计划3/4/5",
        "加享版计划3/4/5",
        "加享计划3/4/5",
        "e生保加享计划3/4/5",
    ],
    # life_dignity
    "life_dignity.standard": ["生命尊严", "生尊", "平安生命尊严", "平安生命尊严保障服务"],
    # vip_shanghai
    "vip_shanghai.baiyin": ["白银", "白银会员", "vip白银", "白银1", "白银2", "白银3"],
    "vip_shanghai.gold_v1": ["黄金v1", "黄金v1会员", "黄金会员v1", "vip黄金v1", "黄金1"],
    "vip_shanghai.gold_v2": ["黄金v2", "黄金v2会员", "黄金会员v2", "vip黄金v2", "黄金2"],
    "vip_shanghai.gold_v3": ["黄金v3", "黄金v3会员", "黄金会员v3", "vip黄金v3", "黄金3"],
    "vip_shanghai.platinum_v1": ["铂金v1", "铂金v1会员", "铂金会员v1", "vip铂金v1", "铂金1"],
    "vip_shanghai.platinum_v2": ["铂金v2", "铂金v2会员", "铂金会员v2", "vip铂金v2", "铂金2"],
    "vip_shanghai.diamond": ["钻石", "钻石会员", "vip钻石", "vip钻石会员"],
    "vip_shanghai.gold_diamond": ["金钻", "金钻会员", "vip金钻", "vip金钻会员"],
    "vip_shanghai.black_diamond": ["黑钻", "黑钻会员", "vip黑钻", "vip黑钻会员"],
    "vip_shanghai.lifetime_vip": ["终身vip", "终身vip会员", "终身会员", "vip终身"],
}
EXPLICIT_TIER_ALIASES = {}
for _tid, _aliases in _RAW_EXPLICIT_ALIASES.items():
    for _alias in _aliases:
        _k = _norm(_alias)
        if _k in EXPLICIT_TIER_ALIASES and EXPLICIT_TIER_ALIASES[_k] != _tid:
            raise AssertionError(f"Conflicting explicit alias {_alias!r}: {EXPLICIT_TIER_ALIASES[_k]} vs {_tid}")
        EXPLICIT_TIER_ALIASES[_k] = _tid
        if not _k.startswith("平安"):
            _pk = _norm("平安" + _alias)
            if _pk in EXPLICIT_TIER_ALIASES and EXPLICIT_TIER_ALIASES[_pk] != _tid:
                raise AssertionError(f"Conflicting prefixed explicit alias {'平安' + _alias!r}: {EXPLICIT_TIER_ALIASES[_pk]} vs {_tid}")
            EXPLICIT_TIER_ALIASES[_pk] = _tid

# Program-only (vague) aliases -> resolve exact tier from policy context for THAT program only.
_RAW_PROGRAM_ALIASES = {
    "kangyang": ["康养", "臻颐年", "平安康养", "康养会员", "康养权益"],
    "family_office": ["家办", "家族办公室", "平安家办", "家办会员", "家办权益"],
    "jujia": ["居家", "居家养老", "平安居家", "居家会员", "居家权益"],
    "sidong_baojianyi": ["私董", "私董保健医", "保健医"],
    "zhenxiang_jiayi": ["家医", "臻享家医", "家庭医生"],
    "anyouhu": ["安有护"],
    "anyouyi": ["安有医", "安医保"],
    "vip_shanghai": ["vip", "vip会员", "平安vip"],
}
PROGRAM_ALIASES = {}
for _pid, _aliases in _RAW_PROGRAM_ALIASES.items():
    for _alias in _aliases:
        _k = _norm(_alias)
        if _k in PROGRAM_ALIASES and PROGRAM_ALIASES[_k] != _pid:
            raise AssertionError(f"Conflicting program alias {_alias!r}: {PROGRAM_ALIASES[_k]} vs {_pid}")
        PROGRAM_ALIASES[_k] = _pid
        if not _k.startswith("平安"):
            _pk = _norm("平安" + _alias)
            if _pk in PROGRAM_ALIASES and PROGRAM_ALIASES[_pk] != _pid:
                raise AssertionError(f"Conflicting prefixed program alias {'平安' + _alias!r}: {PROGRAM_ALIASES[_pk]} vs {_pid}")
            PROGRAM_ALIASES[_pk] = _pid

_PROTECTED_PLUS_RE = re.compile(r"(逸享|v1|v2)([+＋])(?=$|[\s,，、+＋])", re.IGNORECASE)
_PROTECT_PLACEHOLDER = "\x00PLUS\x00"


def split_selections(selections, known_normed=None):
    tokens = []
    for raw in selections:
        if not isinstance(raw, str):
            raise ValueError(f"Selection must be a string: {raw!r}")
        # Protect trailing '+' that belongs to tier names (e.g., 康养逸享+ / 居家V1+ / 居家V2+)
        # when followed by a delimiter or end-of-string.
        protected = _PROTECTED_PLUS_RE.sub(lambda m: m.group(1) + _PROTECT_PLACEHOLDER, raw)
        for part in re.split(r"[,，、;；+＋]+", protected):
            cleaned = part.replace(_PROTECT_PLACEHOLDER, "+").strip()
            if not cleaned:
                continue
            if known_normed and _norm(cleaned) in known_normed:
                tokens.append(cleaned)
            else:
                for sub in cleaned.split():
                    if sub:
                        tokens.append(sub)
    return tokens


def default_catalog_dir():
    env = os.environ.get("PINGAN_RIGHTS_CATALOG")
    if env:
        return Path(env)
    here = Path(__file__).resolve().parent
    if (here / "programs").is_dir():
        return here
    if DEFAULT_SERVER_CATALOG.is_dir():
        return DEFAULT_SERVER_CATALOG
    return here


def default_kb_root(catalog_dir=None):
    base = Path(catalog_dir) if catalog_dir else default_catalog_dir()
    return base.parent


def _sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_catalog(catalog_dir=None):
    base = Path(catalog_dir) if catalog_dir else default_catalog_dir()
    programs_dir = base / "programs"
    if not programs_dir.is_dir():
        raise ValueError(f"Rights catalog programs directory not found: {programs_dir}")
    programs = []
    tiers_by_id = {}
    for path in sorted(programs_dir.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        programs.append((path, data))
        for tier in data.get("tiers", []):
            tid = tier["id"]
            if tid in tiers_by_id:
                raise ValueError(f"Duplicate tier id {tid!r} in {path}")
            tiers_by_id[tid] = (data, tier)
    return {
        "catalog_dir": base,
        "programs": [item[1] for item in programs],
        "program_files": programs,
        "tiers_by_id": tiers_by_id,
    }


def _build_index_data(catalog):
    tracks = {}
    sources = {}
    programs_summary = []
    tiers_summary = []
    for prog in catalog["programs"]:
        tracks[prog["track"]] = prog["track_label"]
        for src in prog.get("sources", []):
            sources[src["path"]] = {
                "sha256": src["sha256"],
                "version": src["version"],
                "kind": src["kind"],
            }
        programs_summary.append({
            "program_id": prog["program_id"],
            "program_name": prog["program_name"],
            "track": prog["track"],
            "track_label": prog["track_label"],
            "file": f"programs/{prog['program_id']}.json",
            "tier_count": len(prog.get("tiers", [])),
            "tier_ids": [t["id"] for t in prog.get("tiers", [])],
        })
        for tier in prog.get("tiers", []):
            tiers_summary.append({
                "id": tier["id"],
                "program_id": prog["program_id"],
                "tier_code": tier["tier_code"],
                "track": prog["track"],
                "track_label": prog["track_label"],
                "name": tier["name"],
                "rank": tier["rank"],
                "badge": tier["badge"],
                "threshold_summary": tier["threshold"]["summary"],
            })
    return {
        "schema_version": 1,
        "tracks": dict(sorted(tracks.items())),
        "source_count": len(sources),
        "program_count": len(programs_summary),
        "tier_count": len(tiers_summary),
        "sources": dict(sorted(sources.items())),
        "programs": programs_summary,
        "tiers": tiers_summary,
    }


def build_index(catalog_dir=None):
    catalog = load_catalog(catalog_dir)
    index_data = _build_index_data(catalog)
    index_path = catalog["catalog_dir"] / "index.json"
    index_path.write_text(
        json.dumps(index_data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return index_path, index_data


def _check_banned_client_text(text, ctx):
    hits = []
    if not isinstance(text, str):
        return hits
    for pattern in BANNED_CLIENT_PATTERNS:
        if pattern in text:
            hits.append(f"{ctx}: banned client-facing phrase {pattern!r} in {text!r}")
    return hits


def _validate_section_obj(section, ctx):
    errors = []
    if not isinstance(section, dict):
        return [f"{ctx}: must be an object"]
    if "title" not in section:
        errors.append(f"{ctx}: missing required key 'title'")
    if not isinstance(section.get("title"), str) or not section["title"].strip():
        errors.append(f"{ctx}: title must be non-empty string")
    else:
        errors.extend(_check_banned_client_text(section["title"], f"{ctx}.title"))
    badge = section.get("badge")
    if badge is not None:
        if not isinstance(badge, str) or len(badge) > 28:
            errors.append(f"{ctx}: badge must be string <= 28 chars (got {badge!r})")
        else:
            errors.extend(_check_banned_client_text(badge, f"{ctx}.badge"))
    for pi, para in enumerate(section.get("paragraphs", [])):
        errors.extend(_check_banned_client_text(para, f"{ctx}.paragraphs[{pi}]"))
    cpr = section.get("cards_per_row", 2)
    if type(cpr) is not int or not 1 <= cpr <= 3:
        errors.append(f"{ctx}: cards_per_row must be 1, 2, or 3")
    cards = section.get("cards")
    matrix = section.get("matrix")
    if not cards and not matrix:
        errors.append(f"{ctx}: must provide non-empty 'cards' or 'matrix'")
    if cards is not None:
        if not isinstance(cards, list):
            errors.append(f"{ctx}: cards must be a list")
        else:
            for ci, card in enumerate(cards):
                if not isinstance(card, dict):
                    errors.append(f"{ctx}.cards[{ci}]: must be object")
                    continue
                if not isinstance(card.get("title"), str) or not card["title"].strip():
                    errors.append(f"{ctx}.cards[{ci}]: title must be non-empty string")
                else:
                    errors.extend(_check_banned_client_text(card["title"], f"{ctx}.cards[{ci}].title"))
                lines = card.get("lines")
                if not isinstance(lines, list) or not lines or not all(isinstance(x, str) and x.strip() for x in lines):
                    errors.append(f"{ctx}.cards[{ci}]: lines must be non-empty list of strings")
                else:
                    for li, line in enumerate(lines):
                        errors.extend(_check_banned_client_text(line, f"{ctx}.cards[{ci}].lines[{li}]"))
    if matrix is not None:
        if not isinstance(matrix, dict):
            errors.append(f"{ctx}.matrix: must be object")
        else:
            cols = matrix.get("columns")
            rows = matrix.get("rows")
            if not isinstance(cols, list) or not cols:
                errors.append(f"{ctx}.matrix: columns must be non-empty list")
            else:
                col_keys = []
                for ci, col in enumerate(cols):
                    if not isinstance(col, dict) or not col.get("key") or not col.get("label"):
                        errors.append(f"{ctx}.matrix.columns[{ci}]: requires key and label")
                        continue
                    col_keys.append(col["key"])
                    errors.extend(_check_banned_client_text(col["label"], f"{ctx}.matrix.columns[{ci}].label"))
                if not isinstance(rows, list) or not rows:
                    errors.append(f"{ctx}.matrix: rows must be non-empty list")
                else:
                    for ri, row in enumerate(rows):
                        if not isinstance(row, dict):
                            errors.append(f"{ctx}.matrix.rows[{ri}]: must be object")
                            continue
                        for key in col_keys:
                            if key not in row:
                                errors.append(f"{ctx}.matrix.rows[{ri}]: missing key {key!r}")
                            elif isinstance(row[key], str):
                                errors.extend(_check_banned_client_text(row[key], f"{ctx}.matrix.rows[{ri}].{key}"))
    return errors



_HEADER_TOKEN_RE = re.compile(
    r"[（《「【“]?[A-Za-z0-9][A-Za-z0-9.,%/+–-]*(?:[ \t]?(?:万元|元|积分|个月|岁|天|周|次|年))?[）》」】”。、，；：？！]*"
    r"|[（《「【“]+[^\s][）》」】”。、，；：？！]*"
    r"|[^\s][）》」】”。、，；：？！]*"
    r"|[ \t]+"
)


def _resolve_ttc_index(path, ImageFont):
    if path.suffix.lower() not in {".ttc", ".otc"}:
        return 0
    fallback_sc = None
    for index in range(16):
        try:
            family = ImageFont.truetype(str(path), 16, index=index).getname()[0]
        except OSError:
            break
        upper = family.upper()
        if "SC" in upper.split() or "HANS" in upper or "SIMPLIFIED" in upper:
            if "MONO" not in upper:
                return index
            if fallback_sc is None:
                fallback_sc = index
    return fallback_sc if fallback_sc is not None else 0


def _validate_standalone_header(header, ctx):
    errors = []
    if not isinstance(header, dict):
        return [f"{ctx}: standalone_header must be an object"]
    for key in ("eyebrow", "title", "subtitle"):
        val = header.get(key)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"{ctx}.{key}: must be a non-empty string")
        else:
            errors.extend(_check_banned_client_text(val, f"{ctx}.{key}"))
    highlights = header.get("highlights")
    if not isinstance(highlights, list) or not (1 <= len(highlights) <= 3):
        errors.append(f"{ctx}.highlights: must be a list of 1 to 3 items")
    else:
        for hi, item in enumerate(highlights):
            hctx = f"{ctx}.highlights[{hi}]"
            if not isinstance(item, dict):
                errors.append(f"{hctx}: must be an object")
                continue
            for key in ("label", "value"):
                val = item.get(key)
                if not isinstance(val, str) or not val.strip():
                    errors.append(f"{hctx}.{key}: must be a non-empty string")
                else:
                    errors.extend(_check_banned_client_text(val, f"{hctx}.{key}"))
            for opt in ("unit", "detail"):
                val = item.get(opt)
                if val is not None:
                    if not isinstance(val, str):
                        errors.append(f"{hctx}.{opt}: must be a string")
                    else:
                        errors.extend(_check_banned_client_text(val, f"{hctx}.{opt}"))
    return errors


def _validate_header_layout(catalog, width=1120):
    try:
        from PIL import Image, ImageFont
    except ImportError:
        return {
            "checked": False,
            "tiers_verified": 0,
            "errors": [],
            "warnings": ["Pillow not installed; skipped header layout width check"],
        }

    windows = Path("C:/Windows/Fonts")
    cloud_fonts = Path("/home/ubuntu/.hermes/share/fonts/insurance-plan-infographic")
    def find_font(candidates):
        for cand in candidates:
            p = Path(cand)
            if p.is_file():
                return p
        return None

    regular = find_font([cloud_fonts / "NotoSansSC-VF.ttf", windows / "NotoSansSC-VF.ttf", windows / "msyh.ttc",
                         "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"])
    if not regular:
        return {
            "checked": False,
            "tiers_verified": 0,
            "errors": [],
            "warnings": ["CJK font not found; skipped header layout width check"],
        }
    bold = find_font([cloud_fonts / "NotoSansSC-VF.ttf", windows / "NotoSansSC-VF.ttf", windows / "msyhbd.ttc",
                      "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"]) or regular
    title_f = find_font([cloud_fonts / "NotoSerifSC-VF.ttf", windows / "NotoSerifSC-VF.ttf",
                         "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc"]) or bold

    faces = {"regular": regular, "bold": bold, "title": title_f}
    indices = {role: _resolve_ttc_index(face, ImageFont) for role, face in faces.items()}
    font_cache = {}

    def get_font(size, role):
        key = (size, role)
        if key not in font_cache:
            face = ImageFont.truetype(str(faces[role]), size, index=indices[role])
            if "Noto" in faces[role].name:
                try:
                    face.set_variation_by_axes([430 if role == "regular" else 660])
                except OSError:
                    pass
            font_cache[key] = face
        return font_cache[key]

    def width_of(text, size, role="regular"):
        return get_font(size, role).getlength(text)

    def wrap(text, max_w, size, role="regular"):
        result = []
        for part in text.splitlines() or [""]:
            line = ""
            for token in _HEADER_TOKEN_RE.findall(part):
                if width_of(token, size, role) > max_w:
                    return [part, "<OVERFLOW>"]
                if line and width_of(line + token, size, role) > max_w:
                    result.append(line.rstrip())
                    line = token.lstrip()
                else:
                    line += token if line else token.lstrip()
            result.append(line.rstrip())
        return result

    margin = 56
    right = width - margin
    logo_reserve = 380
    base = catalog["catalog_dir"]
    asset_candidates = [
        base.parents[2] / "skills/insurance-plan-infographic/assets" if len(base.parents) > 2 else None,
        Path("/home/ubuntu/.hermes/skills/insurance-plan-infographic/assets"),
    ]
    for adir in asset_candidates:
        if adir and (adir / "logo-pingan.png").is_file() and (adir / "logo-fengming.png").is_file():
            scale_factor = min(1.0, max(0.74, (width - 200) / 1200))
            h = round(72 * scale_factor)
            widths = []
            for fname in ("logo-pingan.png", "logo-fengming.png"):
                with Image.open(adir / fname) as img:
                    widths.append(round(h * img.width / img.height))
            logo_gap = 24 if width >= 1400 else 18
            logo_block_w = sum(widths) + (len(widths) - 1) * (logo_gap * 2 + 2)
            logo_reserve = logo_block_w + 48
            break

    layout_errors = []
    verified = 0
    for path, prog in catalog["program_files"]:
        for tier in prog.get("tiers", []):
            hdr = tier.get("standalone_header")
            if not isinstance(hdr, dict):
                continue
            tctx = f"{path.name}:{tier.get('id', '<unknown>')}.standalone_header"
            tier_ok = True
            for field, max_w, fsize, frole in (
                ("eyebrow", right - margin - logo_reserve, 23, "bold"),
                ("title", right - margin - logo_reserve, 58, "title"),
                ("subtitle", right - margin, 23, "regular"),
            ):
                val = hdr.get(field)
                if isinstance(val, str) and val.strip():
                    lines = wrap(val, max_w, fsize, frole)
                    if len(lines) != 1:
                        layout_errors.append(f"{tctx}.{field}: wraps to {len(lines)} lines at width {width}: {val!r} -> {lines}")
                        tier_ok = False
            highlights = hdr.get("highlights")
            if isinstance(highlights, list) and 1 <= len(highlights) <= 3:
                card_w = (right - margin) / len(highlights)
                for hi, item in enumerate(highlights):
                    if not isinstance(item, dict):
                        continue
                    hctx = f"{tctx}.highlights[{hi}]"
                    lbl = item.get("label", "")
                    if isinstance(lbl, str) and lbl.strip():
                        lines = wrap(lbl, card_w - 52, 19, "bold")
                        if len(lines) != 1:
                            layout_errors.append(f"{hctx}.label: wraps to {len(lines)} lines: {lbl!r}")
                            tier_ok = False
                    val = item.get("value", "")
                    unit = item.get("unit", "") or ""
                    if isinstance(val, str) and val.strip():
                        uw = width_of(unit, 19, "regular") + 10 if unit else 0
                        vsize = 43 if width_of(val, 43, "bold") + uw <= card_w - 52 else 35
                        if width_of(val, vsize, "bold") + uw > card_w - 52:
                            layout_errors.append(f"{hctx}.value: overflows card width ({val!r} {unit})")
                            tier_ok = False
                    det = item.get("detail", "")
                    if isinstance(det, str) and det.strip():
                        lines = wrap(det, card_w - 52, 17, "regular")
                        if len(lines) > 1:
                            layout_errors.append(f"{hctx}.detail: wraps to {len(lines)} lines: {det!r} -> {lines}")
                            tier_ok = False
            if tier_ok:
                verified += 1
    return {
        "checked": True,
        "tiers_verified": verified,
        "errors": layout_errors,
        "warnings": [],
    }


def validate_catalog(catalog_dir=None, kb_root=None):
    base = Path(catalog_dir) if catalog_dir else default_catalog_dir()
    kb = Path(kb_root) if kb_root else default_kb_root(base)
    errors = []
    warnings = []
    catalog = load_catalog(base)
    md_cache = {}
    sha_cache = {}
    seen_sources = set()
    quote_count = 0

    for path, prog in catalog["program_files"]:
        prefix = path.name
        for req in ("schema_version", "program_id", "program_name", "track", "track_label", "sources", "entry_points", "disclaimer", "tiers"):
            if req not in prog:
                errors.append(f"{prefix}: missing required field {req!r}")
        if prog.get("track") not in VALID_TRACKS:
            errors.append(f"{prefix}: invalid track {prog.get('track')!r}")
        if path.stem != prog.get("program_id"):
            errors.append(f"{prefix}: filename stem does not match program_id {prog.get('program_id')!r}")
        if not prog.get("sources"):
            errors.append(f"{prefix}: sources must be non-empty")
        for src in prog.get("sources", []):
            rel = src.get("path", "")
            seen_sources.add(rel)
            src_path = kb / rel
            if not src_path.is_file():
                errors.append(f"{prefix}: source file missing: {src_path}")
                continue
            if src_path not in sha_cache:
                sha_cache[src_path] = _sha256_file(src_path)
            if sha_cache[src_path] != src.get("sha256"):
                errors.append(
                    f"{prefix}: SHA-256 drift for {rel}: expected {src.get('sha256')}, got {sha_cache[src_path]}"
                )
        tiers = prog.get("tiers", [])
        if not tiers:
            errors.append(f"{prefix}: tiers must be non-empty")
        for tier in tiers:
            tctx = f"{prefix}:{tier.get('id', '<unknown>')}"
            for req in ("id", "tier_code", "name", "rank", "badge", "threshold", "entitlement", "render_modes", "evidence_quotes"):
                if req not in tier:
                    errors.append(f"{tctx}: missing required field {req!r}")
            expected_id = f"{prog.get('program_id')}.{tier.get('tier_code')}"
            if tier.get("id") != expected_id:
                errors.append(f"{tctx}: id should equal {expected_id!r}")
            errors.extend(_check_banned_client_text(tier.get("badge", ""), f"{tctx}.badge"))
            th = tier.get("threshold", {})
            if th.get("basis") not in VALID_BASES:
                errors.append(f"{tctx}: invalid threshold.basis {th.get('basis')!r}")
            modes = tier.get("render_modes", {})
            for mode in VALID_MODES:
                if mode not in modes:
                    errors.append(f"{tctx}: missing render_modes.{mode}")
                else:
                    errors.extend(_validate_section_obj(modes[mode], f"{tctx}.render_modes.{mode}"))
            if "standalone_header" not in tier:
                errors.append(f"{tctx}: missing required field 'standalone_header'")
            else:
                errors.extend(_validate_standalone_header(tier["standalone_header"], f"{tctx}.standalone_header"))
                hl = tier["standalone_header"].get("highlights", [])
                if not any(isinstance(x, dict) and x.get("label") == "达标条件" for x in hl):
                    errors.append(f"{tctx}.standalone_header: missing '达标条件' highlight card")
            for mname in VALID_MODES:
                msec = modes.get(mname, {})
                paras = msec.get("paragraphs", []) if isinstance(msec, dict) else []
                if not any(isinstance(p, str) and "达标条件：" in p for p in paras):
                    errors.append(f"{tctx}.render_modes.{mname}.paragraphs: missing '达标条件：' line")
            quotes = tier.get("evidence_quotes", [])
            if not isinstance(quotes, list) or not quotes:
                errors.append(f"{tctx}: evidence_quotes must be non-empty")
            else:
                for qi, item in enumerate(quotes):
                    quote_count += 1
                    qsrc = item.get("source", "")
                    qtxt = item.get("quote", "")
                    qpath = kb / qsrc
                    if not qpath.is_file():
                        errors.append(f"{tctx}.evidence_quotes[{qi}]: source missing: {qpath}")
                        continue
                    if qpath not in md_cache:
                        md_cache[qpath] = qpath.read_text(encoding="utf-8-sig")
                    if not qtxt or qtxt not in md_cache[qpath]:
                        errors.append(
                            f"{tctx}.evidence_quotes[{qi}]: verbatim quote not found in {qsrc}: {qtxt!r}"
                        )

    index_path = base / "index.json"
    expected_index = _build_index_data(catalog)
    if not index_path.is_file():
        errors.append(f"index.json missing at {index_path}; run build-index")
    else:
        actual_index = json.loads(index_path.read_text(encoding="utf-8-sig"))
        if actual_index != expected_index:
            errors.append("index.json is out of sync with programs/*.json; run build-index")

    layout = _validate_header_layout(catalog, width=1120)
    errors.extend(layout["errors"])
    warnings.extend(layout["warnings"])

    return {
        "ok": not errors,
        "catalog_dir": str(base),
        "kb_root": str(kb),
        "program_count": len(catalog["programs"]),
        "tier_count": len(catalog["tiers_by_id"]),
        "source_count": len(seen_sources),
        "quote_count": quote_count,
        "layout_checked": layout["checked"],
        "layout_tiers_verified": layout["tiers_verified"],
        "errors": errors,
        "warnings": warnings,
    }


def _meets(actual, minimum):
    return actual is not None and minimum is not None and actual >= minimum


def _product_matches_anyouyi(product_text):
    if not product_text:
        return None
    text = product_text.strip()
    if "加享" in text:
        if "计划1" in text or "计划一" in text:
            return "anyouyi.jiaxiang_plan1"
        if "计划2" in text or "计划二" in text:
            return "anyouyi.jiaxiang_plan2"
        if any(k in text for k in ("计划3", "计划4", "计划5", "3/4/5")):
            return "anyouyi.jiaxiang_plan345"
        return "anyouyi.jiaxiang_plan1"
    if "尊享易核" in text:
        return "anyouyi.zunxiang_yihe"
    if "尊享" in text:
        return "anyouyi.zunxiang"
    if "颐享" in text:
        return "anyouyi.yixiang"
    if "悦享" in text:
        return "anyouyi.yuexiang"
    if "惠享" in text:
        return "anyouyi.huixiang"
    return None


def _resolve_program_from_context(program_id, context):
    ctx = context or {}
    new_p = ctx.get("new_premium_wan")
    total_p = ctx.get("total_premium_wan")
    desig_jj = ctx.get("designated_jujia_wan")
    ci_ann = ctx.get("critical_illness_annual_wan", ctx.get("ci_annual_wan"))
    med_prod = ctx.get("medical_product")
    vip_std = ctx.get("vip_std_wan")
    lifetime_p = ctx.get("lifetime_paid_wan")
    region = (ctx.get("region") or "").strip().lower()
    non_single_pay = ctx.get("non_single_pay", True)

    if program_id == "family_office":
        if new_p is None and total_p is None:
            raise ValueError("家办未指定等级时，需提供 new_premium_wan 或 total_premium_wan")
        for tid, nmin, tmin in (
            ("family_office.zhizun", None, 10000),
            ("family_office.zungui", 3000, 4388),
            ("family_office.formal", 1000, 1888),
            ("family_office.zhun", 600, 688),
        ):
            if _meets(new_p, nmin) or _meets(total_p, tmin):
                return tid
        raise ValueError("保费未达家办准会员标准（需新单≥600万 或 新老单≥688万）")

    if program_id == "kangyang":
        if new_p is None and total_p is None:
            raise ValueError("康养未指定等级时，需提供 new_premium_wan 或 total_premium_wan")
        for tid, nmin, tmin in (
            ("kangyang.zhenxiang_v3", None, 4388),
            ("kangyang.zhenxiang_v2", None, 3288),
            ("kangyang.zhenxiang_v1", 1000, 1888),
            ("kangyang.yixiangjia", 800, 1000),
            ("kangyang.yixiang_plus", 600, 688),
            ("kangyang.yixiang", 500, 588),
        ):
            if _meets(new_p, nmin) or _meets(total_p, tmin):
                return tid
        raise ValueError("保费未达康养逸享标准（需新单≥500万 或 新老单≥588万）")

    if program_id == "jujia":
        if new_p is None:
            raise ValueError("居家未指定等级时，需提供 new_premium_wan")
        for tid, nmin, dmin in (
            ("jujia.v2_youxiang", 408, 160),
            ("jujia.v2", 358, 140),
            ("jujia.v1_youxiang", 208, 80),
            ("jujia.v1", 158, 60),
            ("jujia.v0", 108, 40),
        ):
            if new_p >= nmin and (desig_jj is None or desig_jj >= dmin):
                return tid
        raise ValueError("保费未达居家V0标准（需特定新单≥108万且指定产品≥40万）")

    if program_id == "sidong_baojianyi":
        if new_p is not None and new_p < 1000:
            raise ValueError("保费未达私董保健医标准（需当年指定新单≥1000万）")
        if region in ("beijing", "bj", "北京"):
            return "sidong_baojianyi.jinghua"
        return "sidong_baojianyi.fanhua"

    if program_id == "zhenxiang_jiayi":
        if not non_single_pay:
            raise ValueError("臻享家医要求非趸交保单")
        if new_p is None:
            raise ValueError("臻享家医未指定等级时，需提供 new_premium_wan")
        if new_p >= 60:
            return "zhenxiang_jiayi.v3"
        if new_p >= 40:
            return "zhenxiang_jiayi.v2"
        if new_p >= 30:
            return "zhenxiang_jiayi.v1"
        raise ValueError("保费未达臻享家医V1标准（需单件指定新单≥30万且非趸交）")

    if program_id == "anyouhu":
        if ci_ann is None:
            raise ValueError("安有护未指定版本时，需提供 critical_illness_annual_wan")
        if ci_ann >= 1:
            return "anyouhu.international"
        if ci_ann >= 0.3:
            return "anyouhu.domestic"
        raise ValueError("年交保费未达安有护国内版标准（需组合年交≥0.3万）")

    if program_id == "anyouyi":
        hit = _product_matches_anyouyi(med_prod)
        if not hit:
            raise ValueError("安有医未指定版本时，需提供 medical_product（如惠享/悦享/尊享/尊享易核/颐享/加享）")
        return hit

    if program_id == "vip_shanghai":
        if _meets(lifetime_p, 600):
            return "vip_shanghai.lifetime_vip"
        if vip_std is None:
            raise ValueError("VIP未指定等级时，需提供 vip_std_wan 或 lifetime_paid_wan")
        for tid, smin in (
            ("vip_shanghai.black_diamond", 100),
            ("vip_shanghai.gold_diamond", 60),
            ("vip_shanghai.diamond", 30),
            ("vip_shanghai.platinum_v2", 20),
            ("vip_shanghai.platinum_v1", 10),
            ("vip_shanghai.gold_v3", 7),
            ("vip_shanghai.gold_v2", 5),
            ("vip_shanghai.gold_v1", 3),
            ("vip_shanghai.baiyin", 0),
        ):
            if vip_std >= smin:
                return tid
        raise ValueError("折标保费未达 VIP 会员标准")

    raise ValueError(f"Unsupported vague program id: {program_id!r}")


def _resolve_single_ref(raw_ref, tiers_by_id, context=None):
    # Priority 1: Direct canonical tier id
    if raw_ref in tiers_by_id:
        return raw_ref, "explicit_id"
    normed = _norm(raw_ref)
    # Priority 2: Explicit tier alias (never overridden by premium)
    if normed in EXPLICIT_TIER_ALIASES:
        return EXPLICIT_TIER_ALIASES[normed], "explicit_alias"
    # Priority 3: Vague program alias (resolved ONLY for that program from policy context)
    if normed in PROGRAM_ALIASES:
        pid = PROGRAM_ALIASES[normed]
        resolved_tid = _resolve_program_from_context(pid, context)
        return resolved_tid, f"resolved_from_context:{pid}"
    all_candidates = sorted(set(tiers_by_id.keys()) | set(_RAW_EXPLICIT_ALIASES.keys()))
    close = difflib.get_close_matches(raw_ref, all_candidates, n=3, cutoff=0.4)
    hint = f" (did you mean: {', '.join(close)}?)" if close else ""
    raise ValueError(f"Unknown rights tier or program {raw_ref!r}{hint}")


def resolve_selection(selections, context=None, catalog_dir=None):
    catalog = load_catalog(catalog_dir)
    tiers_by_id = catalog["tiers_by_id"]
    known_normed = (
        {_norm(tid) for tid in tiers_by_id.keys()}
        | set(EXPLICIT_TIER_ALIASES.keys())
        | set(PROGRAM_ALIASES.keys())
    )
    tokens = split_selections(
        selections if isinstance(selections, (list, tuple)) else [selections],
        known_normed=known_normed,
    )
    if not tokens:
        raise ValueError("No rights selections provided")
    resolved_ids = []
    details = []
    seen = set()
    for token in tokens:
        tid, how = _resolve_single_ref(token, tiers_by_id, context=context)
        if tid in seen:
            continue
        seen.add(tid)
        resolved_ids.append(tid)
        prog, tier = tiers_by_id[tid]
        details.append({
            "input": token,
            "id": tid,
            "name": tier["name"],
            "badge": tier["badge"],
            "track": prog["track"],
            "resolution": how,
        })
    return {
        "rights_refs": resolved_ids,
        "resolved": details,
    }


def assemble_sections(rights_refs, mode="compact", catalog_dir=None, context=None):
    if mode not in VALID_MODES:
        raise ValueError(f"Unsupported rights mode {mode!r}; expected one of {VALID_MODES}")
    if not rights_refs:
        return []
    catalog = load_catalog(catalog_dir)
    tiers_by_id = catalog["tiers_by_id"]
    assembled = []
    seen = set()
    for entry in rights_refs:
        if isinstance(entry, str):
            ref = {"id": entry}
        elif isinstance(entry, dict) and isinstance(entry.get("id"), str):
            ref = entry
        else:
            raise ValueError(f"Invalid rights_refs item: {entry!r}")
        tid, _ = _resolve_single_ref(ref["id"], tiers_by_id, context=context)
        if tid in seen and not isinstance(entry, dict):
            continue
        seen.add(tid)
        ref_mode = ref.get("mode", mode)
        if ref_mode not in VALID_MODES:
            raise ValueError(f"Unsupported mode {ref_mode!r} for {tid!r}; expected one of {VALID_MODES}")
        _, tier = tiers_by_id[tid]
        section = copy.deepcopy(tier["render_modes"][ref_mode])
        section.setdefault("paragraphs", [])
        if "title" in ref:
            section["title"] = ref["title"]
        if "badge" in ref:
            section["badge"] = ref["badge"]
        if "cards_per_row" in ref:
            section["cards_per_row"] = ref["cards_per_row"]
        if ref.get("note"):
            section["paragraphs"].append(ref["note"])
        assembled.append(section)
    return assembled



def _display_width_units(text):
    total = 0.0
    for ch in text:
        code = ord(ch)
        if code > 127:
            total += 1.0
        elif ch.isspace() or ch in ".-·/":
            total += 0.35
        else:
            total += 0.58
    return total


def _short_tier_name(name):
    s = name.strip()
    if s.startswith("平安") and len(s) > 2:
        s = s[2:]
    for suffix in ("会员", "服务", "计划"):
        if s.endswith(suffix) and len(s) > len(suffix) + 1:
            s = s[:-len(suffix)]
            break
    return s.strip()


def _pick_signature_kpi(tier):
    hdr = tier["standalone_header"]
    highlights = hdr["highlights"]
    chosen = next((item for item in highlights if item.get("label") not in ("服务期限", "达标条件")), highlights[0])
    kpi = copy.deepcopy(chosen)
    kpi["label"] = tier["name"]
    return kpi


def build_render_spec(
    selections,
    mode="auto",
    context=None,
    title=None,
    subtitle=None,
    eyebrow=None,
    catalog_dir=None,
):
    if mode not in ("auto",) + VALID_MODES:
        raise ValueError(f"Unsupported mode {mode!r}; expected 'auto', 'compact', or 'full'")
    res = resolve_selection(selections, context=context, catalog_dir=catalog_dir)
    resolved_ids = res["rights_refs"]
    catalog = load_catalog(catalog_dir)
    tiers = [catalog["tiers_by_id"][tid][1] for tid in resolved_ids]
    effective_mode = ("full" if len(resolved_ids) == 1 else "compact") if mode == "auto" else mode

    if len(tiers) == 1:
        hdr = copy.deepcopy(tiers[0]["standalone_header"])
        spec_eyebrow = hdr["eyebrow"]
        spec_title = hdr["title"]
        spec_subtitle = hdr["subtitle"]
        spec_highlights = hdr["highlights"]
    else:
        spec_eyebrow = "中国平安专属权益礼遇"
        if len(tiers) == 2:
            n1 = _short_tier_name(tiers[0]["name"])
            n2 = _short_tier_name(tiers[1]["name"])
            cand1 = f"{n1}与{n2}权益"
            cand2 = f"{n1}与{n2}"
            if _display_width_units(cand1) <= 10.5:
                spec_title = cand1
            elif _display_width_units(cand2) <= 10.5:
                spec_title = cand2
            else:
                spec_title = "平安专属权益组合方案"
        else:
            spec_title = "平安专属权益组合方案"
        joined = " + ".join(t["name"] for t in tiers)
        if len(joined) <= 32:
            spec_subtitle = f"自选组合 · {joined}"
        elif len(joined) <= 40:
            spec_subtitle = joined
        else:
            spec_subtitle = " + ".join(t["name"] for t in tiers[:3]) + f" 等 {len(tiers)} 项权益"
        if len(tiers) <= 3:
            spec_highlights = [_pick_signature_kpi(t) for t in tiers]
        else:
            spec_highlights = [
                {
                    "label": "已选专属权益",
                    "value": str(len(tiers)),
                    "unit": "项礼遇",
                    "detail": "按需精选 · 确认清晰交付",
                },
                _pick_signature_kpi(tiers[0]),
                _pick_signature_kpi(tiers[1]),
            ]

    if eyebrow:
        spec_eyebrow = eyebrow
    if title:
        spec_title = title
    if subtitle:
        spec_subtitle = subtitle

    return {
        "eyebrow": spec_eyebrow,
        "title": spec_title,
        "subtitle": spec_subtitle,
        "highlights": spec_highlights,
        "rights_mode": effective_mode,
        "rights_refs": resolved_ids,
    }

def match_rights(
    new_premium_wan=None,
    total_premium_wan=None,
    designated_jujia_wan=None,
    critical_illness_annual_wan=None,
    medical_product=None,
    vip_std_wan=None,
    lifetime_paid_wan=None,
    region=None,
    has_health_policy=True,
    non_single_pay=True,
    include_superseded=False,
    catalog_dir=None,
):
    catalog = load_catalog(catalog_dir)
    tiers = catalog["tiers_by_id"]
    matched = []
    gaps = []
    notes = []

    def add_match(tid, reason, warnings=None, recommended=True):
        prog, tier = tiers[tid]
        matched.append({
            "id": tid,
            "program_id": prog["program_id"],
            "track": prog["track"],
            "name": tier["name"],
            "badge": tier["badge"],
            "reason": reason,
            "prerequisites": tier["threshold"].get("prerequisites", []),
            "warnings": warnings or [],
            "recommended": recommended,
        })

    # 1. Family Office
    fo_hit = None
    for tid, nmin, tmin in (
        ("family_office.zhizun", None, 10000),
        ("family_office.zungui", 3000, 4388),
        ("family_office.formal", 1000, 1888),
        ("family_office.zhun", 600, 688),
    ):
        if _meets(new_premium_wan, nmin) or _meets(total_premium_wan, tmin):
            reasons = []
            if _meets(new_premium_wan, nmin):
                reasons.append(f"新单 {new_premium_wan:g}万≥{nmin}万")
            if _meets(total_premium_wan, tmin):
                reasons.append(f"新老单 {total_premium_wan:g}万≥{tmin}万")
            fo_hit = tid
            add_match(tid, "；".join(reasons))
            break
    if fo_hit is None and (new_premium_wan is not None or total_premium_wan is not None):
        gaps.append({"track": "family_office", "next_id": "family_office.zhun", "requirement": "新单600万 或 财富（新老单）688万"})
    elif fo_hit and fo_hit != "family_office.zhizun":
        next_map = {
            "family_office.zhun": ("family_office.formal", "新单1000万 或 财富1888万"),
            "family_office.formal": ("family_office.zungui", "新单3000万 或 财富4388万"),
            "family_office.zungui": ("family_office.zhizun", "财富（新老单）1亿元"),
        }
        nid, req = next_map[fo_hit]
        gaps.append({"track": "family_office", "next_id": nid, "requirement": req})

    # 2. Kangyang
    ky_hit = None
    for tid, nmin, tmin in (
        ("kangyang.zhenxiang_v3", None, 4388),
        ("kangyang.zhenxiang_v2", None, 3288),
        ("kangyang.zhenxiang_v1", 1000, 1888),
        ("kangyang.yixiangjia", 800, 1000),
        ("kangyang.yixiang_plus", 600, 688),
        ("kangyang.yixiang", 500, 588),
    ):
        if _meets(new_premium_wan, nmin) or _meets(total_premium_wan, tmin):
            reasons = []
            if _meets(new_premium_wan, nmin):
                reasons.append(f"新单 {new_premium_wan:g}万≥{nmin}万")
            if _meets(total_premium_wan, tmin):
                reasons.append(f"新老单 {total_premium_wan:g}万≥{tmin}万")
            ky_hit = tid
            add_match(tid, "；".join(reasons))
            break
    if ky_hit is None and (new_premium_wan is not None or total_premium_wan is not None):
        gaps.append({"track": "eldercare_kangyang", "next_id": "kangyang.yixiang", "requirement": "新单500万 或 新老单588万"})
    elif ky_hit and ky_hit != "kangyang.zhenxiang_v3":
        next_map = {
            "kangyang.yixiang": ("kangyang.yixiang_plus", "新单600万 或 新老单688万"),
            "kangyang.yixiang_plus": ("kangyang.yixiangjia", "新单800万 或 新老单1000万"),
            "kangyang.yixiangjia": ("kangyang.zhenxiang_v1", "新单1000万 或 新老单1888万"),
            "kangyang.zhenxiang_v1": ("kangyang.zhenxiang_v2", "新老单3288万"),
            "kangyang.zhenxiang_v2": ("kangyang.zhenxiang_v3", "新老单4388万"),
        }
        nid, req = next_map[ky_hit]
        gaps.append({"track": "eldercare_kangyang", "next_id": nid, "requirement": req})

    # 3. Life Dignity
    ld_min_new = 800 if ky_hit else 1000
    if _meets(new_premium_wan, ld_min_new) or _meets(total_premium_wan, 2688):
        reasons = []
        if _meets(new_premium_wan, ld_min_new):
            label = "康养会员新单" if ky_hit else "非康养会员新单"
            reasons.append(f"{label} {new_premium_wan:g}万≥{ld_min_new}万")
        if _meets(total_premium_wan, 2688):
            reasons.append(f"新老单 {total_premium_wan:g}万≥2688万")
        add_match("life_dignity.standard", "；".join(reasons), recommended=False)

    # 4. Jujia
    ky_includes_jujia = ky_hit in {
        "kangyang.yixiang_plus",
        "kangyang.yixiangjia",
        "kangyang.zhenxiang_v1",
        "kangyang.zhenxiang_v2",
        "kangyang.zhenxiang_v3",
    }
    for tid, nmin, dmin in (
        ("jujia.v2_youxiang", 408, 160),
        ("jujia.v2", 358, 140),
        ("jujia.v1_youxiang", 208, 80),
        ("jujia.v1", 158, 60),
        ("jujia.v0", 108, 40),
    ):
        if _meets(new_premium_wan, nmin):
            if designated_jujia_wan is not None and designated_jujia_wan < dmin:
                continue
            jj_warnings = []
            if designated_jujia_wan is None:
                jj_warnings.append(f"其中指定产品保费门槛≥{dmin}万元")
            add_match(
                tid,
                f"特定新单 {new_premium_wan:g}万≥{nmin}万（指定门槛{dmin}万）",
                warnings=jj_warnings,
                recommended=(not ky_includes_jujia) or include_superseded,
            )
            if ky_includes_jujia:
                notes.append("康养逸享Plus及以上已含居家管家权益，如需独立居家可自行指定。")
            break

    # 5. Sidong Baojianyi
    if _meets(new_premium_wan, 1000):
        reg = (region or "").strip().lower()
        if reg in ("beijing", "bj", "北京"):
            add_match("sidong_baojianyi.jinghua", f"当年指定新单 {new_premium_wan:g}万≥1000万（北京京华版）")
        else:
            add_match("sidong_baojianyi.fanhua", f"当年指定新单 {new_premium_wan:g}万≥1000万（繁花版）")

    # 6. Yuxiang Guoyi
    if _meets(new_premium_wan, 200):
        copies = min(2, int(new_premium_wan // 200))
        add_match(
            "yuxiang_guoyi.standard",
            f"当年指定新单 {new_premium_wan:g}万≥200万（最多{copies}份/年）",
            recommended=(not _meets(new_premium_wan, 1000)) or include_superseded,
        )

    # 7. Zhenxiang Jiayi
    if non_single_pay and new_premium_wan is not None:
        if new_premium_wan >= 60:
            add_match("zhenxiang_jiayi.v3", f"单件指定新单 {new_premium_wan:g}万≥60万")
        elif new_premium_wan >= 40:
            add_match("zhenxiang_jiayi.v2", f"单件指定新单 {new_premium_wan:g}万（40-60万）")
        elif new_premium_wan >= 30:
            add_match("zhenxiang_jiayi.v1", f"单件指定新单 {new_premium_wan:g}万（30-40万）")

    # 8. Jiuyitong
    if non_single_pay and _meets(new_premium_wan, 20):
        add_match(
            "jiuyitong.standard",
            f"单件指定新单 {new_premium_wan:g}万≥20万（非趸交）",
            recommended=(not _meets(new_premium_wan, 30)) or include_superseded,
        )

    # 9. Anyouhu
    if critical_illness_annual_wan is not None:
        if critical_illness_annual_wan >= 1:
            add_match("anyouhu.international", f"指定组合年交 {critical_illness_annual_wan:g}万≥1万")
        elif critical_illness_annual_wan >= 0.3:
            add_match("anyouhu.domestic", f"指定组合年交 {critical_illness_annual_wan:g}万（0.3-1万）")

    # 10. Anyouyi
    ayy_tid = _product_matches_anyouyi(medical_product)
    if ayy_tid:
        add_match(ayy_tid, f"匹配医疗险产品：{medical_product}")

    # 11. VIP Shanghai
    if _meets(lifetime_paid_wan, 600):
        add_match("vip_shanghai.lifetime_vip", f"有效保单累交 {lifetime_paid_wan:g}万≥600万")
    if vip_std_wan is not None:
        for tid, smin in (
            ("vip_shanghai.black_diamond", 100),
            ("vip_shanghai.gold_diamond", 60),
            ("vip_shanghai.diamond", 30),
            ("vip_shanghai.platinum_v2", 20),
            ("vip_shanghai.platinum_v1", 10),
            ("vip_shanghai.gold_v3", 7),
            ("vip_shanghai.gold_v2", 5),
            ("vip_shanghai.gold_v1", 3),
            ("vip_shanghai.baiyin", 0),
        ):
            if vip_std_wan >= smin:
                add_match(tid, f"折标保费 {vip_std_wan:g}万≥{smin}万")
                break

    return {
        "recommended_refs": [item["id"] for item in matched if item["recommended"]],
        "all_matched": matched,
        "next_tier_gaps": gaps,
        "notes": notes,
    }


def _context_from_args(args):
    ctx = {}
    if args.new_premium is not None:
        ctx["new_premium_wan"] = args.new_premium
    if args.total_premium is not None:
        ctx["total_premium_wan"] = args.total_premium
    if args.designated_jujia is not None:
        ctx["designated_jujia_wan"] = args.designated_jujia
    if args.ci_annual is not None:
        ctx["critical_illness_annual_wan"] = args.ci_annual
    if args.medical_product is not None:
        ctx["medical_product"] = args.medical_product
    if args.vip_std is not None:
        ctx["vip_std_wan"] = args.vip_std
    if args.lifetime_paid is not None:
        ctx["lifetime_paid_wan"] = args.lifetime_paid
    if args.region is not None:
        ctx["region"] = args.region
    if args.single_pay:
        ctx["non_single_pay"] = False
    return ctx


def _cmd_list(args):
    catalog = load_catalog(args.catalog_dir)
    rows = []
    for prog in catalog["programs"]:
        if args.track and prog["track"] != args.track:
            continue
        for tier in prog["tiers"]:
            rows.append({
                "id": tier["id"],
                "track": prog["track"],
                "track_label": prog["track_label"],
                "name": tier["name"],
                "badge": tier["badge"],
                "threshold": tier["threshold"]["summary"],
            })
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    for row in rows:
        print(f"{row['id']:<30} [{row['track_label']}] {row['name']}  |  {row['badge']}")


def _cmd_show(args):
    sections = assemble_sections(args.tier_ids, mode=args.mode, catalog_dir=args.catalog_dir)
    print(json.dumps(sections, ensure_ascii=False, indent=2))


def _cmd_assemble(args):
    sections = assemble_sections(args.tier_ids, mode=args.mode, catalog_dir=args.catalog_dir)
    payload = json.dumps(sections, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload, encoding="utf-8")
        print(str(out_path.resolve()))
    else:
        print(payload, end="")


def _cmd_resolve(args):
    ctx = _context_from_args(args)
    try:
        result = resolve_selection(args.selections, context=ctx, catalog_dir=args.catalog_dir)
        if args.assemble:
            result["sections"] = assemble_sections(
                result["rights_refs"],
                mode=args.mode,
                catalog_dir=args.catalog_dir,
                context=ctx,
            )
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2), file=sys.stderr)
        sys.exit(1)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def _cmd_build_spec(args):
    ctx = _context_from_args(args)
    try:
        spec = build_render_spec(
            args.selections,
            mode=args.mode,
            context=ctx,
            title=args.title,
            subtitle=args.subtitle,
            eyebrow=args.eyebrow,
            catalog_dir=args.catalog_dir,
        )
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2), file=sys.stderr)
        sys.exit(1)
    payload = json.dumps(spec, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload, encoding="utf-8")
        print(str(out_path.resolve()))
    else:
        print(payload, end="")


def _cmd_match(args):
    result = match_rights(
        new_premium_wan=args.new_premium,
        total_premium_wan=args.total_premium,
        designated_jujia_wan=args.designated_jujia,
        critical_illness_annual_wan=args.ci_annual,
        medical_product=args.medical_product,
        vip_std_wan=args.vip_std,
        lifetime_paid_wan=args.lifetime_paid,
        region=args.region,
        has_health_policy=(not args.no_health_policy),
        non_single_pay=(not args.single_pay),
        include_superseded=args.include_superseded,
        catalog_dir=args.catalog_dir,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


def _cmd_build_index(args):
    index_path, index_data = build_index(args.catalog_dir)
    print(json.dumps({
        "index_path": str(index_path),
        "program_count": index_data["program_count"],
        "tier_count": index_data["tier_count"],
        "source_count": index_data["source_count"],
    }, ensure_ascii=False, indent=2))


def _cmd_validate(args):
    report = validate_catalog(args.catalog_dir, args.kb_root)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report["ok"]:
        sys.exit(1)


def _add_context_args(parser):
    parser.add_argument("--new-premium", type=float, help="Annual new-policy total premium in 万元")
    parser.add_argument("--total-premium", type=float, help="New + old total premium in 万元")
    parser.add_argument("--designated-jujia", type=float, help="Designated product premium for Jujia in 万元")
    parser.add_argument("--ci-annual", type=float, help="Critical-illness combo annual premium in 万元")
    parser.add_argument("--medical-product", help="Medical insurance product name for Anyouyi matching")
    parser.add_argument("--vip-std", type=float, help="VIP standardized premium in 万元")
    parser.add_argument("--lifetime-paid", type=float, help="Cumulative paid premium for lifetime VIP in 万元")
    parser.add_argument("--region", help="Customer region, e.g. shanghai or beijing")
    parser.add_argument("--single-pay", action="store_true")


def main():
    parser = argparse.ArgumentParser(description="Ping An pre-cooked customer rights catalog tool")
    parser.add_argument("--catalog-dir", type=Path, help="Path to rights_catalog directory")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="List available rights tiers")
    p_list.add_argument("--track", choices=sorted(VALID_TRACKS))
    p_list.add_argument("--json", action="store_true")
    p_list.set_defaults(func=_cmd_list)

    p_show = sub.add_parser("show", help="Show assembled section JSON for tier id(s) or alias(es)")
    p_show.add_argument("tier_ids", nargs="+")
    p_show.add_argument("--mode", choices=VALID_MODES, default="compact")
    p_show.set_defaults(func=_cmd_show)

    p_asm = sub.add_parser("assemble", help="Assemble render.py-ready sections array")
    p_asm.add_argument("tier_ids", nargs="+")
    p_asm.add_argument("--mode", choices=VALID_MODES, default="compact")
    p_asm.add_argument("--out", type=Path)
    p_asm.set_defaults(func=_cmd_assemble)

    p_res = sub.add_parser("resolve", help="Resolve explicit tier selections and/or vague program names")
    p_res.add_argument("selections", nargs="+", help="Tier ids, aliases, or vague names (e.g. '康养v3+家办至尊')")
    _add_context_args(p_res)
    p_res.add_argument("--assemble", action="store_true")
    p_res.add_argument("--mode", choices=VALID_MODES, default="compact")
    p_res.set_defaults(func=_cmd_resolve)

    p_bs = sub.add_parser("build-spec", help="Build a ready-to-render infographic spec JSON from selections")
    p_bs.add_argument("selections", nargs="+")
    _add_context_args(p_bs)
    p_bs.add_argument("--mode", choices=("auto",) + VALID_MODES, default="auto")
    p_bs.add_argument("--eyebrow")
    p_bs.add_argument("--title")
    p_bs.add_argument("--subtitle")
    p_bs.add_argument("--out", type=Path)
    p_bs.set_defaults(func=_cmd_build_spec)

    p_match = sub.add_parser("match", help="Internal lookup of qualifying tiers from policy parameters")
    _add_context_args(p_match)
    p_match.add_argument("--no-health-policy", action="store_true")
    p_match.add_argument("--include-superseded", action="store_true")
    p_match.set_defaults(func=_cmd_match)

    p_idx = sub.add_parser("build-index", help="Regenerate index.json from programs/*.json")
    p_idx.set_defaults(func=_cmd_build_index)

    p_val = sub.add_parser("validate", help="Validate schema, index sync, SHA-256, quotes, and clean client copy")
    p_val.add_argument("--kb-root", type=Path, help="Path containing 知识库/客户权益/")
    p_val.set_defaults(func=_cmd_validate)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
