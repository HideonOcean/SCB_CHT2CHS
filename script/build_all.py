#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
SCBL 简体化：固化工作链路
=========================

一条命令重建全部产物：

  1. loc-cht.umd      繁 -> 简
  2. UMD 内嵌字幕     繁 -> 简（tempconversationcht.xml / tempmapcht.xml）
  3. fonts_cht.gfx    汉字用思源 SC 400，拉丁/数字/符号保留原字体
  4. localization/dialogue  字幕 UTF-8 明文（编辑源）
  5. temp/build/update      松散文件包（含 update/UMDs/<archive>.umd）
  6. temp/build/video/SC6_Disclaimer.bik  免责声明视频 MP4 -> Bink 1
  7. out/CHS                发布包（按游戏目录组织）

用法：
    python script\build_all.py ^
      --game-root "E:\SteamLibrary\steamapps\common\Tom Clancy's Splinter Cell Blacklist"

字幕来源：默认 auto——游戏 `src/SYSTEM/update/UMDs` 已有转换结果时原样收集
（tw2s 非幂等，重复转换会把“什么”变成“什幺”）；没有时才对游戏原始 UMDs 跑 OpenCC。
可显式指定 `--subtitles-source convert|collect`。

常用跳过：
    --skip-text        不重转 loc-cht（复用 temp/build/loc-cht.umd）
    --skip-subtitles   不重转 UMD 字幕（复用 temp/build/dialogue_umds）
    --skip-fonts       不重建字体（复用现有 gfx）
    --skip-video       不重转免责声明视频（复用 temp/build/video/SC6_Disclaimer.bik）
    --skip-release     不重建 out/CHS
    --no-dialogue-text 不重抽 localization/dialogue
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "script"
BUILD = ROOT / "temp" / "build"


def run(name: str, args: list[str]):
    print("\n" + "=" * 70)
    print(f"[{name}] " + " ".join(str(a) for a in args))
    print("=" * 70, flush=True)
    subprocess.run([sys.executable, *args], cwd=str(ROOT), check=True)


