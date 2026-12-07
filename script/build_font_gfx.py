#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SCBL 简体 GFX 字体生成器（思源黑体 -> Scaleform DefineCompactedFont）
=====================================================================

背景
----
黑名单的中文字体 `Flash\gfx\fonts_cht.gfx` 是 Scaleform GFx 的
`Tag_DefineCompactedFont`（tag 1005，矢量紧凑字体）：
    name\0 + flags u16 + nominalSize u16 + ascent/descent/leading i16
    + numGlyphs u32 + totalGlyphBytes u32
    + 字形数据（SInt15 边界 + UInt15 轮廓数 + 轮廓/边）
    + 字形信息表（code u16 / advance i16 / globalOffset u32）
    + kerning 数量（UInt30）+ kerning 对

本脚本用 fontTools 从思源黑体（Source Han Sans SC VF）取字形轮廓，
按 Scaleform 的 `FontCompactor` / `PathDataEncoder` 规则重新编码，
替换 `fonts_cht.gfx` 中的 tag 1005，生成一个覆盖简体文本的新字体。

两个容易踩的坐标系/度量问题：
  * GFx 字形是 **Y 向下**，fontTools `glyf` 是 Y 向上 → 写点时 `y = -y`；
  * 原字体 CJK advance = 191（nominal=256），按 nominal 缩放会宽 34%
    → 用原字体每个码位的 advance 作目标宽度。

为什么可行
----------
Autodesk Scaleform GFx SDK 自带：
  * `Src/GFx/GFx_FontCompactor.cpp`：紧凑字体的写入器；
  * `Src/GFx/GFx_PathDataStorage.h`：边/轮廓的精确编码；
  * `Src/GFx/GFx_FontResource.cpp`：运行时读取器；
  * `Bin/GFXExport*/gfxexport.exe`：SWF -> GFX（`-compact`）。
思源黑体是 TrueType `glyf`（二次曲线），与 FontCompactor 的 QuadTo 兼容；
实例化到静态字重后即可直接提取。

用法
----
    # 1) 生成新的 fonts_cht.gfx（不安装）
    python script/build_font_gfx.py build ^
      --font localization\SourceHanSansSC-VF.ttf ^
      --template package\font\fonts_cht.gfx ^
      --text-dir temp\build\loc_cht_files\Localization ^
      --out temp\build\fonts_cht_sc.gfx ^
      --weight 400 ^
      --report temp\build\fonts_cht_sc.report.json

    # 2) 校验生成的 GFX
    python script/build_font_gfx.py verify --gfx temp\build\fonts_cht_sc.gfx

    # 3) 重建 fonts_int.gfx / gfxfontlib.gfx 里的全部内嵌字体
    python script/build_font_gfx.py build-collection ^
      --font localization\SourceHanSansSC-VF.ttf ^
      --template package\font\gfxfontlib.gfx ^
      --out temp\build\gfxfontlib_sc.gfx --weight 400

字体只以松散文件形式放到 update\Flash\gfx\，不再回写 dynamicwin.umd。

依赖：Python 3.9+、fontTools（pip install fonttools）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import struct
import sys
import unicodedata
from pathlib import Path

try:
    from fontTools.ttLib import TTFont
    from fontTools.varLib.instancer import instantiateVariableFont
    from fontTools.pens.boundsPen import BoundsPen
    from fontTools.pens.recordingPen import RecordingPen
    from fontTools.pens.cu2quPen import Cu2QuPen
except ImportError:  # pragma: no cover
    print("需要 fontTools：pip install fonttools", file=sys.stderr)
    raise

TAG_DEFINE_COMPACTED_FONT = 1005
DEFAULT_FONT_NAME = "DFPHeiMediumB5"
DEFAULT_NOMINAL = 256
DEFAULT_ASCENT = 247
DEFAULT_DESCENT = 72
DEFAULT_LEADING = 63
DEFAULT_FLAGS = 0x6000
EDGE_SIZES = [1, 2, 1, 2, 1, 2, 3, 4, 2, 3, 4, 5, 6, 7, 8, 9]

# 思源黑体 SC 未收录、但原字体里有的少量码位：用可读的近似字形补齐
FALLBACK_CMAP = {
    0x010D: 0x0063,  # č -> c
    0x017C: 0x007A,  # ż -> z
    0x017E: 0x007A,  # ž -> z
    0x200B: 0x0020,  # zero-width space -> space，advance 置 0
    0x000D: 0x0020,  # CR -> space（fonts_int 里有控制码位）
    # fonts_int 里的少量拉丁扩展码位，思源 SC 未收录：用近似字符补齐
    0x0131: 0x0069,  # ı -> i
    0x0160: 0x0053,  # Š -> S
    0x0161: 0x0073,  # š -> s
    0x0178: 0x0059,  # Ÿ -> Y
    0x017D: 0x005A,  # Ž -> Z
    0x02C6: 0x005E,  # ˆ -> ^
    0x02D8: 0x002D,  # ˘ -> -
    0x02DA: 0x006F,  # ˚ -> o
    0x02DB: 0x002C,  # ˛ -> ,
    0x02DC: 0x007E,  # ˜ -> ~
    0x02DD: 0x0022,  # ˝ -> "
    0x2044: 0x002F,  # ⁄ -> /
}


# ---------------------------------------------------------------------------
# 基础编码器（严格照搬 GFx_PathDataStorage.h）
# ---------------------------------------------------------------------------

def u8(v: int) -> int:
    return v & 0xFF


def write_uint15(v: int) -> bytes:
    if v <= 0x7F:
        return bytes([u8(v << 1)])
    return bytes([u8((v << 1) | 1), u8(v >> 7)])


def write_sint15(v: int) -> bytes:
    if -64 <= v <= 63:
        return bytes([u8(v << 1)])
    return bytes([u8((v << 1) | 1), u8(v >> 7)])


def write_uint30(v: int) -> bytes:
    if v <= 0x3F:
        return bytes([u8(v << 2)])
    if v <= 0x3FFF:
        return bytes([u8((v << 2) | 1), u8(v >> 6)])
    if v <= 0x3FFFFF:
        return bytes([u8((v << 2) | 2), u8(v >> 6), u8(v >> 14)])
    return bytes([u8((v << 2) | 3), u8(v >> 6), u8(v >> 14), u8(v >> 22)])


def write_hline(x: int) -> bytes:
    # Edge_H12=0, Edge_H20=1
    if -2048 <= x <= 2047:
        return bytes([u8(x << 4), u8(x >> 4)])
    return bytes([u8((x << 4) | 1), u8(x >> 4), u8(x >> 12)])


