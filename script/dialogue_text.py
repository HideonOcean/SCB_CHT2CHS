#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
SCBL 字幕 XML 的“明文编辑 + 回封 UMD”工具
==========================================

背景
----
字幕并不是 loc-cht.umd 里的 .cht，而是每个 ADV/关卡 UMD（FFileManagerLinear
归档）中的一个命名文件：

    tempconversationcht.xml   （UTF-16LE + BOM，<ConversationMap> ...）

同一个文件名出现在所有 UMD 里，所以不能像 update\Localization\*.cht 那样
放一个 `update\tempconversationcht.xml` 覆盖全部关卡（会互相串台）。
FusionFix 的 update 机制只能整包覆盖 `update\UMDs\<name>.umd`。

本工具把每个 UMD 里的 `tempconversationcht.xml` 抽成可读的 UTF-8 明文，
编辑后再回封到对应 UMD，支持文本长度变化（重建线性归档的 file table /
chunk 布局并重新压缩 EPCK）。运行期仍然使用 `update\UMDs\<name>.umd`。

用法
----
    # 1) 抽取明文（每个 UMD 一个目录）
    python script\dialogue_text.py extract ^
      --src "E:\...\src\SYSTEM\UMDs" ^
      --out localization\dialogue ^
      --pattern ADV_*.umd

    # 2) 编辑 localization\dialogue\<umd_stem>\tempconversationcht.xml

    # 3) 回封（只输出有变化的 UMD）
    python script\dialogue_text.py build ^
      --src "E:\...\src\SYSTEM\UMDs" ^
      --text-dir localization\dialogue ^
      --out-dir temp\build\dialogue_umds

说明
----
* 明文是 UTF-8（无 BOM）；回封时自动加 UTF-16LE BOM；
* 只重建目标 UMD 的 `tempconversationcht.xml` 条目，其他条目的数据顺序、
  hash、名称、alias 不变；
