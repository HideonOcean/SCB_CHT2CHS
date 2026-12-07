#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
导出原版 GFX 字体的逐字符参数
==============================

读取 `package/font/` 下的原始字体（Scaleform tag 1005 DefineCompactedFont），
把每个码位的度量写成 CSV/JSON，并按字符类别汇总到 Markdown。

原版字体：

  fonts_cht.gfx    DFPHeiMediumB5                          （繁体中文/全角）
  fonts_int.gfx    BanqueGothiqueRR BoldExtCond
                   BanqueGothiqueRR MedExtCond
                   Tango Charlie HUD XBOX Bold
  gfxfontlib.gfx   Tango Charlie HUD XBOX Regular
                   Courier New
                   BanqueGothiqueRR MedExtCond
                   Octin College Free
                   BanqueGothiqueRR BoldExtCond

每个字形输出：

  code / char / category
  advance
  xmin / ymin / xmax / ymax
  width / height
  left_bearing  = xmin
  right_bearing = advance - xmax
  top           = -ymin   （GFx Y 向下，基线上方为正）
  bottom        = ymax    （基线下方为正）

用法：
    python script\font_metrics_report.py ^
      --out localization\font_metrics

输出：
    original_fonts.csv    所有字体、所有码位的逐行参数
    original_fonts.json   同上，按字体分组
    README.md             字体级 / 类别级汇总
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_font_gfx as bf  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FONTS = (
    ROOT / "package" / "font" / "fonts_cht.gfx",
    ROOT / "package" / "font" / "fonts_int.gfx",
    ROOT / "package" / "font" / "gfxfontlib.gfx",
)
GENERATED_FONTS = (
    ROOT / "temp" / "build" / "fonts_cht_sc.gfx",
)


def category(cp: int) -> str:
    if cp < 0x20:
        return "control"
    if cp == 0x20:
        return "space"
    if 0x21 <= cp <= 0x7E:
        return "ascii"
    if 0xA0 <= cp <= 0xFF:
        return "latin1"
    if cp == 0x200B:
        return "zero-width"
    if 0x2000 <= cp <= 0x206F:
        return "general-punctuation"
    if 0x2070 <= cp <= 0x209F:
        return "super-subscript"
    if 0x20A0 <= cp <= 0x20CF:
        return "currency"
    if 0x2100 <= cp <= 0x214F:
        return "letterlike"
    if 0x2150 <= cp <= 0x218F:
        return "number-forms"
    if 0x2190 <= cp <= 0x21FF:
        return "arrows"
    if 0x2200 <= cp <= 0x22FF:
        return "math"
    if 0x2300 <= cp <= 0x23FF:
        return "technical"
    if 0x2500 <= cp <= 0x257F:
        return "box-drawing"
    if 0x25A0 <= cp <= 0x25FF:
        return "geometric-shapes"
    if 0x2600 <= cp <= 0x26FF:
        return "misc-symbols"
    if 0x2700 <= cp <= 0x27BF:
        return "dingbats"
    if 0x2E80 <= cp <= 0x2EFF:
        return "cjk-radicals"
    if 0x3000 <= cp <= 0x303F:
        return "cjk-punctuation"
    if 0x3040 <= cp <= 0x30FF:
        return "kana"
    if 0x4E00 <= cp <= 0x9FFF:
        return "cjk-unified"
    if 0xF900 <= cp <= 0xFAFF:
        return "cjk-compat"
    if 0xFE30 <= cp <= 0xFE4F:
        return "cjk-compat-forms"
    if 0xFF00 <= cp <= 0xFFEF:
        return "fullwidth"
    return "other"


def glyph_bbox(data: bytes, info: dict, offset: int) -> tuple[int, int, int, int]:
    p = info["container_start"] + offset
    vals = []
    for _ in range(4):
        v, p = bf.decode_sint15(data, p)
        vals.append(v)
    return vals[0], vals[1], vals[2], vals[3]


def collect_font(path: Path) -> list[dict]:
    data = path.read_bytes()
    tags = bf.parse_gfx_tags(data)
    fonts = []
    for tag in tags:
        if tag["code"] != 1005:
            continue
        info = bf.parse_compacted(data, tag["body_start"], tag["length"])
        rows = []
        for code, advance, offset in info["entries"]:
            xmin, ymin, xmax, ymax = glyph_bbox(data, info, offset)
            # 空轮廓（空格/零宽/控制码）在编码时写成 16383/-16383 哨兵值，
            # 统计 bbox 时要排除，否则中位数会被拉飞。
            has_outline = not (xmin == 16383 and ymin == 16383
                               and xmax == -16383 and ymax == -16383)
            rows.append({
                "font": info["name"],
                "container": path.name,
                "code": code,
                "code_hex": f"U+{code:04X}",
                "char": chr(code) if 0 < code <= 0x10FFFF else "",
                "category": category(code),
                "has_outline": int(has_outline),
                "advance": advance,
                "xmin": xmin,
                "ymin": ymin,
                "xmax": xmax,
                "ymax": ymax,
                "width": xmax - xmin,
                "height": ymax - ymin,
                "left_bearing": xmin,
                "right_bearing": advance - xmax,
                "top": -ymin,
                "bottom": ymax,
            })
        fonts.append({
            "container": path.name,
            "name": info["name"],
            "flags": info["flags"],
            "nominal": info["nominal"],
            "ascent": info["ascent"],
            "descent": info["descent"],
            "leading": info["leading"],
            "glyph_count": info["num_glyphs"],
            "glyph_bytes": info["total"],
            "header_size": info["header_size"],
            "rows": rows,
        })
    return fonts