def main():
    ap = argparse.ArgumentParser(description="SCBL 简体化全链路构建")
    ap.add_argument("--game-root", required=True)
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--opencc", default="tw2s")
    ap.add_argument("--skip-text", action="store_true")
    ap.add_argument("--skip-subtitles", action="store_true")
    ap.add_argument("--subtitles-source", choices=["auto", "convert", "collect"],
                    default="auto",
                    help="字幕来源：convert=从游戏 UMDs 跑 OpenCC；"
                         "collect=原样收集游戏 update/UMDs 里已转换的 UMD；"
                         "auto=update/UMDs 存在时 collect，否则 convert")
    ap.add_argument("--skip-fonts", action="store_true")
    ap.add_argument("--skip-loose", action="store_true")
    ap.add_argument("--skip-video", action="store_true")
    ap.add_argument("--skip-release", action="store_true")
    ap.add_argument("--no-dialogue-text", action="store_true")
    ap.add_argument("--video-mp4",
                    default=str(ROOT / "out" / "视频修改" / "SC6_CHS.mp4"),
                    help="免责声明视频源 MP4（mp4_to_bik.py 回封为 Bink 1）")
    args = ap.parse_args()

    game = Path(args.game_root)
    system = game / "src" / "SYSTEM"
    loc_src = system / "loc-cht.umd"
    umds = system / "UMDs"
    loc_out = BUILD / "loc-cht.umd"
    dialogue_out = BUILD / "dialogue_umds"
    chars = BUILD / "dialogue_chars.txt"
    font_cht = BUILD / "fonts_cht_sc.gfx"
    update_dir = BUILD / "update"
    release = ROOT / "out" / "CHS"
    dialogue_text = ROOT / "localization" / "dialogue"

    if not loc_src.exists():
        raise SystemExit(f"找不到 {loc_src}")
    if not umds.exists():
        raise SystemExit(f"找不到 {umds}")

    BUILD.mkdir(parents=True, exist_ok=True)

    if not args.skip_text:
        run("1/7 文本", [
            str(SCRIPT / "convert_loc_umd.py"), "convert",
            "--umd", str(loc_src), "--out", str(loc_out),
            "--opencc", args.opencc,
            "--report", str(BUILD / "loc-cht.report.json"),
        ])
        run("1/7 文本校验", [
            str(SCRIPT / "convert_loc_umd.py"), "verify",
            "--umd", str(loc_out), "--source", str(loc_src),
            "--expect-simplified",
        ])

    if not args.skip_subtitles:
        # 游戏 src/SYSTEM/UMDs 可能已被就地替换成简体；tw2s 非幂等，
        # 再跑一次会把“什么”变成“什幺”。有已转换的 update/UMDs 时原样收集。
        converted = system / "update" / "UMDs"
        mode = args.subtitles_source
        if mode == "auto":
            mode = "collect" if any(converted.glob("*.umd")) else "convert"
        if mode == "collect":
            print(f"\n字幕来源：{converted}（已转换，原样收集，不再跑 OpenCC）")
            run("2/7 字幕收集", [
                str(SCRIPT / "convert_dialogue_umd.py"), "collect",
                "--src", str(converted), "--out-dir", str(dialogue_out),
                "--chars", str(chars),
                "--report", str(BUILD / "dialogue.report.json"),
            ])
        else:
            print(f"\n字幕来源：{umds}（原始繁体，跑 OpenCC）")
            run("2/7 字幕 UMD", [
                str(SCRIPT / "convert_dialogue_umd.py"), "batch",
                "--src", str(umds), "--out-dir", str(dialogue_out),
                "--chars", str(chars),
                "--report", str(BUILD / "dialogue.report.json"),
                "--opencc", args.opencc, "--jobs", str(args.jobs),
            ])

    if not args.skip_fonts:
        run("3/7 中文字体（混合）", [
            str(SCRIPT / "build_font_gfx.py"), "build-mixed",
            "--font", str(ROOT / "localization" / "SourceHanSansSC-VF.ttf"),
            "--template", str(ROOT / "package" / "font" / "fonts_cht.gfx"),
            "--converted-umd", str(loc_out),
            "--extra-text", str(chars),
            "--out", str(font_cht), "--weight", "400",
            "--report", str(BUILD / "fonts_cht_mixed.report.json"),
        ])
        run("3/7 中文字体校验", [
            str(SCRIPT / "build_font_gfx.py"), "verify", "--gfx", str(font_cht),
        ])

    if not args.no_dialogue_text:
        run("4/7 字幕明文", [
            str(SCRIPT / "dialogue_text.py"), "extract",
            "--src", str(dialogue_out), "--out", str(dialogue_text),
        ])

    if not args.skip_loose:
        run("5/7 松散包", [
            str(SCRIPT / "build_loose_update.py"), "build",
            "--umd", str(loc_out), "--font", str(font_cht),
            "--original", str(ROOT / "backup" / "loc-cht.umd"),
            "--out", str(update_dir),
        ])

    video_bik = BUILD / "video" / "SC6_Disclaimer.bik"
    if not args.skip_video:
        mp4 = Path(args.video_mp4)
        if mp4.exists():
            run("6/7 免责视频", [
                str(SCRIPT / "mp4_to_bik.py"), str(mp4),
                "--out", str(video_bik), "--verify",
            ])
        else:
            print(f"\n! 跳过视频：找不到 {mp4}")

    if not args.skip_release:
        run("7/7 发布包", [
            str(SCRIPT / "build_release.py"), "--clean",
            "--dialogue-text", str(dialogue_text),
            "--video", str(video_bik),
            "--out", str(release),
        ])

    print("\n" + "=" * 70)
    print("构建完成：")
    for p in (loc_out, font_cht, update_dir, release):
        print(f"  {p} ({'存在' if p.exists() else '缺失'})")
    print("=" * 70)


if __name__ == "__main__":
    main()
