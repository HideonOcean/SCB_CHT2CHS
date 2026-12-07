#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
SCBL 繁转简：FusionFix 松散文件（update）打包器
================================================

背景
----
ThirteenAG 的 Splinter Cell Blacklist Fusion Fix 通过 Ultimate ASI Loader 的
overload 目录读取松散文件：
    游戏 src/SYSTEM/update/<UMD 内部路径>
其 FileManager.ixx 的 ResolveOverride() 会在所有归档（loc-<lang>.umd、
dynamicflash.umd、dynamicwin.umd、UMDs\\*.umd）之前检查 update 目录。
因此可以**不重打包 UMD**，直接把转换后的 .cht 和思源字体放进 update：

    update/Localization/Loc_*.cht
    update/Flash/gfx/fonts_cht.gfx

本脚本从已转换的 loc-cht.umd 抽取 .cht（默认只取有变化的），
并复制思源字体，生成可直接合并到游戏 src/SYSTEM/update 的目录/zip。

前提
----
* 安装 Fusion Fix（dinput8.dll + scripts/SplinterCellBlacklist.FusionFix.asi）；
* 游戏 src/SYSTEM/Blacklist.ini 的 [Engine.Engine] Language=cht；
* 不要把 FusionFix 自带的 update/Data、update/difficultyconfiguration.ini 覆盖掉。

用法
----
    python script/build_loose_update.py build ^
      --umd temp\build\loc-cht.umd ^
      --font temp\build\fonts_cht_sc.gfx ^
      --original backup\loc-cht.umd ^
      --out temp\build\update ^
      --zip temp\build\SCBL_zh_loose_update.zip
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import convert_loc_umd as loc


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_cht_map(umd: Path) -> dict[str, bytes]:
    info = loc.read_epck(umd)
    bundle = loc.parse_loc_bundle(info["payload"])
    out = {}
    for e in bundle["entries"]:
        if e["name"].lower().endswith(".cht"):
            out[e["name"]] = info["payload"][e["offset"]:e["offset"] + e["size"]]
    return out


