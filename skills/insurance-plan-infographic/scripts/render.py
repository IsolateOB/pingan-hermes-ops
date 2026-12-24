import argparse
from decimal import Decimal
from functools import lru_cache
import importlib.util
import json
import math
import os
from pathlib import Path
import re

from PIL import Image, ImageDraw, ImageFont


PAPER, WHITE, INK = "#15382F", "#FFFEFA", "#193B33"
LIGHT_TOP, DARK_HEADER, DARK_LINE = "#F5F4EE", "#0C241E", "#2D5549"
BODY, MUTED, LINE = "#2D4841", "#51655D", "#D4DED2"
GOLD, GOLD_TEXT, GOLD_LINE = "#B18851", "#7F571E", "#E2D3B0"
MARGIN = 56
ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
DEFAULT_LOGOS = (
    {"file": "logo-pingan.png", "height": 72, "y_offset": 0},
    {"file": "logo-fengming.png", "height": 72, "y_offset": 0},
)
TOKEN = re.compile(
    r"[（《「【“]?[A-Za-z0-9][A-Za-z0-9.,%/+–-]*(?:[ \t]?(?:万元|元|积分|个月|岁|天|周|次|年))?[）》」】”。、，；：？！]*"
    r"|[（《「【“]+[^\s][）》」】”。、，；：？！]*"
    r"|[^\s][）》」】”。、，；：？！]*"
    r"|[ \t]+"
)


def font_path(explicit, candidates, required=False):
    for name in ([explicit] if explicit else candidates):
        path = Path(name)
        if path.is_file():
            return path
    if required or explicit:
        raise ValueError(f"Cannot find a CJK font: {explicit or 'specify --font'}")
    return None


def resolve_logos(spec, canvas_width):
    if spec.get("show_logos") is False:
        return []
    scale_factor = min(1.0, max(0.74, (canvas_width - 200) / 1200))
    if "logos" in spec:
        raw = spec.get("logos") or []
    else:
        raw = []
        for item in DEFAULT_LOGOS:
            path = ASSETS_DIR / item["file"]
            if path.is_file():
                raw.append({
                    "path": str(path),
                    "height": round(item["height"] * scale_factor),
                    "y_offset": round(item["y_offset"] * scale_factor),
                })
    resolved = []
    for item in raw:
        path = Path(item["path"])
        if not path.is_file():
            raise ValueError(f"Logo file not found: {path}")
        height = item.get("height", round(48 * scale_factor))
        with Image.open(path) as img:
            width = round(height * img.width / img.height)
        resolved.append((path, width, height, item.get("y_offset", 0)))
    return resolved


def resolve_ttc_index(path):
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


class Canvas:
    def __init__(self, width, scale, regular, bold, title):
        self.width = width
        self.scale = scale
        self.faces = {"regular": regular, "bold": bold or regular, "title": title or bold or regular}
        self.indices = {role: resolve_ttc_index(face) for role, face in self.faces.items()}
        self.commands = []

    @lru_cache(maxsize=None)
    def font(self, size, role):
        face = ImageFont.truetype(str(self.faces[role]), size * self.scale, index=self.indices[role])
        if "Noto" in self.faces[role].name:
            try:
                face.set_variation_by_axes([430 if role == "regular" else 660])
            except OSError:
                pass
        return face

    def xy(self, *coords):
        return tuple(round(coord * self.scale) for coord in coords)

    def width_of(self, text, size, role="regular"):
        return self.font(size, role).getlength(text) / self.scale

    def wrap(self, text, width, size, role="regular"):
        result = []
        for part in text.splitlines() or [""]:
            line = ""
            for token in TOKEN.findall(part):
                if self.width_of(token, size, role) > width:
                    raise ValueError(f"Column or card too narrow for {token!r}")
                if line and self.width_of(line + token, size, role) > width:
                    result.append(line.rstrip())
                    line = token.lstrip()
                else:
                    line += token if line else token.lstrip()
            result.append(line.rstrip())
        return result

    def text(self, x, y, text, size, color=BODY, role="regular", align="left"):
        anchor = "mt" if align == "center" else ("rt" if align == "right" else "lt")
        self.commands.append(("text", (self.xy(x, y), text),
                              {"font": self.font(size, role), "fill": color, "anchor": anchor}))

    def lines(self, x, y, lines, size, pitch, **style):
        for index, line in enumerate(lines):
            self.text(x, y + index * pitch, line, size, **style)

    def box(self, bounds, color, radius=0, outline=None):
        if radius:
            self.commands.append(("rounded_rectangle", (self.xy(*bounds),),
                                  {"fill": color, "radius": radius * self.scale,
                                   "outline": outline, "width": self.scale}))
        else:
            self.commands.append(("rectangle", (self.xy(*bounds),), {"fill": color}))

    def line(self, bounds, color=LINE):
        self.commands.append(("line", (self.xy(*bounds),), {"fill": color, "width": self.scale}))

    def image(self, x, y, width, height, img_path):
        self.commands.append(("paste_image", (x, y, width, height, Path(img_path)), {}))

    def save(self, height, output):
        size = self.xy(self.width, height)
        image = Image.new("RGB", size, PAPER)
        draw = ImageDraw.Draw(image)
        for method, args, kwargs in self.commands:
            if method == "paste_image":
                x, y, w, h, img_path = args
                with Image.open(img_path) as raw_logo:
                    logo = raw_logo.convert("RGBA").resize(
                        (round(w * self.scale), round(h * self.scale)),
                        Image.Resampling.LANCZOS,
                    )
                    image.paste(logo, self.xy(x, y), logo)
            else:
                getattr(draw, method)(*args, **kwargs)
        output.parent.mkdir(parents=True, exist_ok=True)
        image.save(output, format="PNG", dpi=(96 * self.scale, 96 * self.scale))
        with Image.open(output) as saved:
            if saved.size != size:
                raise ValueError("Saved image dimensions differ from the layout")
            saved.verify()


