import argparse
from decimal import Decimal
from functools import lru_cache
import json
import math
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
    r"[A-Za-z0-9][A-Za-z0-9.,%/+–-]*(?:[ \t]?(?:万元|元|积分|个月|岁|天|周|次|年))?[）。、，；：？！]?"
    r"|[^\s][）。、，；：？！]*|[ \t]+"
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


class Canvas:
    def __init__(self, width, scale, regular, bold, title):
        self.width = width
        self.scale = scale
        self.faces = {"regular": regular, "bold": bold or regular, "title": title or bold or regular}
        self.commands = []

    @lru_cache(maxsize=None)
    def font(self, size, role):
        face = ImageFont.truetype(str(self.faces[role]), size * self.scale)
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
        anchor = "rt" if align == "right" else "lt"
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


def draw_sections(c, sections, right, y):
    for section in sections:
        c.line((MARGIN, y, right, y), DARK_LINE)
        y += 25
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

        cards = section.get("cards", [])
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
    parser.add_argument("input", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--width", type=int, default=1120)
    parser.add_argument("--scale", type=int, choices=(1, 2, 3), default=2)
    parser.add_argument("--font")
    parser.add_argument("--bold-font")
    parser.add_argument("--title-font")
    args = parser.parse_args()
    if args.width < 720 or args.out.suffix.lower() != ".png":
        parser.error("Set --width to at least 720 and use a .png output path")
    windows = Path("C:/Windows/Fonts")
    try:
        regular = font_path(args.font, [windows / "NotoSansSC-VF.ttf", windows / "msyh.ttc",
                                      "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"],
                            required=True)
        bold = font_path(args.bold_font, [regular] if args.font else [
            windows / "NotoSansSC-VF.ttf", windows / "msyhbd.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        ])
        title = font_path(args.title_font, [bold or regular] if args.font else [
            windows / "NotoSerifSC-VF.ttf", "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc",
        ])
        spec = json.loads(args.input.read_text(encoding="utf-8-sig"), parse_float=Decimal)
        c = Canvas(args.width, args.scale, regular, bold, title)
        right = c.width - MARGIN
        y = draw_header(c, spec, right)
        y = draw_table(c, spec["table"], right, y)
        for note in spec.get("notes", []):
            lines = c.wrap(note, right - MARGIN, 17)
            c.lines(MARGIN, y, lines, 17, 24, color="#C3D4CB")
            y += len(lines) * 24 + 7
        y = draw_sections(c, spec.get("sections", []), right, y)
        c.save(y + 24, args.out)
    except (TypeError, ValueError, KeyError, OSError) as exc:
        parser.exit(1, f"Render error: {exc}\n")
    print(args.out.resolve())


if __name__ == "__main__":
    main()