* EPCK 使用原 page_size（UMD 通常是 131072）。
"""

from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import convert_loc_umd as loc  # noqa: E402

DEFAULT_ENTRIES = ("tempconversationcht.xml", "tempmapcht.xml")


def read_string(buf: bytes, pos: int) -> tuple[str, int]:
    length, pos = loc.read_compact_int(buf, pos)
    if length < 0:
        n = -length
        raw = buf[pos:pos + n * 2]
        pos += n * 2
        text = raw.decode("utf-16-le", "replace")
    else:
        raw = buf[pos:pos + length]
        pos += length
        text = raw.decode("latin1", "replace")
    return text.rstrip("\x00"), pos


def write_string(text: str) -> bytes:
    raw = text.encode("latin1") + b"\x00"
    return loc.write_compact_int(len(raw)) + raw


def parse_linear(payload: bytes) -> dict:
    pos = 0
    version, pos = read_string(payload, pos)
    count, pos = loc.read_compact_int(payload, pos)
    entries = []
    for _ in range(count):
        h = struct.unpack_from("<i", payload, pos)[0]
        pos += 4
        name, pos = read_string(payload, pos)
        alias, pos = read_string(payload, pos)
        size, pos = loc.read_compact_int(payload, pos)
        entries.append({"hash": h, "name": name, "alias": alias, "size": size})
    seq_count, pos = loc.read_compact_int(payload, pos)
    sequences = []
    for _ in range(seq_count):
        h = struct.unpack_from("<i", payload, pos)[0]
        pos += 4
        chunk_count, pos = loc.read_compact_int(payload, pos)
        chunks = []
        for _ in range(chunk_count):
            off, pos = loc.read_compact_int(payload, pos)
            unk, pos = loc.read_compact_int(payload, pos)
            size, pos = loc.read_compact_int(payload, pos)
            chunks.append({"offset": off, "unk": unk, "size": size})
        sequences.append({"hash": h, "chunks": chunks})
    data_start = ((pos + 0x1FFFF) // 0x20000) * 0x20000
    return {
        "version": version,
        "entries": entries,
        "sequences": sequences,
        "data_start": data_start,
    }


def read_chunks(payload: bytes, parsed: dict) -> list[list[bytes]]:
    pos = parsed["data_start"]
    out = []
    for seq in parsed["sequences"]:
        chunks = []
        for ch in seq["chunks"]:
            size = ch["size"]
            chunks.append(payload[pos:pos + size])
            pos += size
        out.append(chunks)
    return out


def find_entry(parsed: dict, name: str) -> dict:
    for e in parsed["entries"]:
        if e["name"] == name:
            return e
    raise KeyError(name)


def extract_entry(payload: bytes, name: str) -> bytes:
    parsed = parse_linear(payload)
    entry = find_entry(parsed, name)
    chunks = read_chunks(payload, parsed)
    buf = bytearray(entry["size"])
    for seq, seq_chunks in zip(parsed["sequences"], chunks):
        if seq["hash"] != entry["hash"]:
            continue
        for ch, data in zip(seq["chunks"], seq_chunks):
            off = ch["offset"]
            end = min(entry["size"], off + len(data))
            if off < entry["size"]:
                buf[off:end] = data[:end - off]
    return bytes(buf)


def patch_entry(payload: bytes, name: str, new_data: bytes) -> bytes:
    parsed = parse_linear(payload)
    entry = find_entry(parsed, name)
    target = entry["hash"]
    chunks = read_chunks(payload, parsed)

    new_sequences = []
    replaced = False
    for seq, seq_chunks in zip(parsed["sequences"], chunks):
        if seq["hash"] != target:
            new_sequences.append((seq, seq_chunks))
            continue
        if replaced:
            continue
        unk = seq["chunks"][0]["unk"] if seq["chunks"] else 0
        new_sequences.append(({
            "hash": target,
            "chunks": [{"offset": 0, "unk": unk, "size": len(new_data)}],
        }, [new_data]))
        replaced = True
    if not replaced:
        raise KeyError(f"sequence for {name} not found")

    # 更新 entry.size
    for e in parsed["entries"]:
        if e["hash"] == target and e["name"] == name:
            e["size"] = len(new_data)

    table = bytearray()
    table += write_string(parsed["version"])
    table += loc.write_compact_int(len(parsed["entries"]))
    for e in parsed["entries"]:
        table += struct.pack("<i", e["hash"])
        table += write_string(e["name"])
        table += write_string(e["alias"])
        table += loc.write_compact_int(e["size"])
    table += loc.write_compact_int(len(new_sequences))
    for seq, _data in new_sequences:
        table += struct.pack("<i", seq["hash"])
        table += loc.write_compact_int(len(seq["chunks"]))
        for ch in seq["chunks"]:
            table += loc.write_compact_int(ch["offset"])
            table += loc.write_compact_int(ch["unk"])
            table += loc.write_compact_int(ch["size"])

    aligned = ((len(table) + 0x1FFFF) // 0x20000) * 0x20000
    table += b"\x00" * (aligned - len(table))
    out = bytearray(table)
    for _seq, data in new_sequences:
        for chunk in data:
            out += chunk
    return bytes(out)


def encode_text(text: str) -> bytes:
    if text.startswith("\ufeff"):
        text = text[1:]
    return b"\xff\xfe" + text.encode("utf-16-le")


def decode_text(data: bytes) -> str:
    if data.startswith(b"\xff\xfe"):
        return data[2:].decode("utf-16-le")
    return data.decode("utf-16-le")


def entry_names(value: str) -> list[str]:
    return [x.strip() for x in value.split(",") if x.strip()]


def cmd_extract(args):
    src = Path(args.src)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    paths = sorted(src.glob(args.pattern))
    names = entry_names(args.entries)
    count = 0
    for path in paths:
        try:
            info = loc.read_epck(path)
        except Exception:  # noqa: BLE001
            continue
        for name in names:
            try:
                data = extract_entry(info["payload"], name)
            except Exception:  # noqa: BLE001
                continue
            text = decode_text(data)
            target = out / path.stem / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(text.encode("utf-8"))
            count += 1
    print(f"已抽取 {count} 个字幕 XML 到 {out}")


def cmd_build(args):
    src = Path(args.src)
    text_dir = Path(args.text_dir)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    names = entry_names(args.entries)
    count = 0
    changed = 0
    for sub in sorted(p for p in text_dir.iterdir() if p.is_dir()):
        umd_path = src / (sub.name + ".umd")
        if not umd_path.exists():
            continue
        info = loc.read_epck(umd_path)
        payload = info["payload"]
        changed_any = False
        sizes = []
        for name in names:
            xml_path = sub / name
            if not xml_path.exists():
                continue
            count += 1
            new_data = encode_text(xml_path.read_bytes().decode("utf-8-sig"))
            old_data = extract_entry(payload, name)
            if new_data == old_data:
                continue
            payload = patch_entry(payload, name, new_data)
            if extract_entry(payload, name) != new_data:
                raise AssertionError(f"{umd_path.name}/{name}: 回读条目不一致")
            changed_any = True
            sizes.append(f"{name} {len(old_data)}->{len(new_data)}")
        if not changed_any:
            continue
        packed = loc.write_epck(payload, page_size=info["page_size"],
                                dir_offset=info["dir_offset"])
        target = out_dir / umd_path.name
        target.write_bytes(packed)
        changed += 1
        print(f"BUILD {umd_path.name}: " + ", ".join(sizes))
    print(f"检查 {count} 个明文，输出 {changed} 个 UMD 到 {out_dir}")


def main():
    ap = argparse.ArgumentParser(description="SCBL 字幕 XML 明文抽取/回封")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("extract", help="从 UMD 抽取明文 XML")
    p.add_argument("--src", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--entries", default=",".join(DEFAULT_ENTRIES),
                   help="UMD 内的字幕文件名，逗号分隔")
    p.add_argument("--pattern", default="*.umd")
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("build", help="把明文 XML 回封到 UMD")
    p.add_argument("--src", required=True, help="游戏 UMDs 目录（原始/未修改）")
    p.add_argument("--text-dir", required=True, help="extract 输出的目录")
    p.add_argument("--out-dir", required=True)
    p.add_argument("--entries", default=",".join(DEFAULT_ENTRIES),
                   help="UMD 内的字幕文件名，逗号分隔")
    p.set_defaults(func=cmd_build)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
