#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Splinter Cell: Blacklist  loc-*.umd  繁 -> 简 转换工具
=====================================================

适用对象
--------
src/SYSTEM/loc-cht.umd（以及同格式的 loc-int / loc-jpn 等）。
这些文件不是普通的“资源 UMD”，而是由 EPCK 分页压缩包裹的
“本地化文件束”（loc bundle）：

    EPCK 头 + 压缩页表 + 若干 64 KiB 的 zlib 页
        └─ 解压后得到：若干 .int/.cht/.ids 文件首尾相接
                       + 目录表（1 字节条目数 + 变长条目）
                       + 20 字节尾部（magic/dirOffset/size/version/checksum）

.cht 文件是 UTF-16LE（带 BOM）的 INI 文本；.int 是英文，.ids 是
LocID -> 数字 的映射。纯字体转换只改 .cht 文本，其它文件原样保留。

关键事实
--------
* OpenCC 的 tw2s 对本文本是严格 1:1 字符替换，UTF-16 字节长度不变，
  因此目录偏移、文件大小、尾部 checksum 都不需要改。
* 游戏加载器只读取尾部 20 字节的 dirOffset/size 等字段（见
  Blacklist_game.exe 0x709A60 附近的加载函数），未发现对第 5 个
  字段（checksum）的校验；本工具保持原值不变。
* EPCK 页表使用 UE1/2 的 FCompactIndex 压缩整数，本工具已实现
  读写，并会在重建后重新解压校验。

用法
----
    # 1) 解包（可选，用于检查文本）
    python script/convert_loc_umd.py extract ^
        --umd "E:\\...\\src\\SYSTEM\\loc-cht.umd" ^
        --out-dir temp\\loc_cht_files

    # 2) 繁 -> 简，生成新的 loc-cht.umd
    python script/convert_loc_umd.py convert ^
        --umd "E:\\...\\src\\SYSTEM\\loc-cht.umd" ^
        --out temp\\build\\loc-cht.umd ^
        --opencc tw2s ^
        --report temp\\build\\loc-cht.report.json

    # 3) 校验产物
    python script/convert_loc_umd.py verify ^
        --umd temp\\build\\loc-cht.umd --expect-simplified

依赖：Python 3.9+，opencc（pip install opencc）。
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
import zlib
from pathlib import Path

try:
    import opencc
except ImportError:  # pragma: no cover
    opencc = None

EPCK_MAGIC = b"EPCK"
LOC_MAGIC = 0x9FE3C5A3
FLAG_ZLIB = 0x01
FLAG_COMPRESSED_TABLES = 0x80
DEFAULT_PAGE_SIZE = 65536

# OpenCC tw2s 在整篇文本上仍会漏掉的少量繁体字（已逐条核对上下文）：
#   於 -> 于：本文本 106 处全部是介词“在/对于”，无姓氏用法
#   擡 -> 抬：台湾异体“擡”，简化为“抬”
# 注意：不要对产物再次跑 tw2s —— tw2s 不是幂等的（会把“什么”再转成“什幺”）。
POST_CORRECTIONS = {"於": "于", "擡": "抬"}


# ---------------------------------------------------------------------------
# UE1/2 FCompactIndex
# ---------------------------------------------------------------------------

def read_compact_int(buf: bytes, pos: int) -> tuple[int, int]:
    """读取 UE1/2 的紧凑整数，返回 (值, 新位置)。"""
    b = buf[pos]
    pos += 1
    sign = b & 0x80
    value = b & 0x3F
    shift = 6
    if b & 0x40:
        while True:
            b = buf[pos]
            pos += 1
            value |= (b & 0x7F) << shift
            shift += 7
            if not (b & 0x80):
                break
    return (-value if sign else value), pos


def write_compact_int(value: int) -> bytes:
    """写入 UE1/2 的紧凑整数（本工具只用到非负值）。"""
    if value < 0:
        raise ValueError("compact int: negative value is not supported here")
    first = value & 0x3F
    if value <= 0x3F:
        return bytes([first])
    out = bytearray([first | 0x40])
    value >>= 6
    while value:
        b = value & 0x7F
        value >>= 7
        if value:
            b |= 0x80
        out.append(b)
    return bytes(out)


# ---------------------------------------------------------------------------
# EPCK 分页容器
# ---------------------------------------------------------------------------

def read_epck(path: str | Path) -> dict:
    """读取 EPCK 文件，返回头信息、页表和完整解压数据。"""
    return read_epck_bytes(Path(path).read_bytes(), source=str(path))