def write_vline(y: int) -> bytes:
    # Edge_V12=2, Edge_V20=3
    if -2048 <= y <= 2047:
        return bytes([u8((y << 4) | 2), u8(y >> 4)])
    return bytes([u8((y << 4) | 3), u8(y >> 4), u8(y >> 12)])


def write_line(x: int, y: int) -> bytes:
    # Edge_L6=4, L10=5, L14=6, L18=7
    if -32 <= x <= 31 and -32 <= y <= 31:
        return bytes([u8((x << 4) | 4), u8(((x >> 4) & 3) | (y << 2))])
    if -512 <= x <= 511 and -512 <= y <= 511:
        return bytes([
            u8((x << 4) | 5),
            u8(((x >> 4) & 0x3F) | (y << 6)),
            u8(y >> 2),
        ])
    if -8192 <= x <= 8191 and -8192 <= y <= 8191:
        return bytes([
            u8((x << 4) | 6),
            u8(x >> 4),
            u8(((x >> 12) & 3) | (y << 2)),
            u8(y >> 6),
        ])
    return bytes([
        u8((x << 4) | 7),
        u8(x >> 4),
        u8(((x >> 12) & 0x3F) | (y << 6)),
        u8(y >> 2),
        u8(y >> 10),
    ])


def write_quad(cx: int, cy: int, ax: int, ay: int) -> bytes:
    # Edge_C5=8 ... C19=15；minV/maxV 决定位宽
    vals = (cx, cy, ax, ay)
    minv, maxv = min(vals), max(vals)
    if -16 <= minv and maxv <= 15:
        return bytes([
            u8((cx << 4) | 8),
            u8(((cx >> 4) & 1) | ((cy << 1) & 0x3F) | (ax << 6)),
            u8(((ax >> 2) & 3) | (ay << 3)),
        ])
    if -64 <= minv and maxv <= 63:
        return bytes([
            u8((cx << 4) | 9),
            u8(((cx >> 4) & 3) | (cy << 3)),
            u8(((cy >> 5) & 3) | (ax << 2)),
            u8(((ax >> 6) & 1) | (ay << 1)),
        ])
    if -256 <= minv and maxv <= 255:
        return bytes([
            u8((cx << 4) | 10),
            u8(((cx >> 4) & 0x1F) | (cy << 5)),
            u8(((cy >> 3) & 0x3F) | (ax << 6)),
            u8(((ax >> 2) & 0x7F) | (ay << 7)),
            u8(ay >> 1),
        ])
    if -1024 <= minv and maxv <= 1023:
        return bytes([
            u8((cx << 4) | 11),
            u8(((cx >> 4) & 0x7F) | (cy << 7)),
            u8(cy >> 1),
            u8(((cy >> 9) & 3) | (ax << 2)),
            u8(((ax >> 6) & 0x1F) | (ay << 5)),
            u8(ay >> 3),
        ])
    if -4096 <= minv and maxv <= 4095:
        return bytes([
            u8((cx << 4) | 12),
            u8(cx >> 4),
            u8(((cx >> 12) & 1) | (cy << 1)),
            u8(((cy >> 7) & 0x3F) | (ax << 6)),
            u8(ax >> 2),
            u8(((ax >> 10) & 3) | (ay << 3)),
            u8(ay >> 5),
        ])
    if -16384 <= minv and maxv <= 16383:
        return bytes([
            u8((cx << 4) | 13),
            u8(cx >> 4),
            u8(((cx >> 12) & 3) | (cy << 3)),
            u8(cy >> 5),
            u8(((cy >> 13) & 3) | (ax << 2)),
            u8(ax >> 6),
            u8(((ax >> 14) & 1) | (ay << 1)),
            u8(ay >> 7),
        ])
    if -65536 <= minv and maxv <= 65535:
        return bytes([
            u8((cx << 4) | 14),
            u8(cx >> 4),
            u8(((cx >> 12) & 0x1F) | (cy << 5)),
            u8(cy >> 3),
            u8(((cy >> 11) & 0x3F) | (ax << 6)),
            u8(ax >> 2),
            u8(((ax >> 10) & 0x7F) | (ay << 7)),
            u8(ay >> 1),
            u8(ay >> 9),
        ])
    return bytes([
        u8((cx << 4) | 15),
        u8(cx >> 4),
        u8(((cx >> 12) & 0x7F) | (cy << 7)),
        u8(cy >> 1),
        u8(cy >> 9),
        u8(((cy >> 17) & 3) | (ax << 2)),
        u8(ax >> 6),
        u8(((ax >> 14) & 0x1F) | (ay << 5)),
        u8(ay >> 3),
        u8(ay >> 11),
    ])


# ---------------------------------------------------------------------------
# GFX / compacted font 解析
# ---------------------------------------------------------------------------

def parse_gfx_tags(data: bytes) -> list[dict]:
    """返回 [{code, header_start, body_start, length}]。"""
    if data[:3] != b"GFX":
        raise ValueError("not a GFX file")
    pos = 8
    nbits = data[pos] >> 3
    pos += (5 + nbits * 4 + 7) // 8
    pos += 4  # frame rate + frame count
    tags = []
    while pos + 2 <= len(data):
        header_start = pos
        t = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        code = t >> 6
        length = t & 0x3F
        if length == 0x3F:
            length = struct.unpack_from("<I", data, pos)[0]
            pos += 4
        tags.append({
            "code": code,
            "header_start": header_start,
            "body_start": pos,
            "length": length,
        })
        pos += length
        if code == 0:
            break
    return tags


def parse_compacted(data: bytes, body_start: int, tag_length: int) -> dict:
    """解析 tag 1005 的载荷（跳过 2 字节 fontId）。"""
    base = body_start + 2
    end = body_start + tag_length
    nul = data.find(b"\x00", base, end)
    if nul < 0:
        raise ValueError("compact font: name not terminated")
    name = data[base:nul].decode("latin1")
    p = nul + 1
    flags, nominal = struct.unpack_from("<HH", data, p)
    ascent, descent, leading = struct.unpack_from("<hhh", data, p + 4)
    p += 10
    num_glyphs, total = struct.unpack_from("<II", data, p)
    p += 8
    glyph_start = p
    info_start = glyph_start + total
    if info_start + num_glyphs * 8 > end:
        raise ValueError("compact font: info table out of bounds")
    entries = []
    for i in range(num_glyphs):
        code, advance, offset = struct.unpack_from("<HhI", data, info_start + i * 8)
        entries.append((code, advance, offset))
    return {
        "name": name,
        "flags": flags,
        "nominal": nominal,
        "ascent": ascent,
        "descent": descent,
        "leading": leading,
        "num_glyphs": num_glyphs,
        "total": total,
        "container_start": body_start + 2,  # 字体名第一个字节
        "glyph_start": glyph_start,
        "header_size": glyph_start - (body_start + 2),
        "info_start": info_start,
        "entries": entries,
    }


