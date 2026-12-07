#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
SCBL UMD 内嵌字幕/对白 繁 -> 简 转换工具
========================================

黑名单的字幕并不全在 loc-cht.umd 里。过场/关卡 UMD 的数据段内嵌了
UTF-16LE 的对白 XML，例如：

    <Local Version ="English"  Text="Tracker signature is reading clear." />
    <Local Version ="Chinese Traditional" Text="跟蹤器信號很清楚。" />
    ... 17 种语言 ...

游戏按 Blacklist.ini 的 Language 选择对应的 <Local Version=...>。
`Loc_*.cht` 只覆盖 HUD/菜单等 UI 文本，所以只改 loc-cht.umd 时字幕仍是繁体。

本工具在 EPCK 解压后的 payload 里按字节定位
`<Local ... Version="Chinese Traditional" ... Text="...">`，
只替换 Text 的值，保持 UTF-16 字节长度不变（OpenCC tw2s 为 1:1），
再用原 page_size 重新封装 EPCK。因此：

* 所有 offset / size / 资源目录都不变；
* 可以用 FusionFix 的 update\UMDs\<name>.umd 松散覆盖（若生效），
  也可以直接替换游戏目录里的 UMD。

用法
----
    # 扫描（不改文件）
    python script/convert_dialogue_umd.py scan ^
        --path "E:\...\src\SYSTEM\UMDs" --jobs 8

    # 单个 UMD
    python script/convert_dialogue_umd.py convert ^
        --umd "E:\...\UMDs\ADV_01.umd" ^
        --out temp\build\dialogue_umds\ADV_01.umd ^
        --report temp\build\ADV_01.dialogue.json

    # 批量：只输出有改动的 UMD，并汇总字体需要的字符集
    python script/convert_dialogue_umd.py batch ^
        --src "E:\...\src\SYSTEM\UMDs" ^
        --out-dir temp\build\dialogue_umds ^
        --chars temp\build\dialogue_chars.txt ^
        --report temp\build\dialogue.report.json --jobs 8

