#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
检查思源黑体 SC 对原版 GFX 字体码位的覆盖率
============================================

用法：
    python script\check_font_coverage.py ^
      --font localization\SourceHanSansSC-VF.ttf ^
      --template package\font\fonts_cht.gfx ^
      --template package\font\fonts_int.gfx ^
      --template package\font\gfxfontlib.gfx ^
      --report temp\build\font_coverage_report.json

支持一个 GFX 内含多个 tag 1005（如 gfxfontlib.gfx 的 5 套字体）。
"""

from __future__ import annotations

import argparse
import json
import sys
import unicodedata
from pathlib import Path

from fontTools.ttLib import TTFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_font_gfx as bf


def template_fonts(path: Path):
    data = path.read_bytes()
    for tag in bf.parse_gfx_tags(data):
        if tag["code"] != bf.TAG_DEFINE_COMPACTED_FONT:
            continue
        info = bf.parse_compacted(data, tag["body_start"], tag["length"])
        yield [e[0] for e in info["entries"]], info["name"], info["num_glyphs"]


def describe(cp: int) -> str:
    try:
        name = unicodedata.name(chr(cp))
    except ValueError:
        name = "?"
    return f"U+{cp:04X} {chr(cp)!r} {name}"


def main():
    ap = argparse.ArgumentParser(description="思源字体覆盖率检查")
    ap.add_argument("--font", required=True)
    ap.add_argument("--template", action="append", required=True)
    ap.add_argument("--report", default="")
    args = ap.parse_args()

    cmap = TTFont(args.font).getBestCmap() or {}
    print(f"思源字体: {args.font}")
    print(f"cmap 码位数: {len(cmap)}\n")

    report = {"font": str(Path(args.font).resolve()), "cmap_size": len(cmap), "templates": []}
    for t in args.template:
        path = Path(t)
        for codes, name, glyphs in template_fonts(path):
            unique = sorted(set(codes))
            # U+0000 由生成器特殊处理（空字形、advance 0），不算缺字。
            missing = [c for c in unique if c not in cmap and c != 0]
            fallback = [c for c in missing if bf.fallback_codepoint(c, cmap) in cmap]
            residual = [c for c in missing if bf.fallback_codepoint(c, cmap) not in cmap]
            entry = {
                "template": str(path.resolve()),
                "font_name": name,
                "glyph_count": glyphs,
                "codes": len(unique),
                "source_han_covered": len(unique) - len(missing) - (1 if 0 in unique else 0),
                "missing_from_source_han": len(missing),
                "fallback_covered": len(fallback),
                "residual_missing": len(residual),
                "missing": [
                    {
                        "code": f"U+{c:04X}",
                        "char": chr(c),
                        "name": unicodedata.name(chr(c), "?"),
                        "fallback": f"U+{bf.fallback_codepoint(c, cmap):04X}",
                    }
                    for c in missing
                ],
            }
            report["templates"].append(entry)
            print(f"== {path.name}  ({name}, {glyphs} 字形, {len(unique)} 码位)")
            print(f"   思源直接覆盖: {entry['source_han_covered']}/{len(unique)} "
                  f"({entry['source_han_covered'] / len(unique) * 100:.2f}%)")
            print(f"   思源缺字    : {len(missing)}（fallback {len(fallback)}，剩余 {len(residual)}）")
            if missing:
                print("   缺字明细:")
                for c in missing:
                    print(f"     {describe(c)} -> U+{bf.fallback_codepoint(c, cmap):04X}")
            print()

    if args.report:
        out = Path(args.report)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"报告: {out}")


if __name__ == "__main__":
    main()