def find_tag(tags: list[dict], code: int) -> dict:
    for tag in tags:
        if tag["code"] == code:
            return tag
    raise KeyError(f"tag {code} not found")


# ---------------------------------------------------------------------------
# 字形轮廓 -> FontCompactor 数据
# ---------------------------------------------------------------------------

def recording_to_contours(recording) -> list[dict]:
    """把 RecordingPen 的 moveTo/lineTo/qCurveTo/closePath 变成轮廓。"""
    contours = []
    current = None
    start = None

    def finish():
        nonlocal current
        if current is not None and current["segs"]:
            contours.append(current)
        current = None

    for op, args in recording:
        if op == "moveTo":
            finish()
            start = args[0]
            current = {"start": start, "segs": []}
        elif op == "lineTo":
            if current is None:
                continue
            current["segs"].append(("L", args[0]))
        elif op == "qCurveTo":
            if current is None:
                continue
            pts = list(args)
            if pts and pts[-1] is None:
                pts[-1] = start
            # qCurveTo: 一串 off-curve 控制点 + 最后一个 on-curve 端点；
            # 多个控制点时，相邻控制点之间隐含 on-curve 中点。
            i = 0
            while i < len(pts) - 1:
                ctrl = pts[i]
                if i < len(pts) - 2:
                    nxt = pts[i + 1]
                    anchor = ((ctrl[0] + nxt[0]) / 2.0, (ctrl[1] + nxt[1]) / 2.0)
                else:
                    anchor = pts[-1]
                current["segs"].append(("Q", ctrl, anchor))
                i += 1
        elif op in ("closePath", "endPath"):
            finish()
        # curveTo 已在 Cu2QuPen 中转成 qCurveTo
    finish()
    return contours


CURVE_SEGMENTS = 12  # 把二次曲线离散成 12 段直线，避开 C5..C19 的位打包坑


def encode_glyph(contours, scale_x: float, scale_y: float,
                 dx: float = 0.0, dy: float = 0.0) -> bytes:
    """把一个字形编码成 FontCompactor 的字形数据。

    只使用 H/V/L 边：二次曲线先离散成 CURVE_SEGMENTS 段直线。
    这样避开了 SDK C5..C19 在负坐标上的编码/解码不一致问题，
    并且线段很短，通常落在 L6/H12/V12，已经过实际解码验证。

    **Y 轴必须取反**：Scaleform/GFx 的字形坐标系是 Y 向下（原字体
    `A` 的 bbox = (-171, 0)，descender `g` = (-123, 51)），而 fontTools
    的 glyf 坐标是 Y 向上。直接写会得到上下颠倒的字形。
    """
    def sc(p):
        return (int(round(p[0] * scale_x + dx)),
                int(round(-p[1] * scale_y + dy)))

    all_pts = []
    prepared = []
    for c in contours:
        start = sc(c["start"])
        all_pts.append(start)
        x, y = start
        edges = bytearray()
        count = 0
        for seg in c["segs"]:
            if seg[0] == "L":
                p = sc(seg[1])
                pts = [p]
            else:
                ctrl = sc(seg[1])
                anchor = sc(seg[2])
                p0 = (x, y)
                pts = []
                for i in range(1, CURVE_SEGMENTS + 1):
                    t = i / CURVE_SEGMENTS
                    mt = 1.0 - t
                    px = mt * mt * p0[0] + 2.0 * mt * t * ctrl[0] + t * t * anchor[0]
                    py = mt * mt * p0[1] + 2.0 * mt * t * ctrl[1] + t * t * anchor[1]
                    pts.append((int(round(px)), int(round(py))))
            for ax, ay in pts:
                if ax == x and ay == y:
                    continue
                all_pts.append((ax, ay))
                ex, ey = ax - x, ay - y
                if ex == 0:
                    edges += write_vline(ey)
                elif ey == 0:
                    edges += write_hline(ex)
                else:
                    edges += write_line(ex, ey)
                x, y = ax, ay
                count += 1
        if count:
            prepared.append((start, edges, count))

    if not all_pts:
        x1 = y1 = x2 = y2 = 0
    else:
        x1 = min(p[0] for p in all_pts)
        y1 = min(p[1] for p in all_pts)
        x2 = max(p[0] for p in all_pts)
        y2 = max(p[1] for p in all_pts)

    out = bytearray()
    out += write_sint15(x1)
    out += write_sint15(y1)
    out += write_sint15(x2)
    out += write_sint15(y2)
    out += write_uint15(len(prepared))

    for start, edges, count in prepared:
        out += write_sint15(start[0])
        out += write_sint15(start[1])
        out += write_uint30(count << 1)
        out += edges

    return bytes(out)


# ---------------------------------------------------------------------------
# 生成 compacted font / GFX
# ---------------------------------------------------------------------------

def contour_bounds(contours) -> tuple[float, float]:
    xs, ys = [], []
    for c in contours:
        xs.append(c["start"][0])
        ys.append(c["start"][1])
        for seg in c["segs"]:
            if seg[0] == "L":
                xs.append(seg[1][0])
                ys.append(seg[1][1])
            else:
                xs.append(seg[1][0])
                ys.append(seg[1][1])
                xs.append(seg[2][0])
                ys.append(seg[2][1])
    if not xs:
        return 0.0, 0.0
    return max(xs) - min(xs), max(ys) - min(ys)


def contour_height(contours) -> float:
    return contour_bounds(contours)[1]