def display(value):
    if value is None:
        return "—"
    if isinstance(value, str):
        return value
    if type(value) is int:
        return f"{value:,}"
    if isinstance(value, Decimal) and value.is_finite():
        return format(value, ",f")
    raise ValueError(f"Unsupported cell value: {value!r}")


def draw_masthead_content(c, eyebrow, eyebrow_lines, title_x, title_y, title_lines,
                          subtitle_y, subtitle_lines, logo_dims, logo_block_w, logo_gap, right):
    if eyebrow:
        c.line((MARGIN, 57, MARGIN + 34, 57), GOLD)
        c.lines(MARGIN + 50, 44, eyebrow_lines, 23, 29, color=MUTED, role="bold")
    c.lines(title_x, title_y, title_lines, 58, 74, color=INK, role="title")
    c.lines(title_x, subtitle_y, subtitle_lines, 23, 32, color=MUTED)
    if logo_dims:
        cx = right - logo_block_w
        top_anchor = 44 if eyebrow else title_y
        max_h = max(d[2] for d in logo_dims)
        mid_y = top_anchor + max_h / 2
        div_half = round(max_h * 0.36)
        for idx, (logo_path, w, h, y_off) in enumerate(logo_dims):
            if idx:
                div_x = cx + logo_gap
                c.line((div_x, mid_y - div_half, div_x, mid_y + div_half), "#CFCBC0")
                cx = div_x + 2 + logo_gap
            c.image(cx, mid_y - h / 2 + y_off, w, h, logo_path)
            cx += w


