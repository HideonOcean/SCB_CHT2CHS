#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
UMD 容器读写（EPCK 分页容器 + 线性归档）
=========================================

从 `convert_loc_umd.py` / `dialogue_text.py` 中抽出的**纯 I/O** 部分，
供 `subtitle_editor.py` 使用；不包含任何繁简转换逻辑。

* EPCK：UE1/2 FCompactIndex 页表 + zlib 分页；
* 线性归档：version + 文件表 + sequences/chunks，数据按 128 KiB 对齐。
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

EPCK_MAGIC = b"EPCK"
FLAG_ZLIB = 0x01
FLAG_COMPRESSED_TABLES = 0x80
DEFAULT_PAGE_SIZE = 65536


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

    p = 0
    num_pages, p = read_compact_int(table, p)
    expected_pages = (file_size + page_size - 1) // page_size
    if num_pages != expected_pages:
        raise ValueError(f"{path}: 页数 {num_pages} != 期望 {expected_pages}")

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
            raise ValueError(f"{path}: 第 {i} 页解压 {len(chunk)} != {dst_size}")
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
# 线性归档（资源 UMD 的 payload）
# ---------------------------------------------------------------------------

def read_string(buf: bytes, pos: int) -> tuple[str, int]:
    length, pos = read_compact_int(buf, pos)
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
    return write_compact_int(len(raw)) + raw


def parse_linear(payload: bytes) -> dict:
    pos = 0
    version, pos = read_string(payload, pos)
    count, pos = read_compact_int(payload, pos)
    entries = []
    for _ in range(count):
        h = struct.unpack_from("<i", payload, pos)[0]
        pos += 4
        name, pos = read_string(payload, pos)
        alias, pos = read_string(payload, pos)
        size, pos = read_compact_int(payload, pos)
        entries.append({"hash": h, "name": name, "alias": alias, "size": size})
    seq_count, pos = read_compact_int(payload, pos)
    sequences = []
    for _ in range(seq_count):
        h = struct.unpack_from("<i", payload, pos)[0]
        pos += 4
        chunk_count, pos = read_compact_int(payload, pos)
        chunks = []
        for _ in range(chunk_count):
            off, pos = read_compact_int(payload, pos)
            unk, pos = read_compact_int(payload, pos)
            size, pos = read_compact_int(payload, pos)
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

    for e in parsed["entries"]:
        if e["hash"] == target and e["name"] == name:
            e["size"] = len(new_data)

    table = bytearray()
    table += write_string(parsed["version"])
    table += write_compact_int(len(parsed["entries"]))
    for e in parsed["entries"]:
        table += struct.pack("<i", e["hash"])
        table += write_string(e["name"])
        table += write_string(e["alias"])
        table += write_compact_int(e["size"])
    table += write_compact_int(len(new_sequences))
    for seq, _data in new_sequences:
        table += struct.pack("<i", seq["hash"])
        table += write_compact_int(len(seq["chunks"]))
        for ch in seq["chunks"]:
            table += write_compact_int(ch["offset"])
            table += write_compact_int(ch["unk"])
            table += write_compact_int(ch["size"])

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