def build_compacted_font(font_path: Path, codes: list[int], weight: float | None,
                         name: str, flags: int, nominal: int,
                         ascent: int, descent: int, leading: int,
                         template_advances: dict[int, int] | None = None,
                         template_heights: dict[int, int] | None = None,
                         cjk_advance: int | None = None,
                         fallback_map: dict[int, int] | None = None,
                         progress=print) -> tuple[bytes, dict]:
    progress(f"加载字体: {font_path}")
    font = TTFont(str(font_path))
    if weight is not None and "fvar" in font:
        axes = {a.axisTag: a for a in font["fvar"].axes}
        if "wght" in axes:
            progress(f"实例化 wght={weight}")
            font = instantiateVariableFont(font, {"wght": weight}, inplace=False,
                                           updateFontNames=False)
    cmap = font.getBestCmap() or {}
    glyph_set = font.getGlyphSet()
    hmtx = font["hmtx"]
    units = font["head"].unitsPerEm
    # 原字体 CJK 的 advance 不是 nominal（256），而是 191（约 0.746 em）。
    # 若按 nominal 缩放，中文会比原版宽 34%，HUD/字幕容易溢出。
    cjk_scale = (cjk_advance if cjk_advance else nominal) / float(units)
    template_advances = template_advances or {}
    template_heights = template_heights or {}

    # 拉丁/数字必须用**同一个**缩放比例，否则 S/M/I 会因各自原 bbox 高度不同
    # 而被拉成不同大小（S 比 MI 小），'1' 也会被拉宽压到 '0' 上。
    # 用原字体 'H' 的 bbox 高度作目标，算一个全局 latin_scale。
    latin_scale = cjk_scale
    for ref_ch in ("H", "A", "0"):
        ref_cp = ord(ref_ch)
        ref_gname = cmap.get(ref_cp)
        if ref_gname and template_heights.get(ref_cp, 0) > 0:
            try:
                rec = RecordingPen()
                cu = Cu2QuPen(rec, max_err=1.0, reverse_direction=False)
                glyph_set[ref_gname].draw(cu)
                h = contour_height(recording_to_contours(rec.value))
                if h > 0:
                    latin_scale = template_heights[ref_cp] / h
                    break
            except Exception:  # noqa: BLE001
                continue

    # 关键：CompactedFont 的 GlobalOffset 是相对“字体容器起点”（字体名第一个字节）
    # 的绝对偏移，不是相对字形数据块的偏移。容器头部 = name\0 + flags/nominal
    # + asc/desc/lead + numGlyphs/totalGlyphBytes，这里就是 header_size。
    name_bytes = name.encode("latin1") + b"\x00"
    header_size = len(name_bytes) + 10 + 8

    glyph_data = bytearray()
    entries = []
    missing = []
    progress(f"生成字形: {len(codes)} 个候选码位, unitsPerEm={units}, "
             f"cjk_advance={cjk_advance}, cjk_scale={cjk_scale:.4f}")
    for idx, cp in enumerate(codes):
        if cp == 0:
            # U+0000：fonts_int 的控制码位，原字体 advance=0、无轮廓。
            data = encode_glyph([], cjk_scale, cjk_scale)
            offset = header_size + len(glyph_data)
            glyph_data += data
            entries.append((0, 0, offset))
            continue
        gname = cmap.get(cp)
        if not gname:
            fb_cp = (fallback_map or {}).get(cp, FALLBACK_CMAP.get(cp))
            if fb_cp is not None:
                gname = cmap.get(fb_cp)
        if not gname:
            missing.append(cp)
            continue
        try:
            width = 0 if cp == 0x200B else hmtx[gname][0]
            rec = RecordingPen()
            cu = Cu2QuPen(rec, max_err=1.0, reverse_direction=False)
            glyph_set[gname].draw(cu)
            contours = recording_to_contours(rec.value)

            # 原字体已有的码位：advance 保持不变。
            #   * CJK：按原 advance 缩放（191/1000），保持字距与字面大小；
            #   * 拉丁/数字：按原字形高度缩放，避免 '1' 这类窄字被压得太矮；
            #   * 新码位（主要是简体字）：用原字体 CJK 的标准 advance（191）。
            template_advance = template_advances.get(cp)
            template_height = template_heights.get(cp, 0)
            sh_height = contour_height(contours)
            is_cjk = (0x2E80 <= cp <= 0x9FFF or 0xF900 <= cp <= 0xFAFF
                      or 0xFF00 <= cp <= 0xFFEF)
            scale_y = latin_scale
            if template_advance and template_advance > 0:
                advance = template_advance
                if is_cjk:
                    # CJK / 全角：按原 advance 缩放，保持字距与字面大小
                    scale_x = (template_advance / float(width)
                               if width > 0 else cjk_scale)
                    scale_y = scale_x
                else:
                    # 拉丁/数字：X/Y 都用统一的 latin_scale，保持字形比例。
                    # 思源的 '1' 带底横、墨迹比原压缩字体宽得多；旧代码按
                    # hmtx 宽度判断“超宽”后只压扁 X，结果 '1' 被挤成细条。
                    # 现在不再横向压缩，而是按墨迹宽度放大 advance，
                    # 让 '1' 保持与其他数字相同的高度和完整形状。
                    scale_x = latin_scale
                    ink_w, _ = contour_bounds(contours)
                    needed = int(round(ink_w * scale_x)) + 2
                    if ink_w > 0 and needed > advance:
                        advance = needed
            else:
                scale_x = cjk_scale
                scale_y = cjk_scale
                advance = int(round(width * cjk_scale))
            # Y 轴在 encode_glyph 内取反。
            data = encode_glyph(contours, scale_x, scale_y)
        except Exception as exc:  # noqa: BLE001
            progress(f"  跳过 U+{cp:04X} ({gname}): {exc}")
            missing.append(cp)
            continue
        # 记录绝对偏移（容器起点 = 字体名）；运行时 getGlyphPos 直接用它寻址。
        offset = header_size + len(glyph_data)
        glyph_data += data
        entries.append((cp, advance, offset))
        if (idx + 1) % 500 == 0:
            progress(f"  {idx + 1}/{len(codes)} ...")

    out = bytearray()
    out += name.encode("latin1") + b"\x00"
    out += struct.pack("<HHhhh", flags, nominal, ascent, descent, leading)
    out += struct.pack("<II", len(entries), len(glyph_data))
    out += glyph_data
    for cp, advance, offset in entries:
        out += struct.pack("<HhI", cp, advance, offset)
    out += write_uint30(0)  # kerning count

    stats = {
        "font": str(font_path),
        "weight": weight,
        "units_per_em": units,
        "cjk_advance": cjk_advance,
        "cjk_scale": cjk_scale,
        "name": name,
        "flags": flags,
        "nominal": nominal,
        "ascent": ascent,
        "descent": descent,
        "leading": leading,
        "glyph_count": len(entries),
        "glyph_bytes": len(glyph_data),
        "compacted_bytes": len(out),
        "missing_codes": [f"U+{c:04X}" for c in missing],
        "missing_count": len(missing),
    }
    return bytes(out), stats


def build_gfx(template: bytes, compacted: bytes, font_id: int = 1) -> tuple[bytes, dict]:
    tags = parse_gfx_tags(template)
    tag = find_tag(tags, TAG_DEFINE_COMPACTED_FONT)
    new_body = struct.pack("<H", font_id) + compacted
    new_header = struct.pack("<HI", (TAG_DEFINE_COMPACTED_FONT << 6) | 0x3F, len(new_body))
    new_tag = new_header + new_body
    old_end = tag["body_start"] + tag["length"]
    data = bytearray(template[:tag["header_start"]] + new_tag + template[old_end:])
    struct.pack_into("<I", data, 4, len(data))
    info = {
        "old_tag_start": tag["header_start"],
        "old_tag_body": tag["body_start"],
        "old_tag_length": tag["length"],
        "new_tag_length": len(new_body),
        "gfx_bytes": len(data),
    }
    return bytes(data), info


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------