def draw_header(c, spec, right):
    eyebrow = spec.get("eyebrow", "")
    subtitle = spec.get("subtitle", "")
    logo_dims = resolve_logos(spec, c.width)
    logo_gap = 24 if c.width >= 1400 else 18
    logo_block_w = (
        sum(d[1] for d in logo_dims) + max(0, len(logo_dims) - 1) * (logo_gap * 2 + 2)
        if logo_dims else 0
    )

    logo_reserve = (logo_block_w + 48) if logo_dims else 150
    title_x = MARGIN
    eyebrow_lines = c.wrap(eyebrow, right - MARGIN - logo_reserve, 23) if eyebrow else []
    title_y = 67 + 29 * len(eyebrow_lines) if eyebrow else 56
    title_lines = c.wrap(spec["title"], right - title_x - logo_reserve, 58, "title")
    subtitle_y = title_y + 74 * len(title_lines) + 14
    subtitle_lines = c.wrap(subtitle, right - title_x, 23) if subtitle else []
    header_end = subtitle_y + 32 * len(subtitle_lines) + 28

    metrics = spec.get("highlights", [])
    if len(metrics) > 3:
        raise ValueError("Provide at most three key metrics")

    if not metrics:
        c.box((0, 0, c.width, header_end), LIGHT_TOP)
        c.box((0, header_end, c.width, header_end + 3), GOLD)
        draw_masthead_content(c, eyebrow, eyebrow_lines, title_x, title_y, title_lines,
                              subtitle_y, subtitle_lines, logo_dims, logo_block_w, logo_gap, right)
        return header_end + 38

    width = (right - MARGIN) / len(metrics)
    prepared = []
    for metric in metrics:
        title = c.wrap(metric["label"], width - 52, 19, "bold")
        detail = c.wrap(metric["detail"], width - 52, 17) if metric.get("detail") else []
        value = display(metric["value"])
        unit = metric.get("unit", "")
        unit_width = c.width_of(unit, 19) + 10 if unit else 0
        value_size = 43 if c.width_of(value, 43, "bold") + unit_width <= width - 52 else 35
        if c.width_of(value, value_size, "bold") + unit_width > width - 52:
            raise ValueError(f"Key metric too wide: {value!r} {unit}")
        prepared.append((title, value, unit, detail, value_size))

    title_height = 24 * max(len(item[0]) for item in prepared)
    detail_height = 23 * max(len(item[3]) for item in prepared)
    card_top = header_end
    card_bottom = card_top + 2 * 22 + title_height + 50 + detail_height
    split_y = round((card_top + card_bottom) / 2)

    for index in range(5):
        shift = index * 22
        bounds = c.xy(right - 140 - shift, split_y + 6 - shift, right + 240 + shift, card_bottom + 150 + shift)
        c.commands.append(("arc", (bounds, 145, 225), {"fill": "#264B3F", "width": c.scale}))

    c.box((0, 0, c.width, split_y), LIGHT_TOP)
    c.box((0, split_y, c.width, split_y + 3), GOLD)
    draw_masthead_content(c, eyebrow, eyebrow_lines, title_x, title_y, title_lines,
                          subtitle_y, subtitle_lines, logo_dims, logo_block_w, logo_gap, right)

    c.box((MARGIN + 2, split_y, right + 2, card_bottom + 7), "#0B221C", 22)
    c.box((MARGIN, card_top, right, card_bottom), WHITE, 22, "#D5CFC0")
    for index, (title, value, unit, detail, value_size) in enumerate(prepared):
        left = MARGIN + width * index
        if index:
            c.line((left, card_top + 22, left, card_bottom - 22), LINE)
        x = left + 26
        value_y = card_top + 22 + title_height + 4
        c.lines(x, card_top + 22, title, 19, 24, color=MUTED, role="bold")
        c.text(x, value_y, value, value_size, INK, "bold")
        if unit:
            c.text(x + c.width_of(value, value_size, "bold") + 9, value_y + value_size - 19, unit, 19, INK)
        c.lines(x, value_y + 50, detail, 17, 23, color=MUTED)

    return card_bottom + 38


def table_columns(spec, width):
    definitions = spec["columns"]
    keys = [col["key"] for col in definitions]
    if not keys or len(set(keys)) != len(keys):
        raise ValueError("Table columns need distinct keys")
    weights = [float(col.get("weight", 1)) for col in definitions]
    if not all(math.isfinite(weight) and weight > 0 for weight in weights):
        raise ValueError("Column weights must be positive and finite")
    left = MARGIN
    positions = []
    for col, weight in zip(definitions, weights):
        right = left + width * weight / sum(weights)
        align = col.get("align", "left")
        if align not in ("left", "right") or right - left <= 32:
            raise ValueError(f"Invalid alignment or width for column {col['key']!r}")
        positions.append((col, left, right, align))
        left = right
    return keys, positions


