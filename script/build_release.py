#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
SCBL 简体发布包构建器（手动部署）
==================================

把构建产物整理成 `out/CHS`，`游戏根目录` 子目录按游戏安装目录组织，
整份合并到游戏根目录即可（手动部署）：

  out/CHS/
    README_安装说明.txt
    FusionFix_来源与许可.txt
    manifest.json / SHA256SUMS.txt
    游戏根目录/                     # 整份合并到游戏安装目录
      src/SYSTEM/
        dinput8.dll            # FusionFix 的 version.dll 改名
        scripts/SplinterCellBlacklist.FusionFix.asi
        scripts/SplinterCellBlacklist.FusionFix.ini
        update/
          Localization/Loc_*.cht
          Flash/gfx/fonts_cht.gfx    # 汉字思源 SC 400 + 原拉丁/数字/符号
          UMDs/<archive>.umd        # 整包覆盖转换后的字幕 UMD（按关卡区分）
          Data/...                  # FusionFix 自带
          difficultyconfiguration.ini
      data/Videos/cht/SC6_Disclaimer.bik   # 简体免责声明视频（Bink 1）
    编辑源/
      Dialogue_Text/                 # 字幕明文（编辑源，运行期不读）

来源：
  * FusionFix release scb（version.dll 改名为 dinput8.dll + ASI + update 默认文件）
  * temp/build/update（.cht、混合字体、字幕 UMD 整包）
  * temp/build/video/SC6_Disclaimer.bik（mp4_to_bik.py 回封的 Bink 1）

用法：
    python script/build_release.py --out out\CHS --clean
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import tempfile
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FUSIONFIX = ROOT / "backup" / "SplinterCellBlacklist.FusionFix.zip"
DEFAULT_UPDATE = ROOT / "temp" / "build" / "update"
DEFAULT_DIALOGUE_TEXT = ROOT / "localization" / "dialogue"
DEFAULT_VIDEO = ROOT / "temp" / "build" / "video" / "SC6_Disclaimer.bik"
GAME_DIR = "游戏根目录"          # 整份合并到游戏安装目录
EXTRA_DIR = "编辑源"             # 非运行期文件
VIDEO_REL = Path("data") / "Videos" / "cht" / "SC6_Disclaimer.bik"
VERSION = "1.1"
DATE = date.today().isoformat()