def decode_uint30(data: bytes, pos: int) -> tuple[int, int]:
    """对应 PathDataEncoder::WriteUInt30（2-bit 长度前缀）。"""
    b = data[pos]
    typ = b & 3
    value = b >> 2
    pos += 1
    if typ == 1:
        value |= data[pos] << 6
        pos += 1
    elif typ == 2:
        value |= data[pos] << 6
        value |= data[pos + 1] << 14
        pos += 2
    elif typ == 3:
        value |= data[pos] << 6
        value |= data[pos + 1] << 14
        value |= data[pos + 2] << 22
        pos += 3
    return value, pos


def decode_uint15(data: bytes, pos: int) -> tuple[int, int]:
    b = data[pos]
    if not (b & 1):
        return b >> 1, pos + 1
    return ((data[pos + 1] << 7) | (b >> 1)), pos + 2


def decode_sint15(data: bytes, pos: int) -> tuple[int, int]:
    b = data[pos]
    if not (b & 1):
        t = b - 256 if b >= 128 else b
        return t >> 1, pos + 1
    high = data[pos + 1]
    high_s = high - 256 if high >= 128 else high
    return (high_s << 7) | (b >> 1), pos + 2


def verify_glyph_data(container: bytes, header_size: int, total: int,
                      offsets: list[int]) -> list[str]:
    """按运行时 GlyphPathIterator 的语义逐字形解码，确认不越界。

    GlobalOffset 相对“字体容器起点”，必须落在 [header_size, header_size+total)。
    支持 contour reference（低位 1，指向容器内另一段边数据）。
    """
    errors = []
    data_end = header_size + total
    for gi, off in enumerate(offsets):
        if not (header_size <= off < data_end):
            errors.append(f"glyph {gi}: offset {off} outside [{header_size},{data_end})")
            continue
        p = off
        try:
            for _ in range(4):
                _, p = decode_sint15(container, p)
            ncont, p = decode_uint15(container, p)
        except IndexError:
            errors.append(f"glyph {gi}: header overrun")
            continue
        for ci in range(ncont):
            try:
                _, p = decode_sint15(container, p)
                _, p = decode_sint15(container, p)
                nedges, p = decode_uint30(container, p)
            except IndexError:
                errors.append(f"glyph {gi} contour {ci}: header overrun")
                break
            next_p = p
            ref = bool(nedges & 1)
            if ref:
                target = nedges >> 1
                if not (header_size <= target < data_end):
                    errors.append(f"glyph {gi} contour {ci}: ref {target} out of range")
                    break
                try:
                    nedges, edge_pos = decode_uint30(container, target)
                except IndexError:
                    errors.append(f"glyph {gi} contour {ci}: ref overrun")
                    break
            else:
                edge_pos = p
            n = nedges >> 1
            for _edge in range(n):
                if edge_pos >= data_end:
                    errors.append(f"glyph {gi} contour {ci}: edge overrun")
                    break
                etype = container[edge_pos] & 0x0F
                # EDGE_SIZES 是“首字节之后”的额外字节数
                edge_pos += 1 + EDGE_SIZES[etype]
                if edge_pos > data_end:
                    errors.append(f"glyph {gi} contour {ci}: edge size overrun")
                    break
            if edge_pos > data_end:
                break
            p = next_p if ref else edge_pos
    return errors


def cmd_verify(args):
    data = Path(args.gfx).read_bytes()
    tags = parse_gfx_tags(data)
    tag = find_tag(tags, TAG_DEFINE_COMPACTED_FONT)
    info = parse_compacted(data, tag["body_start"], tag["length"])
    # 运行时容器 = 字体名开始、到 tag 末尾；GlobalOffset 相对这里。
    container = data[info["container_start"]:tag["body_start"] + tag["length"]]
    offsets = [e[2] for e in info["entries"]]
    errors = verify_glyph_data(container, info["header_size"], info["total"], offsets)
    codes = [e[0] for e in info["entries"]]
    print(f"GFX: {args.gfx} ({len(data)} B)")
    print(f"font={info['name']} nominal={info['nominal']} "
          f"ascent={info['ascent']} descent={info['descent']} leading={info['leading']}")
    print(f"glyphs={info['num_glyphs']} glyphBytes={info['total']} "
          f"infoTable@0x{info['info_start']:X}")
    print(f"codes sorted={codes == sorted(codes)} first={[hex(c) for c in codes[:8]]} "
          f"last={[hex(c) for c in codes[-8:]]}")
    if errors:
        print(f"校验错误 {len(errors)} 条，前 10 条：")
        for e in errors[:10]:
            print("  -", e)
        raise SystemExit(1)
    print("字形数据边/偏移校验通过")


# ---------------------------------------------------------------------------
# 构建 / 回写
# ---------------------------------------------------------------------------

def collect_codes(template_info: dict, text_dir: Path | None,
                  converted_umd: Path | None = None,
                  extra_texts: list[Path] | None = None) -> list[int]:
    codes = {e[0] for e in template_info["entries"]}
    codes.update(range(0x20, 0x7F))
    # 原字体缺全角数字/字母，但简体文本可能用到；思源 SC 均收录。
    codes.update(range(0xFF01, 0xFF5F))  # ！..～（全角 ASCII）
    codes.add(0x3000)                    # 全角空格
    # 优先从“已转换”的 loc-cht.umd 读 .cht，避免误用解包目录里的繁体原文
    if converted_umd and converted_umd.exists():
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import convert_loc_umd as loc
        info = loc.read_epck(converted_umd)
        bundle = loc.parse_loc_bundle(info["payload"])
        for entry in bundle["entries"]:
            if not entry["name"].lower().endswith(".cht"):
                continue
            data = info["payload"][entry["offset"]:entry["offset"] + entry["size"]]
            text, _ = loc.decode_text_file(data)
            codes.update(ord(ch) for ch in text if 0x20 <= ord(ch) <= 0xFFFF)
    elif text_dir and text_dir.exists():
        for p in text_dir.glob("**/*.cht"):
            text = p.read_bytes().decode("utf-16")
            codes.update(ord(ch) for ch in text if 0x20 <= ord(ch) <= 0xFFFF)
    # 额外文本（例如 UMD 内嵌的 <Local Version="Chinese Traditional"> 字幕）
    for p in extra_texts or []:
        text = p.read_text(encoding="utf-8-sig")
        codes.update(ord(ch) for ch in text if 0x20 <= ord(ch) <= 0xFFFF)
    codes = sorted(c for c in codes if 0 <= c <= 0xFFFF)
    return codes