def resolve_milestone_details(spec, keys):
    config = spec.get("multiple_milestones")
    if not config:
        return {}
    if not isinstance(config, dict):
        raise ValueError("multiple_milestones must be an object")
    col_key = config.get("column")
    if col_key not in keys:
        raise ValueError(f"multiple_milestones column {col_key!r} is not in table columns")
    base = config.get("base")
    if isinstance(base, bool) or not isinstance(base, (int, Decimal)):
        raise ValueError("multiple_milestones base must be a positive finite number")
    base_dec = Decimal(base)
    if not base_dec.is_finite() or base_dec <= 0:
        raise ValueError("multiple_milestones base must be a positive finite number")
    first_label = config.get("first_label", "首次超总保费（1倍）")
    label_tpl = config.get("label", "超 {n} 倍总保费")
    if not isinstance(first_label, str) or not isinstance(label_tpl, str):
        raise ValueError("multiple_milestones labels must be strings")
    reached = 0
    annotations = {}
    for index, row in enumerate(spec["rows"]):
        cell = row.get(col_key)
        raw_val = cell["value"] if isinstance(cell, dict) else cell
        if isinstance(raw_val, bool) or not isinstance(raw_val, (int, Decimal)):
            continue
        val = Decimal(raw_val)
        if not val.is_finite() or val < base_dec:
            continue
        mult = int(val // base_dec)
        if mult > reached:
            reached = mult
            text = first_label.format(n=mult) if mult == 1 else label_tpl.format(n=mult)
            annotations[index] = (col_key, text)
    return annotations


def draw_table(c, spec, right, y):
    keys, positions = table_columns(spec, right - MARGIN)
    unit = spec.get("unit", "")
    unit_space = c.width_of(unit, 17) + 25 if unit else 0
    title = c.wrap(spec["title"], right - MARGIN - unit_space, 35, "title")
    c.lines(MARGIN, y, title, 35, 45, color="#FFFCED", role="title")
    if unit:
        c.text(right, y + 14, unit, 17, "#C3D4CB", align="right")
    y += len(title) * 45 + 16

    labels = [c.wrap(col["label"], end - start - 32, 21, "bold") for col, start, end, _ in positions]
    header_height = max(55, max(len(lines) for lines in labels) * 27 + 20)
    c.box((MARGIN, y, right, y + header_height + 8), DARK_HEADER, 13, "#365F52")
    for (_, start, end, align), lines in zip(positions, labels):
        x = start + 16 if align == "left" else end - 16
        c.lines(x, y + (header_height - len(lines) * 27) // 2, lines, 21, 27,
                color=WHITE, role="bold", align=align)
    y += header_height
    if not spec["rows"]:
        raise ValueError("The table needs at least one row")
    milestone_annotations = resolve_milestone_details(spec, keys)
    prev_highlighted = False
    for index, row in enumerate(spec["rows"]):
        if set(row) != set(keys):
            raise ValueError(f"Row {index + 1} fields differ from the table columns")
        milestone_col, milestone_text = milestone_annotations.get(index, (None, ""))
        prepared = []
        for col, start, end, align in positions:
            cell = row[col["key"]]
            detail = cell.get("detail", "") if isinstance(cell, dict) else ""
            if not detail and milestone_col == col["key"]:
                detail = milestone_text
            value = display(cell["value"] if isinstance(cell, dict) else cell)
            cell_width = end - start - 32
            role = "bold" if col.get("accent") else "regular"
            lines = c.wrap(value, cell_width, 22, role)
            detail_lines = c.wrap(detail, cell_width + 8, 16, "bold") if detail else []
            height = len(lines) * 27 + len(detail_lines) * 21
            prepared.append((lines, detail_lines, height, role))
        row_height = max(40, max(cell[2] for cell in prepared) + 14)
        has_detail = any(cell[1] for cell in prepared)
        base, emphasis = ("#F7EEDB", "#EFE2C2") if has_detail else (
            (WHITE, "#EAF2EA") if index % 2 else ("#F0F4ED", "#E1ECE0"))
        c.box((MARGIN, y, right, y + row_height), base)
        for col, start, end, _ in positions:
            if col.get("accent"):
                c.box((start, y, end, y + row_height), emphasis)
        if has_detail and prev_highlighted:
            c.line((MARGIN, y, right, y), GOLD_LINE)
        if has_detail:
            c.box((MARGIN, y, MARGIN + 4, y + row_height), GOLD)
        for (col, start, end, align), (lines, details, height, role) in zip(positions, prepared):
            x = start + 16 if align == "left" else end - 16
            top = y + (row_height - height) // 2
            if lines == ["—"] and not details:
                top += 8
            c.lines(x, top, lines, 22, 27, color=INK, role=role, align=align)
            c.lines(x, top + len(lines) * 27, details, 16, 21, color=GOLD_TEXT, role="bold", align=align)
        prev_highlighted = has_detail
        y += row_height
    c.line((MARGIN, y, right, y), "#365F52")
    return y + 32


def resolve_rights_catalog(explicit, spec):
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    if spec.get("rights_catalog"):
        candidates.append(Path(spec["rights_catalog"]))
    if os.environ.get("PINGAN_RIGHTS_CATALOG"):
        candidates.append(Path(os.environ["PINGAN_RIGHTS_CATALOG"]))
    candidates.append(Path("/home/ubuntu/knowledge/pingan/rights_catalog"))
    script_path = Path(__file__).resolve()
    if len(script_path.parents) > 3:
        candidates.append(script_path.parents[3] / "knowledge/pingan/rights_catalog")
    for candidate in candidates:
        if (candidate / "rights_tool.py").is_file() and (candidate / "programs").is_dir():
            return candidate
    raise ValueError("Cannot find rights_catalog directory; specify --rights-catalog or rights_catalog in JSON")


_RIGHTS_TOOL_CACHE = {}


def load_rights_tool(catalog_dir):
    key = str(Path(catalog_dir).resolve())
    if key not in _RIGHTS_TOOL_CACHE:
        tool_path = Path(catalog_dir) / "rights_tool.py"
        loader = importlib.util.spec_from_file_location("pingan_rights_tool", str(tool_path))
        if loader is None or loader.loader is None:
            raise ValueError(f"Failed to load rights tool from {tool_path}")
        module = importlib.util.module_from_spec(loader)
        loader.loader.exec_module(module)
        _RIGHTS_TOOL_CACHE[key] = module
    return _RIGHTS_TOOL_CACHE[key]


def expand_rights_sections(spec, catalog_dir, tool_module=None):
    base_sections = list(spec.get("sections", []))
    refs = spec.get("rights_refs")
    if not refs:
        return base_sections
    module = tool_module or load_rights_tool(catalog_dir)
    assembled = module.assemble_sections(
        refs,
        mode=spec.get("rights_mode", "compact"),
        catalog_dir=catalog_dir,
        context=spec.get("rights_context"),
    )
    return base_sections + assembled


def draw_matrix(c, matrix, right, y):
    cols = matrix["columns"]
    rows = matrix["rows"]
    if not cols or not rows:
        raise ValueError("Matrix requires non-empty columns and rows")
    weights = [float(col.get("weight", 1)) for col in cols]
    if not all(math.isfinite(w) and w > 0 for w in weights):
        raise ValueError("Matrix column weights must be positive and finite")
    total_w = sum(weights)
    avail = right - MARGIN
    bounds = []
    cur_x = MARGIN
    for col, weight in zip(cols, weights):
        nxt_x = cur_x + avail * weight / total_w
        bounds.append((cur_x, nxt_x))
        cur_x = nxt_x
    bounds[-1] = (bounds[-1][0], right)

    # Header row
    h_labels = []
    for col, (x0, x1) in zip(cols, bounds):
        h_labels.append(c.wrap(col["label"], max(20, x1 - x0 - 20), 19, "bold"))
    header_h = max(48, max(len(ls) for ls in h_labels) * 24 + 18)
    c.box((MARGIN, y, right, y + header_h + 8), DARK_HEADER, 13, "#365F52")
    for idx, (col, (x0, x1), lines) in enumerate(zip(cols, bounds, h_labels)):
        if idx:
            c.line((x0, y + 8, x0, y + header_h - 4), "#2D5549")
        align = col.get("header_align", col.get("align", "center"))
        tx = (x0 + x1) / 2 if align == "center" else (x1 - 12 if align == "right" else x0 + 14)
        c.lines(tx, y + (header_h - len(lines) * 24) // 2, lines, 19, 24,
                color=WHITE, role="bold", align=align)
    y += header_h

    span_empty_left = set(matrix.get("span_empty_left", []))
    n_rows = len(rows)
    n_cols = len(cols)
    cat_key = cols[0]["key"]

    # Determine skipped cells (spanned over by right neighbor when empty)
    skipped = set()
    h_span_left = {}
    for r_idx, row in enumerate(rows):
        for c_idx in range(1, n_cols):
            if cols[c_idx]["key"] in span_empty_left:
                left_val = display(row.get(cols[c_idx - 1]["key"], "")).strip()
                if not left_val:
                    skipped.add((r_idx, c_idx - 1))
                    h_span_left[(r_idx, c_idx)] = c_idx - 1

    # Compute category block index per row for alternating subtle tinting
    cat_blocks = []
    block_idx = -1
    prev_cat = None
    for row in rows:
        cat_val = display(row.get(cat_key, ""))
        if cat_val != prev_cat:
            block_idx += 1
            prev_cat = cat_val
        cat_blocks.append(block_idx)

    # Build vertical merge spans -> list of active cells: (r0, r1, c_idx, x0, x1, text, align)
    ROLE_STYLES = {
        "category": (19, 25, "bold", 10),
        "group": (18, 24, "bold", 10),
        "item": (18, 24, "bold", 14),
        "detail": (17, 22, "regular", 14),
        "quota": (18, 24, "bold", 10),
    }
    cells = []
    for c_idx, col in enumerate(cols):
        key = col["key"]
        role = col.get("role", "detail")
        merge = bool(col.get("merge"))
        merge_key = col.get("merge_key")
        r_idx = 0
        while r_idx < n_rows:
            if (r_idx, c_idx) in skipped:
                r_idx += 1
                continue
            raw_val = rows[r_idx].get(key, "")
            val = "" if raw_val is None else display(raw_val)
            start_col = h_span_left.get((r_idx, c_idx), c_idx)
            x0, x1 = bounds[start_col][0], bounds[c_idx][1]
            align = col.get("span_align", col.get("align", "left")) if start_col != c_idx else col.get("align", "left")
            r_end = r_idx + 1
            if merge_key:
                mg = rows[r_idx].get(merge_key)
                if mg:
                    while (
                        r_end < n_rows
                        and (r_end, c_idx) not in skipped
                        and h_span_left.get((r_end, c_idx), c_idx) == start_col
                        and rows[r_end].get(merge_key) == mg
                        and display(rows[r_end].get(key, "")) == val
                    ):
                        r_end += 1
            elif merge and val.strip():
                cat_v = display(rows[r_idx].get(cat_key, ""))
                while (
                    r_end < n_rows
                    and (r_end, c_idx) not in skipped
                    and h_span_left.get((r_end, c_idx), c_idx) == start_col
                    and display(rows[r_end].get(key, "")) == val
                    and (c_idx == 0 or display(rows[r_end].get(cat_key, "")) == cat_v)
                ):
                    r_end += 1
            fsize, pitch, frole, pad_x = ROLE_STYLES.get(role, (17, 22, "regular", 12))
            wrapped = c.wrap(val, max(20, x1 - x0 - pad_x * 2), fsize, frole) if val.strip() else []
            text_h = len(wrapped) * pitch
            cells.append({
                "r0": r_idx,
                "r1": r_end,
                "c_idx": c_idx,
                "x0": x0,
                "x1": x1,
                "val": val,
                "lines": wrapped,
                "text_h": text_h,
                "role": role,
                "fsize": fsize,
                "pitch": pitch,
                "frole": frole,
                "pad_x": pad_x,
                "align": align,
                "cat_block": cat_blocks[r_idx],
            })
            r_idx = r_end

    # Compute row heights
    row_heights = [38] * n_rows
    for cell in cells:
        if cell["r1"] - cell["r0"] == 1:
            row_heights[cell["r0"]] = max(row_heights[cell["r0"]], cell["text_h"] + 14)
    for cell in cells:
        span = cell["r1"] - cell["r0"]
        if span > 1:
            cur_h = sum(row_heights[cell["r0"]:cell["r1"]])
            need = cell["text_h"] + 16
            if need > cur_h:
                extra = math.ceil((need - cur_h) / span)
                for r in range(cell["r0"], cell["r1"]):
                    row_heights[r] += extra

    row_tops = [y]
    for h in row_heights:
        row_tops.append(row_tops[-1] + h)
    bottom = row_tops[-1]

    # Pass 1: cell backgrounds
    gold_quotas = {"不限次", "0积分", "专属享有", "免费专属", "专属礼遇"}
    for cell in cells:
        y0, y1 = row_tops[cell["r0"]], row_tops[cell["r1"]]
        role = cell["role"]
        alt_block = cell["cat_block"] % 2
        if role == "category":
            bg = "#EFECE2" if alt_block == 0 else "#E6EFEA"
        elif role == "group":
            bg = "#F7F5EE" if alt_block == 0 else "#EFF5F1"
        elif role == "quota":
            if cell["val"].strip() in gold_quotas:
                bg = "#FAF3E3"
            elif cell["r1"] - cell["r0"] > 1:
                bg = "#F7F5EE"
            else:
                bg = WHITE if cell["r0"] % 2 == 0 else "#F4F7F3"
        else:
            bg = WHITE if cell["r0"] % 2 == 0 else "#F4F7F3"
        c.box((cell["x0"], y0, cell["x1"], y1), bg)

    # Pass 2: cell grid lines
    for cell in cells:
        y0, y1 = row_tops[cell["r0"]], row_tops[cell["r1"]]
        if cell["c_idx"] < n_cols - 1:
            v_color = "#C8D0C8" if cell["c_idx"] == 0 else "#DCE3DC"
            c.line((cell["x1"], y0, cell["x1"], y1), v_color)
        if cell["r1"] < n_rows:
            is_cat_edge = cat_blocks[cell["r1"]] != cat_blocks[cell["r1"] - 1]
            h_color = "#BFC9C2" if is_cat_edge else "#E0E6E0"
            c.line((cell["x0"], y1, cell["x1"], y1), h_color)
    c.line((MARGIN, y, MARGIN, bottom), "#365F52")
    c.line((right, y, right, bottom), "#365F52")
    c.line((MARGIN, bottom, right, bottom), "#365F52")

    # Pass 3: cell text
    for cell in cells:
        if not cell["lines"]:
            continue
        y0, y1 = row_tops[cell["r0"]], row_tops[cell["r1"]]
        top = y0 + (y1 - y0 - cell["text_h"]) // 2
        align = cell["align"]
        if align == "center":
            tx = (cell["x0"] + cell["x1"]) / 2
        elif align == "right":
            tx = cell["x1"] - cell["pad_x"]
        else:
            tx = cell["x0"] + cell["pad_x"]
        role = cell["role"]
        if role == "quota":
            color = GOLD_TEXT if cell["val"].strip() in gold_quotas else INK
        elif role == "detail":
            color = BODY
        elif role == "group":
            color = "#26463E"
        else:
            color = INK
        c.lines(tx, top, cell["lines"], cell["fsize"], cell["pitch"],
                color=color, role=cell["frole"], align=align)

    return bottom + 20


def draw_sections(c, sections, right, y, top_divider=True):
    for idx, section in enumerate(sections):
        if idx or top_divider:
            c.line((MARGIN, y, right, y), DARK_LINE)
            y += 25
        else:
            y += 8
        badge = section.get("badge", "")
        badge_width = c.width_of(badge, 18, "bold") + 36 if badge else 0
        title = c.wrap(section["title"], right - MARGIN - badge_width - 22, 33, "title")
        c.lines(MARGIN, y, title, 33, 43, color="#FFFCED", role="title")
        if badge:
            c.box((right - badge_width, y, right, y + 40), "#254E42", 19, "#3D6C5E")
            c.text(right - 18, y + 10, badge, 18, "#E8D39E", "bold", align="right")
        y += len(title) * 43 + 12
        for paragraph in section.get("paragraphs", []):
            lines = c.wrap(paragraph, right - MARGIN, 19)
            c.lines(MARGIN, y, lines, 19, 27, color="#D3E0D8")
            y += len(lines) * 27 + 10

        if section.get("matrix"):
            y = draw_matrix(c, section["matrix"], right, y)

        cards = section.get("cards", [])
        if cards:
            count = section.get("cards_per_row", min(2, len(cards)) or 1)
            if type(count) is not int or not 1 <= count <= 3:
                raise ValueError("cards_per_row must be 1, 2, or 3")
            width = (right - MARGIN - (count - 1) * 18) / count
            for start in range(0, len(cards), count):
                group = []
                for card in cards[start:start + count]:
                    name = c.wrap(card["title"], width - 60, 22, "bold")
                    lines = [line for paragraph in card["lines"]
                             for line in c.wrap(paragraph, width - 38, 18)]
                    group.append((name, lines, len(name) * 28 + len(lines) * 25 + 52))
                height = max(item[2] for item in group)
                for index, (name, lines, _) in enumerate(group):
                    x = MARGIN + index * (width + 18)
                    c.box((x, y, x + width, y + height), "#F4F6F1", 16, "#DCE6DA")
                    c.line((x + 19, y + 27, x + 36, y + 27), GOLD)
                    c.lines(x + 47, y + 16, name, 22, 28, color=INK, role="bold")
                    c.lines(x + 19, y + 26 + len(name) * 28, lines, 18, 25)
                y += height + 16
        y += 14
    return y


def main():
    parser = argparse.ArgumentParser(description="Render a Chinese insurance plan infographic")
    parser.add_argument("input", type=Path, nargs="?")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--width", type=int, default=1120)
    parser.add_argument("--scale", type=int, choices=(1, 2, 3), default=2)
    parser.add_argument("--font")
    parser.add_argument("--bold-font")
    parser.add_argument("--title-font")
    parser.add_argument("--rights-catalog", type=Path)
    parser.add_argument("--rights", nargs="+", action="append", help="One-shot rights selection(s), e.g. '平安居家 v2优享' or '康养 v3+家办至尊'")
    parser.add_argument("--mode", choices=("auto", "compact", "full"), default="auto")
    parser.add_argument("--eyebrow")
    parser.add_argument("--title")
    parser.add_argument("--subtitle")
    parser.add_argument("--new-premium", type=float)
    parser.add_argument("--total-premium", type=float)
    parser.add_argument("--designated-jujia", type=float)
    parser.add_argument("--ci-annual", type=float)
    parser.add_argument("--medical-product")
    parser.add_argument("--vip-std", type=float)
    parser.add_argument("--lifetime-paid", type=float)
    parser.add_argument("--region")
    parser.add_argument("--single-pay", action="store_true")
    args = parser.parse_args()
    has_input = args.input is not None
    has_rights = bool(args.rights)
    if has_input == has_rights:
        parser.error("Provide exactly one of positional input JSON or --rights")
    if args.width < 720 or args.out.suffix.lower() != ".png":
        parser.error("Set --width to at least 720 and use a .png output path")
    windows = Path("C:/Windows/Fonts")
    cloud_fonts = Path("/home/ubuntu/.hermes/share/fonts/insurance-plan-infographic")
    try:
        regular = font_path(args.font, [cloud_fonts / "NotoSansSC-VF.ttf", windows / "NotoSansSC-VF.ttf",
                                      windows / "msyh.ttc",
                                      "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"],
                            required=True)
        bold = font_path(args.bold_font, [regular] if args.font else [
            cloud_fonts / "NotoSansSC-VF.ttf", windows / "NotoSansSC-VF.ttf", windows / "msyhbd.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        ])
        title = font_path(args.title_font, [bold or regular] if args.font else [
            cloud_fonts / "NotoSerifSC-VF.ttf", windows / "NotoSerifSC-VF.ttf",
            "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc",
        ])
        tool_mod = None
        if has_rights:
            flat_rights = [item for group in args.rights for item in group]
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
            catalog_dir = resolve_rights_catalog(args.rights_catalog, {})
            tool_mod = load_rights_tool(catalog_dir)
            spec = tool_mod.build_render_spec(
                flat_rights,
                mode=args.mode,
                context=ctx or None,
                title=args.title,
                subtitle=args.subtitle,
                eyebrow=args.eyebrow,
                catalog_dir=catalog_dir,
            )
            sections = expand_rights_sections(spec, catalog_dir, tool_module=tool_mod)
        else:
            spec = json.loads(args.input.read_text(encoding="utf-8-sig"), parse_float=Decimal)
            catalog_dir = resolve_rights_catalog(args.rights_catalog, spec) if spec.get("rights_refs") else None
            sections = expand_rights_sections(spec, catalog_dir)
        has_table = bool(spec.get("table"))
        if not has_table and not sections:
            raise ValueError("Provide either 'table' or 'sections'/'rights_refs'")
        c = Canvas(args.width, args.scale, regular, bold, title)
        right = c.width - MARGIN
        y = draw_header(c, spec, right)
        if has_table:
            y = draw_table(c, spec["table"], right, y)
        for note in spec.get("notes", []):
            lines = c.wrap(note, right - MARGIN, 17)
            c.lines(MARGIN, y, lines, 17, 24, color="#C3D4CB")
            y += len(lines) * 24 + 7
        y = draw_sections(c, sections, right, y, top_divider=has_table)
        c.save(y + 24, args.out)
    except (TypeError, ValueError, KeyError, OSError) as exc:
        parser.exit(1, f"Render error: {exc}\n")
    print(args.out.resolve())


if __name__ == "__main__":
    main()
