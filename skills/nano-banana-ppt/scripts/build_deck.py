#!/usr/bin/env python3
"""Assemble a 16:9 PowerPoint (.pptx) deck from a JSON specification."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

SLIDE_W = Inches(13.333)
SLIDE_H = Inches(7.5)
DEFAULT_FONT = "WenQuanYi Zen Hei"


def _rgb(hex_str: str | None, fallback: str = "1E293B") -> RGBColor:
    raw = (hex_str or fallback).strip().lstrip("#")
    if len(raw) != 6:
        raw = fallback
    return RGBColor(int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16))


def _set_run_font(run, *, font_name: str, font_size: float, color: str, bold: bool = False) -> None:
    run.font.name = font_name
    run.font.size = Pt(font_size)
    run.font.color.rgb = _rgb(color)
    run.font.bold = bold


def _add_textbox(slide, spec: dict) -> None:
    x = Inches(float(spec.get("x", 0.8)))
    y = Inches(float(spec.get("y", 0.8)))
    w = Inches(float(spec.get("w", 11.7)))
    h = Inches(float(spec.get("h", 1.2)))
    box = slide.shapes.add_textbox(x, y, w, h)
    if spec.get("bg_color"):
        box.fill.solid()
        box.fill.fore_color.rgb = _rgb(spec["bg_color"])

    tf = box.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE if spec.get("valign") == "middle" else MSO_ANCHOR.TOP

    font_name = spec.get("font") or DEFAULT_FONT
    font_size = float(spec.get("font_size", 18))
    color = spec.get("color") or "1E293B"
    bold = bool(spec.get("bold", False))
    align = {"center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT}.get(spec.get("align", "left"), PP_ALIGN.LEFT)

    bullets = spec.get("bullets")
    if isinstance(bullets, list) and bullets:
        for idx, item in enumerate(bullets):
            p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
            p.alignment = align
            p.space_after = Pt(6)
            if isinstance(item, dict):
                txt = str(item.get("text", ""))
                prefix = "" if item.get("no_bullet") else "• "
                run = p.add_run()
                run.text = prefix + txt
                _set_run_font(
                    run,
                    font_name=item.get("font") or font_name,
                    font_size=float(item.get("font_size", font_size)),
                    color=item.get("color") or color,
                    bold=bool(item.get("bold", bold)),
                )
            else:
                run = p.add_run()
                run.text = "• " + str(item)
                _set_run_font(run, font_name=font_name, font_size=font_size, color=color, bold=bold)
    else:
        lines = str(spec.get("text", "")).splitlines() or [""]
        for idx, line in enumerate(lines):
            p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
            p.alignment = align
            run = p.add_run()
            run.text = line
            _set_run_font(run, font_name=font_name, font_size=font_size, color=color, bold=bold)


def _add_table(slide, spec: dict) -> None:
    rows = spec.get("rows") or []
    if not rows:
        return
    n_rows = len(rows)
    n_cols = max(len(r) for r in rows)
    x = Inches(float(spec.get("x", 0.8)))
    y = Inches(float(spec.get("y", 1.8)))
    w = Inches(float(spec.get("w", 11.7)))
    h = Inches(float(spec.get("h", 4.5)))

    table_shape = slide.shapes.add_table(n_rows, n_cols, x, y, w, h)
    table = table_shape.table

    col_widths = spec.get("col_widths")
    if isinstance(col_widths, list) and len(col_widths) == n_cols:
        total = sum(float(v) for v in col_widths) or 1.0
        for ci, cw in enumerate(col_widths):
            table.columns[ci].width = int(w * (float(cw) / total))

    font_name = spec.get("font") or DEFAULT_FONT
    font_size = float(spec.get("font_size", 14))
    header_bg = spec.get("header_bg") or "0F223D"
    header_color = spec.get("header_color") or "FFFFFF"
    even_bg = spec.get("even_bg") or "F8FAFC"
    odd_bg = spec.get("odd_bg") or "FFFFFF"
    body_color = spec.get("body_color") or "1E293B"

    for ri, row in enumerate(rows):
        for ci in range(n_cols):
            val = "" if ci >= len(row) else str(row[ci])
            cell = table.cell(ri, ci)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.fill.solid()
            is_header = ri == 0 and spec.get("header", True)
            cell.fill.fore_color.rgb = _rgb(header_bg if is_header else (even_bg if ri % 2 == 1 else odd_bg))

            tf = cell.text_frame
            tf.word_wrap = True
            p = tf.paragraphs[0]
            p.alignment = PP_ALIGN.CENTER if is_header else PP_ALIGN.LEFT
            run = p.add_run()
            run.text = val
            _set_run_font(
                run,
                font_name=font_name,
                font_size=font_size,
                color=header_color if is_header else body_color,
                bold=is_header,
            )


def _add_notes(slide, notes_text: str | None) -> None:
    if not notes_text:
        return
    slide.notes_slide.notes_text_frame.text = str(notes_text)


def build_deck(spec: dict, out_path: Path) -> int:
    prs = Presentation()
    prs.slide_width = SLIDE_W
    prs.slide_height = SLIDE_H
    blank_layout = prs.slide_layouts[6]

    slides = spec.get("slides") or []
    for item in slides:
        slide = prs.slides.add_slide(blank_layout)
        stype = item.get("type", "hybrid")

        if stype == "full_image":
            img_path = Path(item["image"])
            if not img_path.is_file():
                raise FileNotFoundError(f"Slide image not found: {img_path}")
            slide.shapes.add_picture(str(img_path), 0, 0, SLIDE_W, SLIDE_H)
            _add_notes(slide, item.get("notes"))
            continue

        bg_img = item.get("background_image")
        if bg_img:
            bg_path = Path(bg_img)
            if not bg_path.is_file():
                raise FileNotFoundError(f"Background image not found: {bg_path}")
            slide.shapes.add_picture(str(bg_path), 0, 0, SLIDE_W, SLIDE_H)
        elif item.get("background_color"):
            fill = slide.background.fill
            fill.solid()
            fill.fore_color.rgb = _rgb(item["background_color"])

        if item.get("header_bar_color"):
            bar = slide.shapes.add_shape(1, 0, 0, SLIDE_W, Inches(float(item.get("header_bar_h", 1.15))))
            bar.fill.solid()
            bar.fill.fore_color.rgb = _rgb(item["header_bar_color"])
            bar.line.fill.background()

        if item.get("title"):
            title_spec = item["title"] if isinstance(item["title"], dict) else {
                "text": str(item["title"]),
                "x": 0.7,
                "y": 0.22,
                "w": 11.9,
                "h": 0.75,
                "font_size": 28,
                "bold": True,
                "color": "FFFFFF" if item.get("header_bar_color") else "0F223D",
            }
            _add_textbox(slide, title_spec)

        if item.get("subtitle"):
            sub_spec = item["subtitle"] if isinstance(item["subtitle"], dict) else {
                "text": str(item["subtitle"]),
                "x": 0.7,
                "y": 1.15,
                "w": 11.9,
                "h": 0.45,
                "font_size": 15,
                "color": "475569",
            }
            _add_textbox(slide, sub_spec)

        for img_spec in item.get("images") or []:
            ip = Path(img_spec["path"])
            if not ip.is_file():
                raise FileNotFoundError(f"Overlay image not found: {ip}")
            slide.shapes.add_picture(
                str(ip),
                Inches(float(img_spec.get("x", 0.8))),
                Inches(float(img_spec.get("y", 1.8))),
                Inches(float(img_spec.get("w", 5.5))),
                Inches(float(img_spec.get("h", 4.5))),
            )

        for tb_spec in item.get("textboxes") or []:
            _add_textbox(slide, tb_spec)

        for tbl_spec in item.get("tables") or []:
            _add_table(slide, tbl_spec)

        _add_notes(slide, item.get("notes"))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(out_path.parent), prefix=".deck.", suffix=".pptx")
    os.close(fd)
    try:
        prs.save(tmp_name)
        os.replace(tmp_name, out_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise

    return len(slides)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build 16:9 PPTX from JSON spec.")
    parser.add_argument("spec_json", help="Path to deck JSON specification.")
    parser.add_argument("out_pptx", help="Output .pptx file path.")
    args = parser.parse_args()

    spec = json.loads(Path(args.spec_json).read_text(encoding="utf-8"))
    out_path = Path(args.out_pptx)
    count = build_deck(spec, out_path)
    print(json.dumps({"ok": True, "path": str(out_path), "slides": count}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
