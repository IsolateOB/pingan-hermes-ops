import argparse
from decimal import Decimal
from functools import lru_cache
import json
import math
from pathlib import Path
import re

from PIL import Image, ImageDraw, ImageFont


PAPER, WHITE, INK = "#F5F4EE", "#FFFEFA", "#193B33"
BODY, MUTED, LINE = "#2D4841", "#51655D", "#D4DED2"
GOLD = "#B18851"
MARGIN = 56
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

    def save(self, height, output):
        size = self.xy(self.width, height)
        image = Image.new("RGB", size, PAPER)
        draw = ImageDraw.Draw(image)
        for method, args, kwargs in self.commands:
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


def draw_header(c, spec, right):
    eyebrow = spec.get("eyebrow", "")
    subtitle = spec.get("subtitle", "")
    title_x = MARGIN
    eyebrow_lines = c.wrap(eyebrow, right - MARGIN - 193, 23) if eyebrow else []
    title_y = 67 + 29 * len(eyebrow_lines) if eyebrow else 56
    title_lines = c.wrap(spec["title"], right - title_x - 150, 58, "title")
    subtitle_y = title_y + 74 * len(title_lines) + 16
    subtitle_lines = c.wrap(subtitle, right - title_x, 24) if subtitle else []
    header_end = subtitle_y + 32 * len(subtitle_lines) + 33
    metrics = spec.get("highlights", [])
    if len(metrics) > 3:
        raise ValueError("Provide at most three key metrics")
    dark_end = header_end + 63 if metrics else header_end
    c.box((0, 0, c.width, dark_end), "#15382F")
    for index in range(6):
        shift = index * 20
        bounds = c.xy(right - 215 - shift, -38 - shift, right + 180 + shift, 350 + shift)
        c.commands.append(("arc", (bounds, 106, 267),
                           {"fill": "#48674F", "width": c.scale}))
    sun = c.xy(right - 134, 99, right - 54, 179)
    c.commands.append(("ellipse", (sun,), {"fill": "#D4AE6D"}))
    c.box((0, dark_end, c.width, dark_end + 200), PAPER)
    if eyebrow:
        c.line((MARGIN, 57, MARGIN + 34, 57), "#D4AE6D")
        c.lines(MARGIN + 50, 44, eyebrow_lines, 23, 29, color="#E1DAC7")
    c.lines(title_x, title_y, title_lines, 58, 74, color="#FFFCED", role="title")
    c.lines(title_x, subtitle_y, subtitle_lines, 24, 32, color="#D7E4D6")

    if not metrics:
        return header_end + 38
    width = (right - MARGIN) / len(metrics)
    prepared = []
    for metric in metrics:
        title = c.wrap(metric["label"], width - 46, 19, "bold")
        detail = c.wrap(metric["detail"], width - 46, 17) if metric.get("detail") else []
        value = display(metric["value"])
        unit = metric.get("unit", "")
        unit_width = c.width_of(unit, 18) + 9 if unit else 0
        value_size = 43 if c.width_of(value, 43, "bold") + unit_width <= width - 46 else 35
        if c.width_of(value, value_size, "bold") + unit_width > width - 46:
            raise ValueError(f"Key metric too wide: {value!r} {unit}")
        prepared.append((title, value, unit, detail, value_size))
    title_height = 24 * max(len(item[0]) for item in prepared)
    detail_height = 23 * max(len(item[3]) for item in prepared)
    card_bottom = header_end + 2 * 19 + title_height + 48 + detail_height
    c.box((MARGIN + 1, header_end + 7, right + 1, card_bottom + 7), "#DCE3D8", 22)
    c.box((MARGIN, header_end, right, card_bottom), WHITE, 22, "#E4E7DA")
    for index, (title, value, unit, detail, value_size) in enumerate(prepared):
        left = MARGIN + width * index
        if index:
            c.line((left, header_end + 20, left, card_bottom - 20))
        x = left + 23
        value_y = header_end + 19 + title_height + 3
        c.lines(x, header_end + 19, title, 19, 24, color=MUTED, role="bold")
        c.text(x, value_y, value, value_size, INK, "bold")
        if unit:
            c.text(x + c.width_of(value, value_size, "bold") + 9, value_y + value_size - 18, unit, 18, INK)
        c.lines(x, value_y + 48, detail, 17, 23, color=MUTED)
    return card_bottom + 42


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