def cmd_build(args):
    converted = load_cht_map(Path(args.umd))
    original = {}
    if args.original and Path(args.original).exists():
        original = load_cht_map(Path(args.original))

    out = Path(args.out)
    if out.exists() and args.clean:
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)

    written = []
    for name, data in sorted(converted.items()):
        if args.only_changed and name in original and original[name] == data:
            continue
        rel = name.replace("\\", "/")
        target = out / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        written.append({
            "path": rel,
            "size": len(data),
            "sha256": sha256(data),
            "changed": name not in original or original[name] != data,
        })

    font_src = Path(args.font)
    if not font_src.exists():
        raise SystemExit(f"缺少字体: {font_src}")
    font_dst = out / "Flash" / "gfx" / "fonts_cht.gfx"
    font_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(font_src, font_dst)
    font_data = font_dst.read_bytes()
    written.append({
        "path": "Flash/gfx/fonts_cht.gfx",
        "size": len(font_data),
        "sha256": sha256(font_data),
        "changed": True,
    })

    if args.font_int and Path(args.font_int).exists():
        int_dst = out / "Flash" / "gfx" / "fonts_int.gfx"
        shutil.copy2(args.font_int, int_dst)
        int_data = int_dst.read_bytes()
        written.append({
            "path": "Flash/gfx/fonts_int.gfx",
            "size": len(int_data),
            "sha256": sha256(int_data),
            "changed": True,
        })

    if args.font_lib and Path(args.font_lib).exists():
        lib_dst = out / "Flash" / "gfx" / "gfxfontlib.gfx"
        shutil.copy2(args.font_lib, lib_dst)
        lib_data = lib_dst.read_bytes()
        written.append({
            "path": "Flash/gfx/gfxfontlib.gfx",
            "size": len(lib_data),
            "sha256": sha256(lib_data),
            "changed": True,
        })

    # 字幕：线性归档把条目名直接交给 FFileManagerLinear（别名就是
    # `tempconversationcht.xml` 这种裸文件名），所以按条目名建目录的
    # `update\UMDs\<archive>.umd\<entry>` 永远不会被请求到。
    # 唯一能按关卡区分、且被 ResolveOverride 命中的路径，是整包覆盖：
    #     update\UMDs\<archive>.umd
    # 游戏打开该归档时请求 `UMDs\<archive>.umd`，命中 update 后直接挂载新包。
    dialogue_dir = Path(args.dialogue_umd_dir) if args.dialogue_umd_dir else None
    if not dialogue_dir or not dialogue_dir.exists():
        raise SystemExit(f"缺少字幕 UMD 目录: {dialogue_dir}（先跑 convert_dialogue_umd.py batch）")
    if dialogue_dir.exists():
        umd_out = out / "UMDs"
        umd_out.mkdir(parents=True, exist_ok=True)
        for umd_path in sorted(dialogue_dir.glob("*.umd")):
            data = umd_path.read_bytes()
            target = umd_out / umd_path.name
            target.write_bytes(data)
            written.append({
                "path": f"UMDs/{umd_path.name}",
                "size": len(data),
                "sha256": sha256(data),
                "changed": True,
            })

    readme = out / "README_简体松散文件.txt"
    readme.write_text(
        "SCBL 繁转简 —— FusionFix 松散文件包\n"
        "====================================\n\n"
        "前提：已安装 Splinter Cell Blacklist Fusion Fix（dinput8.dll 与\n"
        "src/SYSTEM/scripts/SplinterCellBlacklist.FusionFix.asi）。\n\n"
        "安装：\n"
        "1. 把本目录（update）里的内容合并到游戏的 src/SYSTEM/update/；\n"
        "   不要删除 FusionFix 自带的 update/Data 和 update/difficultyconfiguration.ini。\n"
        "2. 编辑 src/SYSTEM/Blacklist.ini，把 [Engine.Engine] 下的 Language=int 改成 Language=cht。\n"
        "3. 启动游戏，检查菜单/字幕/HUD。\n\n"
        "本包内容：\n"
        "  Localization/Loc_*.cht       转换后的简体文本（覆盖 loc-cht.umd 内的同名文件）\n"
        "  Flash/gfx/fonts_cht.gfx      汉字用思源 SC 400，拉丁/数字/符号保留原字体\n"
        "  UMDs/<archive>.umd          整包覆盖转换后的字幕 UMD（按关卡区分）\n\n"
        "回滚：删除 update/Localization、update/Flash/gfx 与 update/UMDs 即可；\n"
        "      游戏原始 UMD（loc-cht/dynamicwin/UMDs）完全不需要改动。\n",
        encoding="utf-8",
    )

    manifest = {
        "umd": str(Path(args.umd).resolve()),
        "original": str(Path(args.original).resolve()) if args.original else "",
        "font": str(font_src.resolve()),
        "out": str(out.resolve()),
        "only_changed": bool(args.only_changed),
        "files": written,
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    if args.zip:
        zip_path = Path(args.zip)
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
            for p in sorted(out.rglob("*")):
                if p.is_file():
                    z.write(p, p.relative_to(out.parent))
        print(f"zip: {zip_path} ({zip_path.stat().st_size} B)")

    print(f"松散文件包: {out}")
    for f in written:
        print(f"  {f['path']}  {f['size']} B  {f['sha256'][:16]}")
    print(f"共 {len(written)} 个文件")


def main():
    ap = argparse.ArgumentParser(description="FusionFix update 松散文件打包器")
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("build")
    p.add_argument("--umd", required=True, help="已转换的 loc-cht.umd")
    p.add_argument("--font", required=True, help="新 fonts_cht.gfx")
    p.add_argument("--font-int", default="",
                   help="可选：新 fonts_int.gfx；默认不覆盖，保留游戏原样")
    p.add_argument("--font-lib", default="",
                   help="可选：新 gfxfontlib.gfx；默认不覆盖，保留游戏原样")
    p.add_argument("--dialogue-umd-dir", default=r"temp\build\dialogue_umds",
                   help="已转换的字幕 UMD 目录；整包复制到 update\\UMDs\\<archive>.umd")
    p.add_argument("--original", default=r"backup\loc-cht.umd",
                   help="原始 loc-cht.umd，用于只挑有变化的 .cht")
    p.add_argument("--out", required=True, help="输出 update 目录")
    p.add_argument("--zip", default="", help="可选：输出 zip")
    p.add_argument("--only-changed", action="store_true", default=True)
    p.add_argument("--all", dest="only_changed", action="store_false")
    p.add_argument("--clean", action="store_true", default=True)
    p.set_defaults(func=cmd_build)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