def cmd_build(args):
    template = Path(args.template).read_bytes()
    tags = parse_gfx_tags(template)
    tag = find_tag(tags, TAG_DEFINE_COMPACTED_FONT)
    original = parse_compacted(template, tag["body_start"], tag["length"])
    print(f"模板: {args.template}")
    print(f"  原字体 {original['name']} glyphs={original['num_glyphs']} "
          f"nominal={original['nominal']} asc={original['ascent']} "
          f"desc={original['descent']} lead={original['leading']}")

    if args.template_codes_only:
        codes = sorted({e[0] for e in original["entries"]})
    else:
        codes = collect_codes(
            original,
            Path(args.text_dir) if args.text_dir else None,
            Path(args.converted_umd) if args.converted_umd else None,
            [Path(p) for p in (args.extra_text or [])],
        )
    print(f"候选码位: {len(codes)}（原字体 {len(original['entries'])} + 已转换文本 + ASCII）")

    template_advances = {e[0]: e[1] for e in original["entries"]}
    template_heights = {}
    for code, _adv, off in original["entries"]:
        try:
            p = original["container_start"] + off
            _, p = decode_sint15(template, p)
            y1, p = decode_sint15(template, p)
            _, p = decode_sint15(template, p)
            y2, p = decode_sint15(template, p)
            template_heights[code] = abs(y2 - y1)
        except IndexError:
            pass
    cjk_advances = [e[1] for e in original["entries"] if 0x4E00 <= e[0] <= 0x9FFF]
    cjk_advance = int(statistics.median(cjk_advances)) if cjk_advances else original["nominal"]
    print(f"  原字体 CJK advance = {cjk_advance}")

    compacted, stats = build_compacted_font(
        Path(args.font), codes, args.weight,
        original["name"], original["flags"], original["nominal"],
        original["ascent"], original["descent"], original["leading"],
        template_advances=template_advances,
        template_heights=template_heights,
        cjk_advance=cjk_advance,
    )
    gfx, gfx_info = build_gfx(template, compacted)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(gfx)

    # 校验生成结果
    generated_tags = parse_gfx_tags(gfx)
    gen_tag = find_tag(generated_tags, TAG_DEFINE_COMPACTED_FONT)
    gen_info = parse_compacted(gfx, gen_tag["body_start"], gen_tag["length"])
    gen_codes = {e[0] for e in gen_info["entries"]}
    orig_codes = {e[0] for e in original["entries"]}
    missing_orig = sorted(orig_codes - gen_codes)

    # 700 个缺字是否覆盖
    coverage = {}
    cov_path = Path(args.coverage) if args.coverage else None
    if cov_path and cov_path.exists():
        cov = json.loads(cov_path.read_text(encoding="utf-8"))
        missing_chars = cov.get("missing_chars", "")
        not_covered = [ch for ch in missing_chars if ord(ch) not in gen_codes]
        coverage = {
            "required": len(missing_chars),
            "covered": len(missing_chars) - len(not_covered),
            "not_covered": "".join(not_covered),
        }

    report = {
        "template": str(Path(args.template).resolve()),
        "output": str(out.resolve()),
        "template_sha256": hashlib.sha256(template).hexdigest(),
        "output_sha256": hashlib.sha256(gfx).hexdigest(),
        "gfx": gfx_info,
        "font": stats,
        "original_codes": len(orig_codes),
        "generated_codes": len(gen_codes),
        "original_codes_missing": [f"U+{c:04X}" for c in missing_orig],
        "original_codes_missing_count": len(missing_orig),
        "coverage_700": coverage,
    }
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                     encoding="utf-8")

    print("生成完成")
    print(f"  输出      : {out} ({len(gfx)} B)")
    print(f"  字体      : {gen_info['name']} glyphs={gen_info['num_glyphs']} "
          f"glyphBytes={gen_info['total']}")
    print(f"  原码位保留: {len(orig_codes) - len(missing_orig)}/{len(orig_codes)}")
    if missing_orig:
        print(f"  原字体缺码: {len(missing_orig)} 个（前 20: "
              f"{' '.join(f'U+{c:04X}' for c in missing_orig[:20])}）")
    if coverage:
        print(f"  700 缺字覆盖: {coverage['covered']}/{coverage['required']}")
    if args.report:
        print(f"  报告      : {args.report}")


HAN_RANGES = ((0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF))
CJKISH_RANGES = HAN_RANGES + ((0x2E80, 0x2EFF), (0x3000, 0x303F),
                              (0xFF00, 0xFFEF))


def is_han(cp: int) -> bool:
    return any(a <= cp <= b for a, b in HAN_RANGES)


def is_cjkish(cp: int) -> bool:
    return any(a <= cp <= b for a, b in CJKISH_RANGES)


def _median(values: list[float]) -> float:
    return float(statistics.median(values)) if values else 0.0