def med(values: list[int]) -> float:
    return round(statistics.median(values), 2) if values else 0.0


def summarize_font(font: dict) -> dict:
    rows = font["rows"]
    by_cat: dict[str, list[dict]] = {}
    for r in rows:
        by_cat.setdefault(r["category"], []).append(r)
    cats = []
    for name, items in sorted(by_cat.items(), key=lambda kv: -len(kv[1])):
        ink = [x for x in items if x["has_outline"]]
        cats.append({
            "category": name,
            "count": len(items),
            "outline_count": len(ink),
            "advance_min": min(x["advance"] for x in items),
            "advance_median": med([x["advance"] for x in items]),
            "advance_max": max(x["advance"] for x in items),
            "xmin_median": med([x["xmin"] for x in ink]),
            "ymin_median": med([x["ymin"] for x in ink]),
            "xmax_median": med([x["xmax"] for x in ink]),
            "ymax_median": med([x["ymax"] for x in ink]),
            "width_median": med([x["width"] for x in ink]),
            "height_median": med([x["height"] for x in ink]),
            "top_median": med([x["top"] for x in ink]),
            "bottom_median": med([x["bottom"] for x in ink]),
        })
    return {
        "container": font["container"],
        "name": font["name"],
        "flags": font["flags"],
        "nominal": font["nominal"],
        "ascent": font["ascent"],
        "descent": font["descent"],
        "leading": font["leading"],
        "glyph_count": font["glyph_count"],
        "glyph_bytes": font["glyph_bytes"],
        "categories": cats,
    }