依赖：Python 3.9+、opencc（pip install opencc）。
"""

from __future__ import annotations

import argparse
import json
import html
import re
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import convert_loc_umd as loc  # noqa: E402

try:
    import opencc
except ImportError:  # pragma: no cover
    opencc = None

POST_CORRECTIONS = loc.POST_CORRECTIONS
LOCAL_NEEDLE = "<Local".encode("utf-16-le")
TAG_END = b">\x00"
VERSION_RE = re.compile(r'\bVersion\s*=\s*(["\'])\s*Chinese Traditional\s*\1', re.I)
TEXT_RE = re.compile(r'\bText\s*=\s*(["\'])(.*?)\1', re.I | re.S)

_converter = None


def get_converter(config: str = "tw2s"):
    global _converter
    if _converter is None:
        if opencc is None:
            raise RuntimeError("未安装 opencc：pip install opencc")
        _converter = opencc.OpenCC(config)
    return _converter


def find_text_spans(payload: bytes) -> list[dict]:
    """返回所有 Chinese Traditional 的 Text 值区间（payload 字节偏移）。"""
    spans = []
    pos = 0
    n = len(payload)
    while True:
        i = payload.find(LOCAL_NEEDLE, pos)
        if i < 0:
            break
        pos = i + len(LOCAL_NEEDLE)
        end = payload.find(TAG_END, i, min(n, i + 16384))
        if end < 0:
            continue
        tag_bytes = payload[i:end + 2]
        if len(tag_bytes) & 1:
            continue
        try:
            tag = tag_bytes.decode("utf-16-le")
        except UnicodeDecodeError:
            continue
        if not VERSION_RE.search(tag):
            continue
        m = TEXT_RE.search(tag)
        if not m:
            continue
        value = m.group(2)
        start = i + m.start(2) * 2
        raw = payload[start:start + len(value.encode("utf-16-le"))]
        if raw != value.encode("utf-16-le"):
            continue
        spans.append({
            "tag_start": i,
            "value_start": start,
            "value_len": len(raw),
            "text": value,
        })
    return spans


def convert_payload(payload: bytes, config: str = "tw2s") -> tuple[bytes, dict]:
    conv = get_converter(config)
    spans = find_text_spans(payload)
    out = bytearray(payload)
    changed = []
    failures = []
    chars: set[str] = set()
    total_changed_chars = 0
    for span in spans:
        original = span["text"]
        converted = conv.convert(original)
        for old, new in POST_CORRECTIONS.items():
            converted = converted.replace(old, new)
        chars.update(html.unescape(converted))
        if converted == original:
            continue
        old_b = original.encode("utf-16-le")
        new_b = converted.encode("utf-16-le")
        if len(old_b) != len(new_b):
            failures.append({
                "value_start": span["value_start"],
                "original": original[:80],
                "converted": converted[:80],
                "old_bytes": len(old_b),
                "new_bytes": len(new_b),
            })
            continue
        out[span["value_start"]:span["value_start"] + len(old_b)] = new_b
        total_changed_chars += sum(1 for a, b in zip(original, converted) if a != b)
        changed.append({
            "value_start": span["value_start"],
            "original": original[:120],
            "converted": converted[:120],
        })
    stats = {
        "spans": len(spans),
        "changed_spans": len(changed),
        "changed_chars": total_changed_chars,
        "failure_count": len(failures),
        "failures": failures[:50],
        "changed_sample": changed[:10],
    }
    return bytes(out), stats, chars


def _process(args: tuple[str, str, str, str | None]) -> dict:
    path_s, out_dir_s, config, report_s = args
    path = Path(path_s)
    info = loc.read_epck(path)
    new_payload, stats, chars = convert_payload(info["payload"], config)
    result = {
        "name": path.name,
        "size_before": len(info["payload"]),
        "size_after": len(new_payload),
        "spans": stats["spans"],
        "changed_spans": stats["changed_spans"],
        "changed_chars": stats["changed_chars"],
        "failure_count": stats["failure_count"],
        "failures": stats["failures"][:5],
        "changed": new_payload != info["payload"],
        "chars": "".join(sorted(chars)),
    }
    if result["changed"]:
        if len(new_payload) != len(info["payload"]):
            raise AssertionError(f"{path.name}: payload 长度变化")
        out = Path(out_dir_s) / path.name
        out.parent.mkdir(parents=True, exist_ok=True)
        packed = loc.write_epck(new_payload, page_size=info["page_size"],
                                dir_offset=info["dir_offset"])
        out.write_bytes(packed)
        check = loc.read_epck(out)
        if check["payload"] != new_payload:
            raise AssertionError(f"{path.name}: EPCK 回读不一致")
        result["compressed_size"] = len(packed)
    if report_s:
        Path(report_s).write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                  encoding="utf-8")
    return result


def cmd_scan(args):
    root = Path(args.path)
    paths = [root] if root.is_file() else sorted(root.glob("*.umd"))
    if args.filter:
        paths = [p for p in paths if re.search(args.filter, p.name, re.I)]
    total_spans = total_changed = total_chars = 0
    hits = 0
    for p in paths:
        try:
            info = loc.read_epck(p)
        except Exception as exc:  # noqa: BLE001
            print(f"跳过 {p.name}: {exc}")
            continue
        spans = find_text_spans(info["payload"])
        if not spans:
            continue
        conv = get_converter("tw2s")
        changed = 0
        chars = 0
        for s in spans:
            c = conv.convert(s["text"])
            for old, new in POST_CORRECTIONS.items():
                c = c.replace(old, new)
            if c != s["text"]:
                changed += 1
                chars += sum(1 for a, b in zip(s["text"], c) if a != b)
        hits += 1
        total_spans += len(spans)
        total_changed += changed
        total_chars += chars
        print(f"{p.name}: {len(spans)} spans, {changed} changed, {chars} chars")
    print(f"合计: {hits} 个 UMD, {total_spans} 条, {total_changed} 条有改动, "
          f"{total_chars} 字符")


def cmd_convert(args):
    result = _process((str(Path(args.umd).resolve()), str(Path(args.out).parent),
                       args.opencc, args.report))
    print(json.dumps({k: v for k, v in result.items() if k != "chars"},
                     ensure_ascii=False, indent=2))
    if result["changed"]:
        print(f"输出: {args.out}")


def cmd_batch(args):
    src = Path(args.src)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = sorted(src.glob("*.umd"))
    if args.filter:
        paths = [p for p in paths if re.search(args.filter, p.name, re.I)]
    all_chars: set[str] = set()
    results = []
    with ProcessPoolExecutor(max_workers=args.jobs) as ex:
        futs = {ex.submit(_process, (str(p.resolve()), str(out_dir.resolve()),
                                     args.opencc, None)): p for p in paths}
        for k, fut in enumerate(as_completed(futs), 1):
            p = futs[fut]
            try:
                r = fut.result()
            except Exception as exc:  # noqa: BLE001
                print(f"失败 {p.name}: {exc}")
                results.append({"name": p.name, "error": str(exc)})
                continue
            all_chars.update(r.pop("chars"))
            results.append(r)
            if r["changed_spans"]:
                print(f"HIT {p.name}: {r['changed_spans']}/{r['spans']} spans, "
                      f"{r['changed_chars']} chars")
            if k % 50 == 0:
                print(f"... {k}/{len(paths)}")
    chars_path = Path(args.chars)
    chars_path.parent.mkdir(parents=True, exist_ok=True)
    chars = "".join(sorted(all_chars))
    chars_path.write_text(chars, encoding="utf-8")
    changed = [r for r in results if r.get("changed")]
    report = {
        "opencc_config": args.opencc,
        "umd_scanned": len(paths),
        "umd_changed": len(changed),
        "spans_total": sum(r.get("spans", 0) for r in results),
        "spans_changed": sum(r.get("changed_spans", 0) for r in results),
        "chars_changed": sum(r.get("changed_chars", 0) for r in results),
        "failure_count": sum(r.get("failure_count", 0) for r in results),
        "char_set_size": len(chars),
        "files": results,
    }
    if args.report:
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    print("=" * 60)
    print(f"扫描 {len(paths)} 个 UMD，改动 {len(changed)} 个；"
          f"{report['spans_changed']}/{report['spans_total']} 条字幕，"
          f"{report['chars_changed']} 字符；字体字符集 {len(chars)}")
    print(f"输出目录: {out_dir}")
    print(f"字符集: {chars_path}")


def cmd_collect(args):
    """原样收集已转换好的字幕 UMD（不再跑 OpenCC）。

    用途：如果游戏 `src/SYSTEM/UMDs` 已被之前的就地部署替换成简体，
    再跑 `batch` 会把“什么”二次转换成“什幺”（tw2s 非幂等）。
    此时以已转换目录（如游戏 `src/SYSTEM/update/UMDs`）为源，
    只挑出真正含 Chinese Traditional 字幕的 UMD 原样复制。
    """
    src = Path(args.src)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = sorted(src.glob("*.umd"))
    if args.filter:
        paths = [p for p in paths if re.search(args.filter, p.name, re.I)]
    copied, skipped = [], []
    for p in paths:
        try:
            info = loc.read_epck(p)
        except Exception as exc:  # noqa: BLE001
            skipped.append({"name": p.name, "reason": str(exc)})
            continue
        spans = find_text_spans(info["payload"])
        if not spans:
            skipped.append({"name": p.name, "reason": "没有字幕 span"})
            continue
        shutil.copy2(p, out_dir / p.name)
        copied.append({"name": p.name, "spans": len(spans), "size": p.stat().st_size})
        if len(copied) % 50 == 0:
            print(f"... {len(copied)}")
    if args.chars:
        chars: set[str] = set()
        for item in copied:
            info = loc.read_epck(out_dir / item["name"])
            for s in find_text_spans(info["payload"]):
                chars.update(s["text"])
        cp = Path(args.chars)
        cp.parent.mkdir(parents=True, exist_ok=True)
        cp.write_text("".join(sorted(chars)), encoding="utf-8")
        print(f"字符集: {cp}（{len(chars)}）")
    if args.report:
        Path(args.report).write_text(json.dumps(
            {"mode": "collect", "src": str(src), "umd_total": len(paths),
             "umd_collected": len(copied), "skipped": skipped,
             "files": copied}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("=" * 60)
    print(f"收集 {len(copied)}/{len(paths)} 个字幕 UMD（未转换）")
    print(f"输出目录: {out_dir}")


def main():
    ap = argparse.ArgumentParser(description="SCBL UMD 内嵌字幕 繁->简")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("scan", help="扫描有多少 Chinese Traditional 字幕")
    p.add_argument("--path", required=True, help="UMD 文件或目录")
    p.add_argument("--filter", default="", help="文件名正则过滤")
    p.add_argument("--opencc", default="tw2s")
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("convert", help="转换单个 UMD")
    p.add_argument("--umd", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--opencc", default="tw2s")
    p.add_argument("--report", default="")
    p.set_defaults(func=cmd_convert)

    p = sub.add_parser("batch", help="批量转换目录下所有 UMD")
    p.add_argument("--src", required=True, help="UMD 目录（游戏 src/SYSTEM/UMDs）")
    p.add_argument("--out-dir", required=True, help="只输出有改动的 UMD")
    p.add_argument("--chars", default=r"temp\build\dialogue_chars.txt")
    p.add_argument("--report", default="")
    p.add_argument("--filter", default="")
    p.add_argument("--opencc", default="tw2s")
    p.add_argument("--jobs", type=int, default=8)
    p.set_defaults(func=cmd_batch)

    p = sub.add_parser("collect", help="原样收集已转换的 UMD（不跑 OpenCC）")
    p.add_argument("--src", required=True,
                   help="已转换目录，如游戏 src/SYSTEM/update/UMDs")
    p.add_argument("--out-dir", required=True)
    p.add_argument("--chars", default="")
    p.add_argument("--report", default="")
    p.add_argument("--filter", default="")
    p.set_defaults(func=cmd_collect)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