README = r"""SCBL 官方繁体 -> 简体 发布包
=====================================

版本：{version}
日期：{date}

目录结构
--------
本包按**游戏安装目录**组织：`游戏根目录` 就是游戏根目录的一个子集。

  out/CHS/
    游戏根目录/                          <- 整份合并到游戏安装目录
      src/SYSTEM/...                     文本/字体/字幕（FusionFix update）
      data/Videos/cht/SC6_Disclaimer.bik 简体免责声明视频
    编辑源/Dialogue_Text/                字幕 UTF-8 明文（运行期不读）
    README_安装说明.txt
    FusionFix_来源与许可.txt
    manifest.json / SHA256SUMS.txt

内容
----
本包把《细胞分裂：黑名单》官方繁体中文（loc-cht.umd）转换为简体。
`fonts_cht.gfx` 的汉字用思源黑体 SC 400 重建，拉丁字符/数字/符号保留游戏原字体；
`fonts_int.gfx`、`gfxfontlib.gfx` 不覆盖，游戏原文件保持不变。
文本是纯字形转换（OpenCC tw2s），不翻译。

文本/字体/字幕通过松散文件（FusionFix update）加载，不替换、不重打包任何游戏 UMD：

  src/SYSTEM/update/Localization/Loc_*.cht
  src/SYSTEM/update/Flash/gfx/fonts_cht.gfx
  src/SYSTEM/update/UMDs/<archive>.umd

字幕按关卡整包覆盖：游戏打开 `UMDs\<archive>.umd` 时由 update 目录命中同名文件，
直接挂载转换后的归档。线性归档里的文件名是裸名（`tempconversationcht.xml`），
不存在按条目建目录的可用覆盖路径。

免责声明视频**不在** update 机制内：它由 Bink SDK 直接读磁盘，所以直接替换
`data\Videos\cht\SC6_Disclaimer.bik`（见下）。

手动安装
--------
1. 关闭游戏。
2. 备份游戏目录中将被覆盖/新增的内容：
     src\SYSTEM\dinput8.dll                      （如果已存在）
     src\SYSTEM\scripts\                         （如果已存在）
     src\SYSTEM\update\                          （如果已存在）
     data\Videos\cht\SC6_Disclaimer.bik          （原版免责声明视频）
3. 把本包 `游戏根目录` 下的 `src` 与 `data` **合并**到游戏根目录：
     游戏根目录\src   -> <游戏根>\src
     游戏根目录\data  -> <游戏根>\data
   会写入：
     src\SYSTEM\dinput8.dll
     src\SYSTEM\scripts\SplinterCellBlacklist.FusionFix.asi
     src\SYSTEM\scripts\SplinterCellBlacklist.FusionFix.ini
     src\SYSTEM\update\Localization\Loc_*.cht
     src\SYSTEM\update\Flash\gfx\fonts_cht.gfx
     src\SYSTEM\update\UMDs\<archive>.umd
     src\SYSTEM\update\Data\...（FusionFix 自带）
     data\Videos\cht\SC6_Disclaimer.bik（简体视频）
   已存在的 `update\Data` 与 `update\difficultyconfiguration.ini` 保留，不要删除。
4. 编辑游戏 `src\SYSTEM\Blacklist.ini`，把 `[Engine.Engine]` 下的
   `Language=int` 改为 `Language=cht`（已经是 cht 则不改）。
5. 启动游戏，检查菜单 / HUD / 字幕 / 免责声明视频。

免责声明视频
------------
原文件：`data\Videos\cht\SC6_Disclaimer.bik`
新文件：Bink 1（魔数 `BIKi`）、1280×720、30fps、120 帧、无音轨，与原件参数一致。

update 不能覆盖它：视频由 Bink SDK 的 `BinkOpen` 直接按磁盘路径打开，
不经过游戏 `FFileManager`；update 根 `src\SYSTEM\update` 也拼不到游戏根的
`data\Videos`。因此这里是**直接替换原文件**，务必先备份。
回滚：恢复备份的 `SC6_Disclaimer.bik`。

注意事项
--------
* Ultimate ASI Loader 必须是 `dinput8.dll`（本包已改名）；旧的 `version.dll`
  形式在本机不会加载 ASI，`update` 目录不生效。
* 不要覆盖游戏原始 UMD：`src\SYSTEM\loc-cht.umd`、`src\SYSTEM\UMDs\*.umd`、
  `src\SYSTEM\dynamicwin.umd` 都保持原样。
* 回滚：恢复第 2 步备份的 `dinput8.dll` / `scripts` / `update` /
  `SC6_Disclaimer.bik`，并把 `Blacklist.ini` 的 `Language` 改回 `int`。

字幕编辑
--------
编辑源\Dialogue_Text 是 273 个 UTF-8 分关卡明文，运行期不读取。
修改后运行：
  python script\dialogue_text.py build ^
    --src "<游戏根>\src\SYSTEM\UMDs" ^
    --text-dir localization\dialogue ^
    --out-dir temp\build\dialogue_umds
再重新生成 update 下的字幕 UMD（build_loose_update.py）。

视频重新回封
------------
编辑好的 MP4 可用 `script\mp4转bik.bat`（拖放）或
`python script\mp4_to_bik.py 输入.mp4 --out temp\build\video\SC6_Disclaimer.bik`
回封为 Bink 1，再重新生成发布包。

验证与排错
----------
* 文本不生效：确认 FusionFix 的 dinput8.dll 与 scripts/...asi 已复制；
  文件在 src\SYSTEM\update\Localization\；Language=cht。
* 字体不生效/上下颠倒：确认 update\Flash\gfx\fonts_cht.gfx 为新版
  （汉字 SC 400、按原版度量归一化）；拉丁/数字使用游戏原字体，不要覆盖
  `fonts_int.gfx`、`gfxfontlib.gfx`。
* 字幕不生效：确认 update\UMDs\<archive>.umd 是转换后的整包文件；
  游戏请求的归档名必须与 update 下的文件名一致。
* 视频不生效：确认替换的是 `data\Videos\cht\SC6_Disclaimer.bik`（不是 update），
  文件头为 `BIKi`。

文件校验
--------
见 manifest.json 与 SHA256SUMS.txt。

第三方
------
* Fusion Fix：ThirteenAG / WidescreenFixesPack，release tag scb。
* OpenCC：BYVoid/OpenCC，tw2s 词典。
* 思源黑体 SC VF：Adobe / Google，SIL Open Font License。
* Scaleform GFx SDK：字体格式参考（Autodesk）。
* RAD Video Tools：Epic Games / RAD Game Tools，Bink 编解码。
"""