def read_epck_bytes(raw: bytes, source: str = "<memory>") -> dict:
    """解析 EPCK 字节串。"""
    path = source
    if raw[:4] != EPCK_MAGIC:
        raise ValueError(f"{path}: not an EPCK file")

    page_size, file_size, dir_offset = struct.unpack_from("<III", raw, 4)
    flags = raw[16]
    pos = 17

    if not (flags & FLAG_COMPRESSED_TABLES):
        raise NotImplementedError(
            f"{path}: flags=0x{flags:02X}, 未压缩页表的分支尚未实现"
        )

    data_skip, table_uncompressed_size, table_compressed_size = struct.unpack_from(
        "<III", raw, pos
    )
    pos += 12

    if table_compressed_size:
        table = zlib.decompress(raw[pos:pos + table_compressed_size])
    else:
        table = raw[pos:pos + table_uncompressed_size]
    if len(table) != table_uncompressed_size:
        raise ValueError(
            f"{path}: 页表解压长度 {len(table)} != 头字段 {table_uncompressed_size}"
        )

    data_start = pos + (table_compressed_size or table_uncompressed_size)
    # 等价于 17 + data_skip + 12，也等价于 29 + 页表占用字节数

    p = 0
    num_pages, p = read_compact_int(table, p)
    expected_pages = (file_size + page_size - 1) // page_size
    if num_pages != expected_pages:
        raise ValueError(
            f"{path}: 页数 {num_pages} != 期望 {expected_pages}"
        )

    pages = []
    for _ in range(num_pages):
        compressed_size, p = read_compact_int(table, p)
        page_flags = table[p]
        p += 1
        pages.append((compressed_size, page_flags))
    if p != len(table):
        raise ValueError(f"{path}: 页表多出 {len(table) - p} 字节")

    out = bytearray()
    off = data_start
    for i, (compressed_size, page_flags) in enumerate(pages):
        dst_size = page_size if i < num_pages - 1 else file_size - i * page_size
        if compressed_size == 0:
            chunk = raw[off:off + dst_size]
            off += dst_size
        else:
            if not (page_flags & FLAG_ZLIB):
                raise ValueError(
                    f"{path}: 第 {i} 页 flags=0x{page_flags:02X}，不是 zlib"
                )
            chunk = zlib.decompress(raw[off:off + compressed_size])
            off += compressed_size
        if len(chunk) != dst_size:
            raise ValueError(
                f"{path}: 第 {i} 页解压 {len(chunk)} != {dst_size}"
            )
        out += chunk

    if len(out) != file_size:
        raise ValueError(f"{path}: 解压总长 {len(out)} != {file_size}")

    return {
        "page_size": page_size,
        "file_size": file_size,
        "dir_offset": dir_offset,
        "flags": flags,
        "data_skip": data_skip,
        "pages": pages,
        "payload": bytes(out),
        "raw_size": len(raw),
    }


def write_epck(payload: bytes, page_size: int = DEFAULT_PAGE_SIZE,
               dir_offset: int = 17, level: int = 9) -> bytes:
    """按 EPCK 分页 zlib 格式重建容器。"""
    compressed_pages = []
    for start in range(0, len(payload), page_size):
        compressed_pages.append(zlib.compress(payload[start:start + page_size], level))

    table = bytearray()
    table += write_compact_int(len(compressed_pages))
    for page in compressed_pages:
        table += write_compact_int(len(page))
        table.append(FLAG_ZLIB)
    table = bytes(table)

    compressed_table = zlib.compress(table, level)

    header = bytearray(EPCK_MAGIC)
    header += struct.pack("<III", page_size, len(payload), dir_offset)
    header.append(FLAG_ZLIB | FLAG_COMPRESSED_TABLES)
    header += struct.pack("<III", len(compressed_table), len(table), len(compressed_table))
    assert len(header) == 29

    return bytes(header) + compressed_table + b"".join(compressed_pages)


# ---------------------------------------------------------------------------
# loc bundle（EPCK 解压后的载荷）
# ---------------------------------------------------------------------------