def build_mixed_font(font_path: Path, weight: float | None,
                     template: bytes, info: dict, codes: list[int],
                     progress=print) -> tuple[bytes, dict]:
    """汉字用思源 SC 重建，拉丁/数字/符号保留原字体字形。"""
    progress(f"加载字体: {font_path}")
    font = TTFont(str(font_path))
    if weight is not None and "fvar" in font:
        axes = {a.axisTag: a for a in font["fvar"].axes}
        if "wght" in axes:
            progress(f"实例化 wght={weight}")
            font = instantiateVariableFont(font, {"wght": weight}, inplace=False,
                                           updateFontNames=False)
    cmap = font.getBestCmap() or {}
    glyph_set = font.getGlyphSet()
    units = font["head"].unitsPerEm

    template_advances = {e[0]: e[1] for e in info["entries"]}
    cjk_advances = [e[1] for e in info["entries"] if 0x4E00 <= e[0] <= 0x9FFF]
    cjk_advance = int(statistics.median(cjk_advances)) if cjk_advances else info["nominal"]

    # 原版汉字的字面参数（GFx 坐标：top=-ymin，bottom=ymax）
    t_width, t_height, t_top, t_bottom, t_xmin = [], [], [], [], []
    for cp in codes:
        if not is_han(cp) or cp not in template_advances:
            continue
        try:
            p = info["container_start"] + next(
                off for c, _a, off in info["entries"] if c == cp)
            xmin, p = decode_sint15(template, p)
            ymin, p = decode_sint15(template, p)
            xmax, p = decode_sint15(template, p)
            ymax, p = decode_sint15(template, p)
        except (StopIteration, IndexError):
            continue
        if xmin == 16383:
            continue
        t_width.append(xmax - xmin)
        t_height.append(ymax - ymin)
        t_top.append(-ymin)
        t_bottom.append(ymax)
        t_xmin.append(xmin)

    # 思源汉字的字面参数（fontTools 坐标 Y 向上）
    s_width, s_height, s_top, s_bottom, s_xmin = [], [], [], [], []
    for cp in codes:
        if not is_han(cp):
            continue
        gname = cmap.get(cp)
        if not gname:
            continue
        pen = BoundsPen(glyph_set)
        glyph_set[gname].draw(pen)
        if not pen.bounds:
            continue
        xmin, ymin, xmax, ymax = pen.bounds
        s_width.append(xmax - xmin)
        s_height.append(ymax - ymin)
        s_top.append(ymax)
        s_bottom.append(-ymin)
        s_xmin.append(xmin)

    target = {
        "width": _median(t_width),
        "height": _median(t_height),
        "top": _median(t_top),
        "bottom": _median(t_bottom),
        "xmin": _median(t_xmin),
        "advance": cjk_advance,
    }
    source = {
        "width": _median(s_width),
        "height": _median(s_height),
        "top": _median(s_top),
        "bottom": _median(s_bottom),
        "xmin": _median(s_xmin),
    }
    if source["width"] > 0 and source["height"] > 0 and target["height"] > 0:
        scale_x = target["width"] / source["width"]
        scale_y = target["height"] / source["height"]
        dx = target["xmin"] - source["xmin"] * scale_x
        dy = target["bottom"] - source["bottom"] * scale_y
    else:
        scale_x = scale_y = cjk_advance / float(units)
        dx = dy = 0.0

    progress(f"  原版汉字: 宽 {target['width']:.1f} 高 {target['height']:.1f} "
             f"top {target['top']:.1f} bottom {target['bottom']:.1f} "
             f"xmin {target['xmin']:.1f} advance {cjk_advance}")
    progress(f"  思源汉字: 宽 {source['width']:.1f} 高 {source['height']:.1f} "
             f"top {source['top']:.1f} bottom {source['bottom']:.1f} "
             f"xmin {source['xmin']:.1f}")
    progress(f"  归一化: scale_x={scale_x:.4f} scale_y={scale_y:.4f} "
             f"dx={dx:.2f} dy={dy:.2f}")

    name_bytes = info["name"].encode("latin1") + b"\x00"
    header_size = len(name_bytes) + 10 + 8

    # 原字体的整个字形数据块原样保留：块内可能有 contour reference
    # （NumEdges 低位 1，指向容器内绝对偏移），移动/重排会破坏引用。
    # 非汉字字形继续使用原 offset；汉字新字形追加在旧块之后。
    old_block = template[info["glyph_start"]:info["glyph_start"] + info["total"]]
    old_offsets = {c: o for c, _a, o in info["entries"]}
    extra_data = bytearray()
    entries = []
    copied = han_count = other_count = missing = 0
    for idx, cp in enumerate(codes):
        advance = template_advances.get(cp, cjk_advance)
        if is_han(cp):
            gname = cmap.get(cp)
            if not gname:
                fb = FALLBACK_CMAP.get(cp)
                gname = cmap.get(fb) if fb is not None else None
            if not gname:
                missing += 1
                continue
            rec = RecordingPen()
            cu = Cu2QuPen(rec, max_err=1.0, reverse_direction=False)
            glyph_set[gname].draw(cu)
            contours = recording_to_contours(rec.value)
            data = encode_glyph(contours, scale_x, scale_y, dx, dy)
            offset = header_size + len(old_block) + len(extra_data)
            extra_data += data
            entries.append((cp, advance, offset))
            han_count += 1
        elif cp in old_offsets:
            # 非汉字：offset 与原容器一致（旧块仍从 header_size 开始）
            copied += 1
            entries.append((cp, template_advances[cp], old_offsets[cp]))
        else:
            # 原字体没有的非汉字（新增全角/标点等）：按普通 CJK 比例生成
            gname = cmap.get(cp)
            if not gname:
                missing += 1
                continue
            rec = RecordingPen()
            cu = Cu2QuPen(rec, max_err=1.0, reverse_direction=False)
            glyph_set[gname].draw(cu)
            contours = recording_to_contours(rec.value)
            scale = cjk_advance / float(units)
            if 0xFF00 <= cp <= 0xFFEF:
                advance = 222
            data = encode_glyph(contours, scale, scale)
            offset = header_size + len(old_block) + len(extra_data)
            extra_data += data
            entries.append((cp, advance, offset))
            other_count += 1
        if (idx + 1) % 500 == 0:
            progress(f"  {idx + 1}/{len(codes)} ...")

    glyph_data = old_block + bytes(extra_data)
    out = bytearray()
    out += name_bytes
    out += struct.pack("<HHhhh", info["flags"], info["nominal"],
                       info["ascent"], info["descent"], info["leading"])
    out += struct.pack("<II", len(entries), len(glyph_data))
    out += glyph_data
    for cp, advance, off in entries:
        out += struct.pack("<HhI", cp, advance, off)
    out += write_uint30(0)
    stats = {
        "copied_original": copied,
        "generated_han": han_count,
        "generated_other": other_count,
        "missing": missing,
        "target": target,
        "source": source,
        "scale_x": scale_x,
        "scale_y": scale_y,
        "dx": dx,
        "dy": dy,
    }
    return bytes(out), stats