FUSIONFIX_NOTE = """Fusion Fix 来源
================
仓库：https://github.com/ThirteenAG/WidescreenFixesPack
发布：https://github.com/ThirteenAG/WidescreenFixesPack/releases/tag/scb
分析提交：a1add6a7abe6be979dd18f90adc1b104279a75c6
release 资产：SplinterCellBlacklist.FusionFix.zip（8,266,614 B）
SHA-256：e7ab5a39f4861e90f1ea56c6f63321823f4d20b154977f563af3a4e34f5feb44

本包把 release 的 version.dll 改名为 dinput8.dll（本机实测 version.dll 代理不加载 ASI；
游戏导入 DINPUT8.dll，loader 导出 DirectInput8Create），
scripts/SplinterCellBlacklist.FusionFix.asi、
scripts/SplinterCellBlacklist.FusionFix.ini 以及 update 默认文件原样整合；
FusionFix 的版权与许可归其作者所有。若你已有 FusionFix，先备份现有 scripts/update，
再合并本包的文件。
"""


DIALOGUE_TEXT_README = """SCBL 字幕明文（编辑源）
========================

本目录是 ADV/关卡 UMD 内嵌字幕的 UTF-8 明文，文件名：

  tempconversationcht.xml   ADV/菜单/大厅
  tempmapcht.xml            关卡/地图

运行期游戏不读这些 UTF-8 明文，而是读 update 下整包覆盖的 UMD：

  update\\UMDs\\<archive>.umd

修改流程：

1. 编辑对应 XML 的 Text="..."；
2. 在项目根运行：
     python script\\dialogue_text.py build ^
       --src "<游戏根>\\src\\SYSTEM\\UMDs" ^
       --text-dir localization\\dialogue ^
       --out-dir temp\\build\\dialogue_umds
3. 重新生成松散包（build_loose_update.py），把
   temp\\build\\update\\UMDs\\<archive>.umd 覆盖到游戏 update 目录。

注意：同一个条目名存在于所有关卡，不能用一个 update\\tempmapcht.xml
覆盖全部关卡，必须按 UMD 原文件名整包覆盖。
"""


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def copytree(src: Path, dst: Path) -> None:
    shutil.copytree(src, dst, dirs_exist_ok=True)