def draw_table(c, spec, right, y):
    keys, positions = table_columns(spec, right - MARGIN)
    unit = spec.get("unit", "")
    unit_space = c.width_of(unit, 17) + 25 if unit else 0
    title = c.wrap(spec["title"], right - MARGIN - unit_space, 35, "title")
    c.lines(MARGIN, y, title, 35, 45, color=INK, role="title")
    if unit:
        c.text(right, y + 14, unit, 17, MUTED, align="right")
    y += len(title) * 45 + 14

    labels = [c.wrap(col["label"], end - start - 32, 21, "bold") for col, start, end, _ in positions]
    header_height = max(55, max(len(lines) for lines in labels) * 27 + 20)
    c.box((MARGIN, y, right, y + header_height + 8), INK, 13)
    for (_, start, end, align), lines in zip(positions, labels):
        x = start + 16 if align == "left" else end - 16
        c.lines(x, y + (header_height - len(lines) * 27) // 2, lines, 21, 27,
                color=WHITE, role="bold", align=align)
    y += header_height
    if not spec["rows"]:
        raise ValueError("The table needs at least one row")
    for index, row in enumerate(spec["rows"]):
        if set(row) != set(keys):
            raise ValueError(f"Row {index + 1} fields differ from the table columns")
        prepared = []
        for col, start, end, align in positions:
            cell = row[col["key"]]
            detail = cell.get("detail", "") if isinstance(cell, dict) else ""
            value = display(cell["value"] if isinstance(cell, dict) else cell)
            cell_width = end - start - 32
            role = "bold" if col.get("accent") else "regular"
            lines = c.wrap(value, cell_width, 22, role)
            detail_lines = c.wrap(detail, cell_width + 8, 16) if detail else []
            height = len(lines) * 27 + len(detail_lines) * 21
            prepared.append((lines, detail_lines, height, role))
        row_height = max(40, max(cell[2] for cell in prepared) + 14)
        has_detail = any(cell[1] for cell in prepared)
        base, emphasis = ("#F7EEDB", "#EEE7CC") if has_detail else (
            (WHITE, "#EAF2EA") if index % 2 else ("#F0F4ED", "#E1ECE0"))
        c.box((MARGIN, y, right, y + row_height), base)
        for (col, start, end, align), (lines, details, height, role) in zip(positions, prepared):
            if col.get("accent"):
                c.box((start, y, end, y + row_height), emphasis)
            x = start + 16 if align == "left" else end - 16
            top = y + (row_height - height) // 2
            if lines == ["—"] and not details:
                top += 8
            c.lines(x, top, lines, 22, 27, color=INK, role=role, align=align)
            c.lines(x, top + len(lines) * 27, details, 16, 21, color=MUTED, align=align)
        y += row_height
    c.line((MARGIN, y, right, y))
    return y + 28


def draw_sections(c, sections, right, y):
    for section in sections:
        c.line((MARGIN, y, right, y))
        y += 25
        badge = section.get("badge", "")
        badge_width = c.width_of(badge, 18, "bold") + 36 if badge else 0
        title = c.wrap(section["title"], right - MARGIN - badge_width - 22, 33, "title")
        c.lines(MARGIN, y, title, 33, 43, color=INK, role="title")
        if badge:
            c.box((right - badge_width, y, right, y + 40), "#EBE6D5", 19)
            c.text(right - 18, y + 10, badge, 18, "#655236", "bold", align="right")
        y += len(title) * 43 + 12
        for paragraph in section.get("paragraphs", []):
            lines = c.wrap(paragraph, right - MARGIN, 19)
            c.lines(MARGIN, y, lines, 19, 27)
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
                c.box((x, y, x + width, y + height), "#E9EFE5", 16, "#DCE6DA")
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
            c.lines(MARGIN, y, lines, 17, 24, color=MUTED)
            y += len(lines) * 24 + 7
        y = draw_sections(c, spec.get("sections", []), right, y)
        c.save(y + 20, args.out)
    except (TypeError, ValueError, KeyError, OSError) as exc:
        parser.exit(1, f"Render error: {exc}\n")
    print(args.out.resolve())


if __name__ == "__main__":
    main()
