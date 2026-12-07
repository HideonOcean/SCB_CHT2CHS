#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
文本清单生成器
==============

扫描 `loc-cht.umd` 与字幕 UMD，输出一份 Markdown 清单：

* 界面文本：`loc-cht.umd` 里的 `.cht` 文件（文件名/大小/行数）；
* 字幕文本：哪些 UMD 内含 `tempconversationcht.xml` / `tempmapcht.xml`，
  各自有多少条 `Version="Chinese Traditional"` 字幕。

用法
----
    python script\text_manifest.py ^
      --game-root "E:\SteamLibrary\steamapps\common\Tom Clancy's Splinter Cell Blacklist" ^
      --out docs\文本清单.md

    # 也可以只扫发布包里的 UMD：
    python script\text_manifest.py --loc-umd package\loc\loc-cht.umd ^
      --umd-dir "out\CHS\游戏根目录\src\SYSTEM\update\UMDs" --out docs\文本清单.md
"""

from __future__ import annotations

import argparse
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import convert_loc_umd as loc  # noqa: E402
import dialogue_text as dt  # noqa: E402

SUBTITLE_ENTRIES = {"tempconversationcht.xml", "tempmapcht.xml"}
LOCAL_RE = re.compile(r'Version\s*=\s*["\']\s*Chinese Traditional', re.I)


def scan_loc(loc_umd: Path) -> list[dict]:
    info = loc.read_epck(loc_umd)
    bundle = loc.parse_loc_bundle(info["payload"])
    rows = []
    for e in bundle["entries"]:
        name = e["name"]
        data = info["payload"][e["offset"]:e["offset"] + e["size"]]
        if name.lower().endswith(".cht"):
            text = data.decode("utf-16", "ignore")
            lines = [ln for ln in text.splitlines() if ln.strip() and "=" in ln]
            rows.append({"name": name, "size": e["size"],
                         "lines": len(lines), "chars": len(text)})
        elif name.lower().endswith((".int", ".ids")):
            rows.append({"name": name, "size": e["size"], "lines": -1, "chars": -1})
    return rows


def scan_umd(path_str: str) -> dict:
    path = Path(path_str)
    try:
        info = loc.read_epck(path)
        parsed = dt.parse_linear(info["payload"])
        names = [e["name"] for e in parsed["entries"]
                 if e["name"].lower() in SUBTITLE_ENTRIES]
    except Exception as exc:  # noqa: BLE001
        return {"name": path.name, "error": str(exc), "entries": []}
    findings = []
    for name in names:
        try:
            text = dt.decode_text(dt.extract_entry(info["payload"], name))
        except Exception:  # noqa: BLE001
            continue
        n = len(LOCAL_RE.findall(text))
        if n:
            findings.append({"entry": name, "rows": n})
    return {"name": path.name, "size": path.stat().st_size, "entries": findings}


def main():
    ap = argparse.ArgumentParser(description="生成 SCBL 文本清单")
    ap.add_argument("--game-root", default="", help="游戏根目录")
    ap.add_argument("--loc-umd", default="", help="loc-cht.umd 路径")
    ap.add_argument("--umd-dir", default="", help="字幕 UMD 目录")
    ap.add_argument("--update-dir", default="",
                    help="可选：发布包 update 目录，用于标注哪些 .cht 已打包")
    ap.add_argument("--out", default="docs/文本清单.md")
    ap.add_argument("--jobs", type=int, default=8)
    args = ap.parse_args()

    game = Path(args.game_root) if args.game_root else None
    loc_umd = Path(args.loc_umd) if args.loc_umd else (
        game / "src" / "SYSTEM" / "loc-cht.umd" if game else None)
    umd_dir = Path(args.umd_dir) if args.umd_dir else (
        game / "src" / "SYSTEM" / "UMDs" if game else None)
    if not loc_umd or not loc_umd.exists():
        raise SystemExit("缺少 loc-cht.umd：用 --loc-umd 或 --game-root 指定")
    if not umd_dir or not umd_dir.exists():
        raise SystemExit("缺少 UMD 目录：用 --umd-dir 或 --game-root 指定")

    print(f"loc: {loc_umd}")
    print(f"UMD: {umd_dir}")
    loc_rows = scan_loc(loc_umd)
    cht = [r for r in loc_rows if r["name"].lower().endswith(".cht")]
    other = [r for r in loc_rows if r not in cht]

    umd_paths = sorted(umd_dir.glob("*.umd"))
    print(f"扫描 {len(umd_paths)} 个 UMD …")
    results = []
    with ProcessPoolExecutor(max_workers=args.jobs) as ex:
        for i, r in enumerate(ex.map(scan_umd, [str(p) for p in umd_paths]), 1):
            if r.get("entries"):
                results.append(r)
            if i % 100 == 0:
                print(f"  … {i}/{len(umd_paths)}")

    total_rows = sum(e["rows"] for r in results for e in r["entries"])
    total_entries = sum(len(r["entries"]) for r in results)

    lines = []
    lines.append("# 文本清单")
    lines.append("")
    lines.append("> 由 `script/text_manifest.py` 生成。行数指该文件内")
    lines.append("> `Version=\"Chinese Traditional\"` 的 `<Local Text>` 条数。")
    lines.append("")
    lines.append("## 一、界面文本（`src/SYSTEM/loc-cht.umd`）")
    lines.append("")
    lines.append(f"`loc-cht.umd` 共 {len(loc_rows)} 个条目："
                 f"{len(cht)} 个 `.cht`（繁体界面文本）、"
                 f"{len(other)} 个 `.int` / `.ids`（英文与 LocID 映射，不转换）。")
    lines.append("")
    upd = Path(args.update_dir) if args.update_dir else None
    packaged = {p.name.lower() for p in upd.glob("*.cht")} if upd and upd.exists() else set()

    lines.append("| 文件 | 大小 (B) | 非空行 | 发布包 |")
    lines.append("| --- | ---: | ---: | :---: |")
    for r in sorted(cht, key=lambda x: x["name"]):
        base = r["name"].replace("\\", "/").rsplit("/", 1)[-1]
        mark = "✓" if not upd else ("✓" if base.lower() in packaged else "")
        lines.append(f"| `{base}` | {r['size']:,} | {r['lines']:,} | {mark} |")
    lines.append("")
    if upd:
        lines.append(f"其中 **{len(packaged)}** 个文件有实际改动并打进发布包；"
                     "其余为未变或空文件。")
        lines.append("")
    lines.append("> 发布包通过 FusionFix `update/Localization/<同名文件>` 覆盖这些条目（原文件在 "
                 "`loc-cht.umd` 内，路径为 `Localization\\<同名文件>`）。")
    lines.append("")
    lines.append("## 二、字幕文本（UMD 内嵌 XML）")
    lines.append("")
    lines.append(f"共 **{len(results)}** 个 UMD、**{total_entries}** 个字幕条目、"
                 f"**{total_rows:,}** 条对白。")
    lines.append("")
    lines.append("| # | UMD | 内含条目 | 条数 |")
    lines.append("| ---: | --- | --- | ---: |")
    for i, r in enumerate(sorted(results, key=lambda x: x["name"]), 1):
        ents = " + ".join(f"`{e['entry']}`" for e in r["entries"])
        rows = " + ".join(f"{e['rows']:,}" for e in r["entries"])
        lines.append(f"| {i} | `{r['name']}` | {ents} | {rows} |")
    lines.append("")
    lines.append("## 三、发布包对应关系")
    lines.append("")
    lines.append("- 界面文本：`游戏根目录/src/SYSTEM/update/Localization/*.cht`")
    lines.append("- 字幕：`游戏根目录/src/SYSTEM/update/UMDs/<同名 UMD>`（整包覆盖）")
    lines.append("- 编辑源：`编辑源/Dialogue_Text/<UMD 名>/<条目名>.xml`")
    lines.append("")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"写出 {out}（{len(results)} 个 UMD，{total_rows:,} 条字幕）")


if __name__ == "__main__":
    main()