def write_markdown(fonts: list[dict], path: Path) -> None:
    lines = [
        "# 原版 SCBL GFX 字体参数（逐字符）",
        "",
        "由 `script/font_metrics_report.py` 从 `package/font/` 的原始 tag 1005 生成。",
        "",
        "坐标约定：GFx 字形 **Y 向下**，基线为 0。",
        "",
        "- `top = -ymin`：基线上方高度（正数）；",
        "- `bottom = ymax`：基线下方深度（正数）；",
        "- `left_bearing = xmin`，`right_bearing = advance - xmax`；",
        "- `advance` 是字距步进，不是墨迹宽度。",
        "",
        "逐字符完整数据见 `original_fonts.csv` / `original_fonts.json`。",
        "",
    ]
    for font in fonts:
        s = summarize_font(font)
        lines += [
            f"## {s['name']}",
            "",
            f"- 容器：`{s['container']}`",
            f"- flags：`0x{s['flags']:04X}`，nominal：{s['nominal']}",
            f"- ascent / descent / leading：{s['ascent']} / {s['descent']} / {s['leading']}",
            f"- 字形数：{s['glyph_count']}，字形数据：{s['glyph_bytes']} B",
            "",
            "| 类别 | 数量 | 有轮廓 | advance min/中位/max | xmin中位 | ymin中位 | xmax中位 | ymax中位 | 宽中位 | 高中位 | top中位 | bottom中位 |",
            "| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for c in s["categories"]:
            lines.append(
                f"| {c['category']} | {c['count']} | {c['outline_count']} | "
                f"{c['advance_min']} / {c['advance_median']} / {c['advance_max']} | "
                f"{c['xmin_median']} | {c['ymin_median']} | {c['xmax_median']} | "
                f"{c['ymax_median']} | {c['width_median']} | {c['height_median']} | "
                f"{c['top_median']} | {c['bottom_median']} |"
            )
        lines.append("")
        # 常用字符明细
        show = [0x20, 0x21, 0x30, 0x31, 0x32, 0x39, 0x41, 0x48, 0x4D, 0x53,
                0x61, 0x67, 0x69, 0x6C, 0x2E, 0x2C, 0x3A, 0x2D, 0x25, 0x2B]
        by_code = {r["code"]: r for r in font["rows"]}
        picks = [by_code[c] for c in show if c in by_code]
        if picks:
            lines += [
                "常用 ASCII 明细：",
                "",
                "| 字符 | 码位 | advance | xmin | ymin | xmax | ymax | 宽 | 高 | top | bottom |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
            for r in picks:
                ch = r["char"] if r["char"].strip() else "space"
                if r["has_outline"]:
                    lines.append(
                        f"| `{ch}` | {r['code_hex']} | {r['advance']} | {r['xmin']} | "
                        f"{r['ymin']} | {r['xmax']} | {r['ymax']} | {r['width']} | "
                        f"{r['height']} | {r['top']} | {r['bottom']} |"
                    )
                else:
                    lines.append(
                        f"| `{ch}` | {r['code_hex']} | {r['advance']} | — | — | — | — | — | — | — | — |"
                    )
            lines.append("")
        special = [r for r in font["rows"]
                   if r["category"] not in ("ascii", "cjk-unified")]
        if special:
            lines += [
                "其他字符 / 符号明细（非 ASCII、非 CJK 统一表意）：",
                "",
                "| 码位 | 字符 | 类别 | advance | xmin | ymin | xmax | ymax | 宽 | 高 |",
                "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
            for r in sorted(special, key=lambda x: x["code"]):
                ch = r["char"] if r["char"].strip() else (
                    "space" if r["code"] == 0x20 else "—")
                if not r["has_outline"]:
                    lines.append(
                        f"| {r['code_hex']} | `{ch}` | {r['category']} | "
                        f"{r['advance']} | — | — | — | — | — | — |"
                    )
                else:
                    lines.append(
                        f"| {r['code_hex']} | `{ch}` | {r['category']} | "
                        f"{r['advance']} | {r['xmin']} | {r['ymin']} | "
                        f"{r['xmax']} | {r['ymax']} | {r['width']} | {r['height']} |"
                    )
            lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def write_comparison(original: list[dict], generated: list[dict], path: Path) -> None:
    """原版 vs 当前生成字体的中位参数（找排版偏移用）。"""
    gen_by_name: dict[str, dict] = {}
    for font in generated:
        gen_by_name.setdefault(font["name"], font)
    metrics = ("advance", "xmin", "ymin", "xmax", "ymax", "width", "height")
    lines = [
        "",
        "---",
        "",
        "## 当前生成字体 vs 原版（同码位中位数）",
        "",
        "只统计原版和生成字体都有的码位，且排除空轮廓。",
        "GFx Y 向下：`ymin` 越小表示字形越靠上，`ymax` 越大表示越靠下。",
        "若 `ymin`/`ymax` 的差值同时为正，说明当前字形整体比原版偏下；"
        "两者差值相反则说明高度被拉伸或压缩。",
        "",
        "| 字体 | 类别 | 指标 | 原版 | 当前 | 差值 |",
        "| --- | --- | --- | ---: | ---: | ---: |",
    ]
    for ofont in original:
        gfont = gen_by_name.get(ofont["name"])
        if not gfont:
            continue
        orows = {r["code"]: r for r in ofont["rows"] if r["has_outline"]}
        grows = {r["code"]: r for r in gfont["rows"] if r["has_outline"]}
        common = [c for c in orows if c in grows]
        groups = {
            "CJK": [c for c in common if 0x4E00 <= c <= 0x9FFF],
            "ASCII": [c for c in common if 0x21 <= c <= 0x7E],
        }
        for label, codes in groups.items():
            if not codes:
                continue
            for metric in metrics:
                a = med([orows[c][metric] for c in codes])
                b = med([grows[c][metric] for c in codes])
                lines.append(
                    f"| {ofont['name']} | {label} | {metric} | {a} | {b} | "
                    f"{round(b - a, 1)} |"
                )
    lines.append("")
    with path.open("a", encoding="utf-8") as f:
        f.write("\n".join(lines))


def main():
    ap = argparse.ArgumentParser(description="导出原版 GFX 字体逐字符参数")
    ap.add_argument("--out", default=str(ROOT / "localization" / "font_metrics"))
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    fonts = []
    for path in DEFAULT_FONTS:
        if not path.exists():
            print(f"跳过不存在的字体: {path}")
            continue
        fonts.extend(collect_font(path))

    rows = [r for f in fonts for r in f["rows"]]
    fieldnames = [
        "font", "container", "code", "code_hex", "char", "category", "has_outline", "advance",
        "xmin", "ymin", "xmax", "ymax", "width", "height",
        "left_bearing", "right_bearing", "top", "bottom",
    ]
    with (out / "original_fonts.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    payload = {
        "coordinate_system": "GFx Y-down, baseline=0, top=-ymin, bottom=ymax",
        "fonts": [
            {k: v for k, v in f.items() if k != "rows"} | {"rows": f["rows"]}
            for f in fonts
        ],
    }
    (out / "original_fonts.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    write_markdown(fonts, out / "README.md")
    generated = []
    for p in GENERATED_FONTS:
        if p.exists():
            generated.extend(collect_font(p))
    if generated:
        write_comparison(fonts, generated, out / "README.md")

    print(f"输出目录: {out}")
    print(f"字体数: {len(fonts)}，码位总数: {len(rows)}")
    for f in fonts:
        print(f"  {f['name']}: {f['glyph_count']} 码位, nominal={f['nominal']}, "
              f"asc/desc/lead={f['ascent']}/{f['descent']}/{f['leading']}")


if __name__ == "__main__":
    main()