def parse_loc_bundle(payload: bytes) -> dict:
    """解析 loc bundle 的目录与尾部。"""
    if len(payload) < 20:
        raise ValueError("payload 太短")
    magic, dir_offset, file_size, version, checksum = struct.unpack_from(
        "<IIIII", payload, len(payload) - 20
    )
    if magic != LOC_MAGIC:
        raise ValueError(f"loc bundle magic 异常: 0x{magic:08X}")
    if file_size != len(payload):
        raise ValueError(f"loc bundle size {file_size} != payload {len(payload)}")
    if not (0 <= dir_offset < len(payload) - 20):
        raise ValueError(f"loc bundle dirOffset 越界: 0x{dir_offset:X}")

    count = payload[dir_offset]
    pos = dir_offset + 1
    entries = []
    for _ in range(count):
        name_len = payload[pos]
        pos += 1
        raw_name = payload[pos:pos + name_len]
        pos += name_len
        if not raw_name.endswith(b"\x00"):
            raise ValueError(f"目录项名称没有以 NUL 结尾: {raw_name!r}")
        name = raw_name[:-1].decode("latin1")
        offset, size, unk1, unk2 = struct.unpack_from("<IIII", payload, pos)
        pos += 16
        if offset + size > len(payload):
            raise ValueError(f"目录项越界: {name}")
        entries.append({
            "name": name,
            "offset": offset,
            "size": size,
            "unk1": unk1,
            "unk2": unk2,
        })

    if pos != len(payload) - 20:
        raise ValueError(f"目录解析后位置 {pos} != footer 前 {len(payload) - 20}")

    return {
        "magic": magic,
        "dir_offset": dir_offset,
        "file_size": file_size,
        "version": version,
        "checksum": checksum,
        "entries": entries,
    }


def decode_text_file(data: bytes) -> tuple[str, str]:
    """解出 .cht 文本，并返回 (文本, 原编码标签)。"""
    if data.startswith(b"\xff\xfe"):
        return data.decode("utf-16"), "utf-16"
    return data.decode("utf-16-le"), "utf-16-le"


def encode_text_file(text: str, encoding: str) -> bytes:
    if encoding == "utf-16":
        return text.encode("utf-16")  # 会写入 BOM
    return text.encode("utf-16-le")


def convert_payload(payload: bytes, opencc_config: str) -> tuple[bytes, dict]:
    """只转换 .cht 文本，保持所有偏移/长度/尾部字节不变。"""
    if opencc is None:
        raise RuntimeError("未安装 opencc，请先 pip install opencc")

    converter = opencc.OpenCC(opencc_config)
    bundle = parse_loc_bundle(payload)
    out = bytearray(payload)

    changed_files = []
    file_stats = []
    total_chars = 0
    total_changed = 0
    before_cjk: set[str] = set()
    after_cjk: set[str] = set()

    for entry in bundle["entries"]:
        if not entry["name"].lower().endswith(".cht"):
            continue
        start, size = entry["offset"], entry["size"]
        original = payload[start:start + size]
        text, encoding = decode_text_file(original)
        converted = converter.convert(text)
        for old, new in POST_CORRECTIONS.items():
            converted = converted.replace(old, new)

        diff = sum(1 for a, b in zip(text, converted) if a != b)
        total_chars += len(text)
        total_changed += diff
        before_cjk.update(ch for ch in text if "\u3400" <= ch <= "\u9fff")
        after_cjk.update(ch for ch in converted if "\u3400" <= ch <= "\u9fff")

        encoded = encode_text_file(converted, encoding)
        if len(encoded) != size:
            raise ValueError(
                f"{entry['name']}: 转换后长度 {len(encoded)} != 原长度 {size}，"
                "当前工具只支持等长转换"
            )
        if encoded != original:
            out[start:start + size] = encoded
            changed_files.append(entry["name"])
        file_stats.append({
            "name": entry["name"],
            "chars": len(text),
            "changed_chars": diff,
            "changed": encoded != original,
        })

    new_payload = bytes(out)

    # 目录与尾部必须与原文件逐字节相同
    if new_payload[bundle["dir_offset"]:] != payload[bundle["dir_offset"]:]:
        raise AssertionError("目录/尾部被意外修改")

    stats = {
        "opencc_config": opencc_config,
        "entries": len(bundle["entries"]),
        "changed_files": changed_files,
        "files": file_stats,
        "total_chars": total_chars,
        "total_changed_chars": total_changed,
        "unique_cjk_before": len(before_cjk),
        "unique_cjk_after": len(after_cjk),
        "new_cjk_chars": "".join(sorted(after_cjk - before_cjk)),
        "new_cjk_count": len(after_cjk - before_cjk),
        "checksum": f"0x{bundle['checksum']:08X}",
    }
    return new_payload, stats


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def cmd_extract(args) -> None:
    info = read_epck(args.umd)
    bundle = parse_loc_bundle(info["payload"])
    out_dir = Path(args.out_dir)
    manifest = {
        "source": str(Path(args.umd).resolve()),
        "epck": {k: info[k] for k in ("page_size", "file_size", "dir_offset", "flags")},
        "bundle": {
            "dir_offset": bundle["dir_offset"],
            "version": bundle["version"],
            "checksum": f"0x{bundle['checksum']:08X}",
        },
        "files": [],
    }
    for entry in bundle["entries"]:
        rel = entry["name"].replace("\\", "/")
        target = out_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        data = info["payload"][entry["offset"]:entry["offset"] + entry["size"]]
        target.write_bytes(data)
        manifest["files"].append({
            "name": entry["name"],
            "offset": entry["offset"],
            "size": entry["size"],
            "output": str(target),
        })
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"已解包 {len(bundle['entries'])} 个文件 -> {out_dir}")
    print(f"payload={len(info['payload'])} 字节, 页大小={info['page_size']}")