def cmd_build_mixed(args):
    template = Path(args.template).read_bytes()
    tags = parse_gfx_tags(template)
    tag = find_tag(tags, TAG_DEFINE_COMPACTED_FONT)
    original = parse_compacted(template, tag["body_start"], tag["length"])
    print(f"模板: {args.template}")
    print(f"  原字体 {original['name']} glyphs={original['num_glyphs']} "
          f"nominal={original['nominal']} asc={original['ascent']} "
          f"desc={original['descent']} lead={original['leading']}")

    codes = collect_codes(
        original,
        Path(args.text_dir) if args.text_dir else None,
        Path(args.converted_umd) if args.converted_umd else None,
        [Path(p) for p in (args.extra_text or [])],
    )
    print(f"候选码位: {len(codes)}")

    compacted, stats = build_mixed_font(
        Path(args.font), args.weight, template, original, codes)
    gfx, _ = build_gfx(template, compacted)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(gfx)

    check_tags = parse_gfx_tags(gfx)
    check_tag = find_tag(check_tags, TAG_DEFINE_COMPACTED_FONT)
    check_info = parse_compacted(gfx, check_tag["body_start"], check_tag["length"])
    check_codes = [e[0] for e in check_info["entries"]]
    sorted_ok = check_codes == sorted(check_codes)
    print(f"生成 {out} ({len(gfx)} B)")
    print(f"  字形 {check_info['num_glyphs']}，字形数据 {check_info['total']} B，"
          f"codes_sorted={sorted_ok}")
    print(f"  保留原字形 {stats['copied_original']}，思源汉字 {stats['generated_han']}，"
          f"新增其它 {stats['generated_other']}，缺字 {stats['missing']}")
    if not sorted_ok:
        raise SystemExit("生成的码位未排序")
    if args.report:
        Path(args.report).write_text(
            json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")


def template_metrics(data: bytes, info: dict) -> tuple[dict[int, int], dict[int, int]]:
    advances = {}
    heights = {}
    for code, adv, off in info["entries"]:
        advances[code] = adv
        try:
            p = info["container_start"] + off
            _, p = decode_sint15(data, p)
            y1, p = decode_sint15(data, p)
            _, p = decode_sint15(data, p)
            y2, p = decode_sint15(data, p)
            heights[code] = abs(y2 - y1)
        except IndexError:
            pass
    return advances, heights


def fallback_codepoint(cp: int, cmap: dict[int, str]) -> int:
    if cp in FALLBACK_CMAP:
        return FALLBACK_CMAP[cp]
    for ch in unicodedata.normalize("NFD", chr(cp)):
        if ord(ch) in cmap:
            return ord(ch)
    for ch in ("?", " "):
        if ord(ch) in cmap:
            return ord(ch)
    return 0x20


def cmd_build_collection(args):
    """把 gfxfontlib.gfx 里的每个 tag 1005 都替换为思源字形。"""
    template = Path(args.template).read_bytes()
    tags = parse_gfx_tags(template)
    font = TTFont(str(args.font))
    if args.weight is not None and "fvar" in font:
        axes = {a.axisTag: a for a in font["fvar"].axes}
        if "wght" in axes:
            font = instantiateVariableFont(font, {"wght": args.weight}, inplace=False,
                                           updateFontNames=False)
    cmap = font.getBestCmap() or {}

    parts = []
    cursor = 0
    report = []
    for tag in tags:
        if tag["code"] != TAG_DEFINE_COMPACTED_FONT:
            continue
        body = tag["body_start"]
        length = tag["length"]
        font_id = struct.unpack_from("<H", template, body)[0]
        info = parse_compacted(template, body, length)
        advances, heights = template_metrics(template, info)
        codes = sorted({e[0] for e in info["entries"]})
        missing = [c for c in codes if c not in cmap and c != 0]
        fb_map = {c: fallback_codepoint(c, cmap) for c in missing}
        print(f"  重建 {info['name']}: {len(codes)} 码位，缺字 {len(missing)} -> fallback")
        compacted, stats = build_compacted_font(
            Path(args.font), codes, args.weight,
            info["name"], info["flags"], info["nominal"],
            info["ascent"], info["descent"], info["leading"],
            template_advances=advances,
            template_heights=heights,
            cjk_advance=info["nominal"],
            fallback_map=fb_map,
        )
        new_body = struct.pack("<H", font_id) + compacted
        new_tag = struct.pack("<HI", (TAG_DEFINE_COMPACTED_FONT << 6) | 0x3F,
                              len(new_body)) + new_body
        parts.append(template[cursor:tag["header_start"]])
        parts.append(new_tag)
        cursor = body + length
        report.append({
            "name": info["name"],
            "codes": len(codes),
            "missing_from_source_han": len(missing),
            "compacted_bytes": len(compacted),
            "tag_bytes": len(new_body),
        })
    parts.append(template[cursor:])
    out_data = bytearray(b"".join(parts))
    struct.pack_into("<I", out_data, 4, len(out_data))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(out_data)

    # 校验：重新解析所有 1005 字体
    check = parse_gfx_tags(bytes(out_data))
    fonts = []
    for tag in check:
        if tag["code"] == TAG_DEFINE_COMPACTED_FONT:
            ci = parse_compacted(bytes(out_data), tag["body_start"], tag["length"])
            fonts.append({
                "name": ci["name"],
                "glyphs": ci["num_glyphs"],
                "codes_sorted": [e[0] for e in ci["entries"]] == sorted(e[0] for e in ci["entries"]),
            })
    print(f"生成 {out} ({len(out_data)} B)，字体 {len(fonts)} 个")
    for f in fonts:
        print(f"  {f['name']}: {f['glyphs']} 字形, codes_sorted={f['codes_sorted']}")
    if args.report:
        Path(args.report).write_text(json.dumps({
            "template": str(Path(args.template).resolve()),
            "output": str(out.resolve()),
            "fonts": report,
            "parsed": fonts,
        }, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description="SCBL 思源黑体 -> GFX 字体生成器")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("build", help="生成新的 fonts_cht.gfx")
    p.add_argument("--font", required=True, help="思源黑体 TTF/OTF（可用 VF）")
    p.add_argument("--template", required=True, help="原 fonts_cht.gfx（提供容器与度量）")
    p.add_argument("--text-dir", default=r"temp\build\loc_cht_sc_files\Localization",
                   help="已转换的 .cht 目录（没有 --converted-umd 时使用）")
    p.add_argument("--converted-umd", default=r"temp\build\loc-cht.umd",
                   help="已转换的 loc-cht.umd（优先；从中读 .cht 码位）")
    p.add_argument("--extra-text", action="append", default=[],
                   help="额外文本文件（UTF-8），如字幕字符集；可重复")
    p.add_argument("--template-codes-only", action="store_true",
                   help="只保留模板字体原有码位（用于重建 fonts_int 等拉丁字体）")
    p.add_argument("--out", required=True)
    p.add_argument("--weight", type=float, default=400.0, help="可变字体 wght（默认 400）")
    p.add_argument("--coverage", default=r"temp\build\font_coverage.json")
    p.add_argument("--report", default="")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("verify", help="校验生成的 GFX")
    p.add_argument("--gfx", required=True)
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("build-mixed",
                       help="汉字用思源重建，拉丁/数字/符号保留原字体")
    p.add_argument("--font", required=True)
    p.add_argument("--template", required=True, help="原 fonts_cht.gfx")
    p.add_argument("--text-dir", default="")
    p.add_argument("--converted-umd", default="")
    p.add_argument("--extra-text", action="append", default=[])
    p.add_argument("--out", required=True)
    p.add_argument("--weight", type=float, default=400.0)
    p.add_argument("--report", default="")
    p.set_defaults(func=cmd_build_mixed)

    p = sub.add_parser("build-collection", help="重建 gfxfontlib.gfx 内所有 tag 1005 字体")
    p.add_argument("--font", required=True)
    p.add_argument("--template", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--weight", type=float, default=400.0)
    p.add_argument("--report", default="")
    p.set_defaults(func=cmd_build_collection)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