def build(args):
    fusionfix = Path(args.fusionfix)
    update = Path(args.update)
    for p in (fusionfix, update):
        if not p.exists():
            raise SystemExit(f"缺少输入: {p}")

    out = Path(args.out)
    if out.exists() and args.clean:
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)

    # 游戏根目录：发布包按游戏安装目录组织，整份合并即可
    game = out / GAME_DIR
    system = game / "src" / "SYSTEM"

    with tempfile.TemporaryDirectory(prefix="scbl_ff_") as tmp:
        with zipfile.ZipFile(fusionfix) as z:
            z.extractall(tmp)
        ff_system = Path(tmp) / "src" / "SYSTEM"
        if not ff_system.exists():
            raise SystemExit("FusionFix zip 结构异常：缺少 src/SYSTEM")
        copytree(ff_system, system)
        # 本机实测：Ultimate ASI Loader 以 version.dll 代理时游戏不加载 ASI；
        # 改名 dinput8.dll（游戏导入 DINPUT8.dll，loader 导出 DirectInput8Create）后正常。
        ff_version = system / "version.dll"
        if ff_version.exists():
            ff_version.rename(system / "dinput8.dll")

    # 覆盖松散文件：Localization / Flash / UMDs（原包路径）
    for rel in ("Localization", "Flash", "UMDs"):
        src = update / rel
        if not src.exists():
            raise SystemExit(f"松散包缺少 {src}")
        copytree(src, system / "update" / rel)

    # 免责声明视频：直接替换 data\Videos\cht\SC6_Disclaimer.bik（update 覆盖不到）
    video_src = Path(args.video) if args.video else None
    video_ok = bool(video_src and video_src.exists())
    if video_ok:
        video_dst = game / VIDEO_REL
        video_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(video_src, video_dst)
    else:
        print(f"! 缺少视频 {video_src}，发布包将不含免责声明视频")

    # 分关卡字幕明文（UTF-8），作为编辑源随包分发，运行期不读它。
    dialogue_text = Path(args.dialogue_text)
    if dialogue_text.exists():
        target = out / EXTRA_DIR / "Dialogue_Text"
        target.mkdir(parents=True, exist_ok=True)
        for p in dialogue_text.rglob("*"):
            if p.is_file():
                rel = p.relative_to(dialogue_text)
                dst = target / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, dst)
        (target / "README_明文说明.txt").write_text(DIALOGUE_TEXT_README,
                                                    encoding="utf-8-sig")

    (out / "README_安装说明.txt").write_text(
        README.format(version=VERSION, date=DATE), encoding="utf-8-sig"
    )
    (out / "FusionFix_来源与许可.txt").write_text(FUSIONFIX_NOTE, encoding="utf-8-sig")

    files = []
    for p in sorted(out.rglob("*")):
        if p.is_file() and p.name not in ("manifest.json", "SHA256SUMS.txt"):
            files.append({
                "path": p.relative_to(out).as_posix(),
                "size": p.stat().st_size,
                "sha256": sha256(p),
            })
    manifest = {
        "name": "SCBL CHS",
        "version": VERSION,
        "date": DATE,
        "install": "manual",
        "game_dir": GAME_DIR,
        "video": {
            "included": video_ok,
            "path": (Path(GAME_DIR) / VIDEO_REL).as_posix(),
        },
        "loose": "FusionFix update: Localization + Flash + UMDs/<archive>.umd",
        "files": files,
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (out / "SHA256SUMS.txt").open("w", encoding="utf-8", newline="\n") as f:
        for item in files:
            f.write(f"{item['sha256']} *{item['path']}\n")

    print(f"发布包: {out}")
    print(f"  文件数: {len(files)}")
    for key in ("src/SYSTEM/dinput8.dll", "src/SYSTEM/scripts/SplinterCellBlacklist.FusionFix.asi",
                "src/SYSTEM/update/Flash/gfx/fonts_cht.gfx",
                VIDEO_REL.as_posix()):
        p = game / key
        print(f"  {GAME_DIR}/{key}: {p.stat().st_size if p.exists() else 'MISSING'} B")


def main():
    ap = argparse.ArgumentParser(description="构建 SCBL CHS 发布包（手动部署）")
    ap.add_argument("--fusionfix", default=str(DEFAULT_FUSIONFIX))
    ap.add_argument("--update", default=str(DEFAULT_UPDATE))
    ap.add_argument("--dialogue-text", default=str(DEFAULT_DIALOGUE_TEXT),
                    help="字幕明文源目录（dialogue_text.py extract 的输出）")
    ap.add_argument("--video", default=str(DEFAULT_VIDEO),
                    help="已回封的 Bink 1 免责声明视频（mp4_to_bik.py 的输出）")
    ap.add_argument("--out", default=str(ROOT / "out" / "CHS"))
    ap.add_argument("--clean", action="store_true")
    args = ap.parse_args()
    build(args)


if __name__ == "__main__":
    main()