def cmd_convert(args) -> None:
    info = read_epck(args.umd)
    new_payload, stats = convert_payload(info["payload"], args.opencc)
    new_raw = write_epck(
        new_payload,
        page_size=info["page_size"],
        dir_offset=info["dir_offset"],
    )

    # 自检：重新读取并逐字节比对
    roundtrip = read_epck_bytes(new_raw, source=str(args.out))
    if roundtrip["payload"] != new_payload:
        raise AssertionError("重建后的 EPCK 解压结果与目标 payload 不一致")

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(new_raw)

    stats.update({
        "source": str(Path(args.umd).resolve()),
        "output": str(out_path.resolve()),
        "size_before": len(Path(args.umd).read_bytes()),
        "size_after": len(new_raw),
        "payload_size": len(new_payload),
    })
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(
            json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    print("转换完成")
    print(f"  源文件    : {args.umd}")
    print(f"  输出      : {out_path}  ({len(new_raw)} 字节, 原 {stats['size_before']})")
    print(f"  OpenCC    : {args.opencc}")
    print(f"  改动文件  : {len(stats['changed_files'])}")
    print(f"  改动字符  : {stats['total_changed_chars']} / {stats['total_chars']}")
    print(f"  新增汉字  : {stats['new_cjk_count']} 个（原文本中没有，字体可能缺字）")
    if args.report:
        print(f"  报告      : {args.report}")


def cmd_verify(args) -> None:
    info = read_epck(args.umd)
    bundle = parse_loc_bundle(info["payload"])
    print(f"EPCK   : page={info['page_size']} file={info['file_size']} "
          f"dir={info['dir_offset']} flags=0x{info['flags']:02X}")
    print(f"Bundle : dirOffset=0x{bundle['dir_offset']:X} "
          f"version={bundle['version']} checksum=0x{bundle['checksum']:08X}")
    print(f"Files  : {len(bundle['entries'])}")
    cht = [e for e in bundle["entries"] if e["name"].lower().endswith(".cht")]
    print(f"  .cht : {len(cht)}")
    if args.expect_simplified:
        if args.source:
            if opencc is None:
                raise RuntimeError("未安装 opencc")
            source_info = read_epck(args.source)
            expected, _ = convert_payload(source_info["payload"], args.opencc)
            if expected != info["payload"]:
                raise SystemExit("校验失败：产物与源文件按同一规则转换的结果不一致")
            print("  与源文件转换结果逐字节一致")
        else:
            # 没有源文件时只能检查已知漏转字符；完整校验请传 --source
            residual = 0
            for entry in cht:
                data = info["payload"][entry["offset"]:entry["offset"] + entry["size"]]
                text, _ = decode_text_file(data)
                residual += sum(text.count(ch) for ch in POST_CORRECTIONS)
            print(f"  已知漏转字符残留: {residual}")
            if residual:
                raise SystemExit("校验失败：产物中仍有已知漏转字符")
            print("  提示：加 --source 原文件 可做逐字节一致性校验")
    print("校验通过")


def main() -> None:
    ap = argparse.ArgumentParser(description="SCBL loc-*.umd 繁转简工具")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("extract", help="解包 loc bundle")
    p.add_argument("--umd", required=True)
    p.add_argument("--out-dir", required=True)
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("convert", help="繁 -> 简并重建 EPCK")
    p.add_argument("--umd", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--opencc", default="tw2s",
                   help="OpenCC 配置：tw2s（默认，纯字形）/ t2s / tw2sp（含用词）")
    p.add_argument("--report", default="")
    p.set_defaults(func=cmd_convert)

    p = sub.add_parser("verify", help="校验 EPCK/loc bundle 结构")
    p.add_argument("--umd", required=True)
    p.add_argument("--expect-simplified", action="store_true")
    p.add_argument("--source", default="", help="原始 loc-*.umd，用于逐字节一致性校验")
    p.add_argument("--opencc", default="tw2s")
    p.set_defaults(func=cmd_verify)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
