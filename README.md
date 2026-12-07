<p align="center">
  <img src="docs/banner.jpg" alt="Tom Clancy's Splinter Cell: Blacklist" width="100%">
</p>

# SCBL 简体中文化工具集

《细胞分裂：黑名单》（Tom Clancy's Splinter Cell: Blacklist，2013）官方繁体中文 →
简体的**字形转换**工具链，以及配套的字体、字幕、视频处理脚本。

> **不是翻译**：文本使用 OpenCC `tw2s` 做台湾繁体 → 简体的字形/用词转换，
> 保持原文语义与用词。

本仓库只包含**脚本、自制工具与文档**，不包含游戏本体、原始 UMD、字体或视频文件。

---

## 目录

- [效果与原理](#效果与原理)
- [仓库结构](#仓库结构)
- [环境要求](#环境要求)
- [工具与脚本](#工具与脚本)
  - [一键重建 `build_all.py`](#一键重建-build_allpy)
  - [文本：`convert_loc_umd.py`](#文本convert_loc_umdpy)
  - [字幕：`convert_dialogue_umd.py` / `dialogue_text.py`](#字幕convert_dialogue_umdpy--dialogue_textpy)
  - [字体：`build_font_gfx.py`](#字体build_font_gfxpy)
  - [发布：`build_loose_update.py` / `build_release.py`](#发布build_loose_updatepy--build_releasepy)
  - [字幕编辑器 EXE](#字幕编辑器-exe)
  - [视频：`mp4_to_bik.py` / `bik_to_mp4.py`](#视频mp4_to_bikpy--bik_to_mp4py)
  - [文本清单：`text_manifest.py`](#文本清单text_manifestpy)
- [文本清单](#文本清单)
- [部署](#部署)
- [参考与致谢](#参考与致谢)
- [许可与声明](#许可与声明)

---

## 效果与原理

游戏的语言切换在 `src/SYSTEM/Blacklist.ini` 的 `[Engine.Engine] Language`。
选择 `cht` 后，游戏读取：

| 内容 | 位置 | 处理方式 |
| --- | --- | --- |
| 界面文本（HUD/菜单/提示） | `src/SYSTEM/loc-cht.umd` 内的 `Loc_*.cht` | OpenCC `tw2s` 等长替换 |
| 字幕/对白 | ADV、关卡 UMD 内嵌的 `<Local Version="Chinese Traditional">` XML | 只替换 `Text` 属性 |
| 中文字体 | `dynamicwin.umd` 内的 `Flash/gfx/fonts_cht.gfx` | 汉字用思源黑体 SC 400 重建，拉丁/数字/符号保留原字形 |
| 免责声明视频 | `data/Videos/cht/SC6_Disclaimer.bik` | 解码 → 编辑 → 回封 Bink 1 |

运行时通过 [FusionFix](#参考与致谢) 的松散文件机制加载，**不重打包任何游戏 UMD**：

```
src/SYSTEM/update/Localization/Loc_*.cht
src/SYSTEM/update/Flash/gfx/fonts_cht.gfx
src/SYSTEM/update/UMDs/<archive>.umd        # 整包覆盖字幕
```

视频不经过 update（Bink 直接读磁盘），只能直接替换。

关键技术点（详见 [`工作要点.md`](工作要点.md)）：

- `loc-cht.umd` 是 EPCK 分页压缩的 loc bundle，不是普通资源 UMD；
- GFx `DefineCompactedFont`（tag 1005）的字形坐标 **Y 向下**，`GlobalOffset`
  相对字体容器起点（含 `name\0` 头）；
- 线性归档的字幕条目别名是**裸文件名**，所以 update 只能整包覆盖
  `UMDs/<archive>.umd`，不能按条目建目录；
- `tw2s` **非幂等**（`什么` 再转会变成 `什幺`），字幕源已被就地转换过时只能用
  `collect` 原样收集，不能再跑一遍。

## 仓库结构

```
SCBL/
├─ README.md
├─ 工作要点.md              可复用结论 / SOP
├─ 工作记录.md              逐轮执行日志（命令、哈希、结论）
├─ docs/
│  ├─ banner.jpg
│  ├─ 文本清单.md            .cht 与字幕 UMD 的完整清单
│  ├─ 字幕编辑器使用说明.txt
│  └─ 视频转换说明.txt
├─ script/                  全部脚本
│  ├─ build_all.py          一键流水线
│  ├─ convert_loc_umd.py    界面文本 EPCK 转换
│  ├─ convert_dialogue_umd.py  字幕 UMD 转换（scan/convert/batch/collect）
│  ├─ dialogue_text.py      字幕 XML 明文提取/回封
│  ├─ build_font_gfx.py     思源黑体 → GFX tag 1005
│  ├─ build_loose_update.py 松散文件包
│  ├─ build_release.py      发布包（按游戏目录组织）
│  ├─ mp4_to_bik.py         MP4 → Bink 1
│  ├─ bik_to_mp4.py         Bink → MP4
│  ├─ subtitle_editor.py    字幕表格编辑器（源码）
│  ├─ text_manifest.py      文本清单生成
│  ├─ font_metrics_report.py 原版 9 套字体参数报告
│  ├─ check_font_coverage.py 思源对原版码位的覆盖率
│  └─ *.bat                 拖放入口
└─ out/字幕编辑器/
   └─ SCBL字幕编辑器.exe    独立 EXE（PyInstaller onefile，无控制台）
```

重建所需的游戏原始文件（不随仓库分发）：

```
package/loc/loc-cht.umd           官方繁体本地化
package/font/fonts_cht.gfx        原版中文字体
backup/SplinterCellBlacklist.FusionFix.zip
localization/SourceHanSansSC-VF.ttf   思源黑体（OFL，可自行下载）
```

## 环境要求

- Windows 10/11 64 位
- Python 3.11（3.9+ 亦可）
- `pip install opencc fonttools`（重建 EXE 另需 `pyinstaller`）
- [RAD Video Tools](https://www.radgametools.com/bnkdown.htm)（视频转换）
- [FFmpeg](https://ffmpeg.org/)（视频转换）
- 游戏文件 + [FusionFix](https://github.com/ThirteenAG/WidescreenFixesPack/releases/tag/scb)

脚本默认工具路径（可用环境变量覆盖）：

| 工具 | 默认路径 | 环境变量 |
| --- | --- | --- |
| `radvideo64.exe` | `D:\Software\RADVideo\` | `SCBL_RADVIDEO` |
| `ffmpeg.exe` / `ffprobe.exe` | `D:\Software\Subtitle Edit\ffmpeg\` | `SCBL_FFMPEG` / `SCBL_FFPROBE` |

## 工具与脚本

### 一键重建 `build_all.py`

```powershell
python script\build_all.py `
  --game-root "E:\SteamLibrary\steamapps\common\Tom Clancy's Splinter Cell Blacklist"
```

七个步骤：文本 → 字幕 → 字体 → 字幕明文 → 松散包 → 视频 → 发布包。

跳过参数：`--skip-text` / `--skip-subtitles` / `--skip-fonts` / `--skip-loose` /
`--skip-video` / `--skip-release` / `--no-dialogue-text`。

字幕来源 `--subtitles-source auto|convert|collect`：

- `auto`（默认）：游戏 `src/SYSTEM/update/UMDs` 已有转换结果时原样收集，
  否则对游戏原始 UMD 跑 OpenCC；
- `convert`：强制 OpenCC（仅在 UMD 已还原为官方繁体时使用）；
- `collect`：强制原样收集，不转换。

### 文本：`convert_loc_umd.py`

```powershell
# 解包查看
python script\convert_loc_umd.py extract --umd <游戏>\src\SYSTEM\loc-cht.umd --out-dir temp\loc

# 繁 → 简（等长替换）并重建 EPCK
python script\convert_loc_umd.py convert --umd <游戏>\src\SYSTEM\loc-cht.umd `
  --out temp\build\loc-cht.umd --opencc tw2s --report temp\build\loc.report.json

# 校验（必须与源文件转换结果逐字节一致）
python script\convert_loc_umd.py verify --umd temp\build\loc-cht.umd `
  --source <游戏>\src\SYSTEM\loc-cht.umd --expect-simplified
```

### 字幕：`convert_dialogue_umd.py` / `dialogue_text.py`

```powershell
# 扫描有多少字幕
python script\convert_dialogue_umd.py scan --path "<游戏>\src\SYSTEM\UMDs"

# 官方繁体 → 简体（1:1 等长，原地替换 Text）
python script\convert_dialogue_umd.py batch `
  --src "<游戏>\src\SYSTEM\UMDs" --out-dir temp\build\dialogue_umds `
  --chars temp\build\dialogue_chars.txt --jobs 8

# 已转换目录原样收集（避免二次转换）
python script\convert_dialogue_umd.py collect `
  --src "<游戏>\src\SYSTEM\update\UMDs" --out-dir temp\build\dialogue_umds

# 抽出可编辑的 UTF-8 明文 / 回封
python script\dialogue_text.py extract --src temp\build\dialogue_umds --out localization\dialogue
python script\dialogue_text.py build `
  --src "<游戏>\src\SYSTEM\UMDs" --text-dir localization\dialogue --out-dir temp\build\dialogue_umds
```

### 字体：`build_font_gfx.py`

```powershell
# 混合字体：汉字思源 SC 400，非汉字逐字节保留原字形
python script\build_font_gfx.py build-mixed `
  --font localization\SourceHanSansSC-VF.ttf `
  --template package\font\fonts_cht.gfx `
  --converted-umd temp\build\loc-cht.umd `
  --extra-text temp\build\dialogue_chars.txt `
  --out temp\build\fonts_cht_sc.gfx --weight 400

python script\build_font_gfx.py verify --gfx temp\build\fonts_cht_sc.gfx
```

生成结果是 Scaleform GFx `DefineCompactedFont`（tag 1005）矢量字体：
汉字按原版 CJK 度量（advance 191、中位 176×173）归一化，
拉丁/数字/符号直接复用原字体字形数据块。

### 发布：`build_loose_update.py` / `build_release.py`

```powershell
python script\build_loose_update.py build `
  --umd temp\build\loc-cht.umd --font temp\build\fonts_cht_sc.gfx `
  --original backup\loc-cht.umd --out temp\build\update

python script\build_release.py --clean `
  --video temp\build\video\SC6_Disclaimer.bik --out out\CHS
```

发布包按游戏目录组织：

```
out/CHS/
  游戏根目录/          # 整份合并到游戏根目录
    src/SYSTEM/…       FusionFix + update（文本/字体/字幕）
    data/Videos/cht/SC6_Disclaimer.bik
  编辑源/Dialogue_Text/ 字幕 UTF-8 明文
```

### 字幕编辑器 EXE

`out/字幕编辑器/SCBL字幕编辑器.exe`（11.9 MB，PyInstaller onefile + windowed）：

- 双击后选择 `src\SYSTEM\UMDs`，或把文件夹拖到 exe 上；
- 左侧列出含字幕的 UMD，右侧表格按 `Name / ID / Mood / Text` 编辑；
- 保存即回封该 UMD，首次保存生成 `.umd.bak`；
- 不依赖 Python，复制到任意 Windows 10/11 64 位电脑即可运行；
- 自检：`SCBL字幕编辑器.exe <UMDs 文件夹> --selftest`（结果写同目录
  `subtitle_editor_selftest.txt`）。

源码 `script/subtitle_editor.py`，重建：

```powershell
python -m PyInstaller --noconfirm --clean --onefile --noconsole `
  --name "SCBL字幕编辑器" --distpath "out/字幕编辑器" `
  --workpath temp/pyinstaller --specpath temp/pyinstaller script/subtitle_editor.py
```

### 视频：`mp4_to_bik.py` / `bik_to_mp4.py`

```powershell
# MP4 -> 游戏用 Bink 1（默认去音轨、120 帧）
python script\mp4_to_bik.py SC6_CHS.mp4 --out temp\build\video\SC6_Disclaimer.bik --verify

# Bink -> 可编辑 MP4
python script\bik_to_mp4.py SC6_Disclaimer.bik --out SC6_Disclaimer.mp4
```

也可以直接把文件拖到 `script\mp4转bik.bat` / `script\bik转mp4.bat` 上。

两个脚本都处理了 RAD 工具的老问题：不支持中文路径和 `/` 分隔符、
压缩完成不退出窗口、Bink 1 丢最后一帧；详见
[`docs/视频转换说明.txt`](docs/视频转换说明.txt)。

### 文本清单：`text_manifest.py`

```powershell
python script\text_manifest.py `
  --game-root "<游戏根>" --out docs\文本清单.md
```

## 文本清单

完整清单见 [`docs/文本清单.md`](docs/文本清单.md)，摘要：

| 类别 | 位置 | 数量 |
| --- | --- | ---: |
| 界面文本 | `loc-cht.umd` 内 `Localization\Loc_*.cht` | 14 个（10 个有改动） |
| 字幕条目 | UMD 内 `tempconversationcht.xml` / `tempmapcht.xml` | 260 个 UMD / 273 个条目 |
| 字幕条数 | `<Local Version="Chinese Traditional" Text>` | 130,917 条 |

## 部署

1. 关闭游戏，备份 `src\SYSTEM\dinput8.dll`、`src\SYSTEM\scripts`、
   `src\SYSTEM\update`、`data\Videos\cht\SC6_Disclaimer.bik`；
2. 把 `out\CHS\游戏根目录` 下的 `src` 与 `data` 合并到游戏根目录；
3. `src\SYSTEM\Blacklist.ini` 的 `[Engine.Engine] Language` 改为 `cht`；
4. 启动游戏检查菜单 / HUD / 字幕 / 免责声明；
5. 回滚：恢复备份，`Language` 改回 `int`。

注意：

- Ultimate ASI Loader 必须是 **`dinput8.dll`**（本工具链的发布包已改名），
  `version.dll` 形式在本机不加载 ASI，update 目录不生效；
- 不要覆盖游戏原始 UMD（`loc-cht.umd`、`dynamicwin.umd`、`UMDs\*.umd`）；
- 视频只能直接替换 `data\Videos\cht\SC6_Disclaimer.bik`，update 覆盖不到。

## 参考与致谢

| 项目 | 用途 | 链接 |
| --- | --- | --- |
| Fusion Fix（ThirteenAG） | 松散文件加载（`ResolveOverride`）、ASI | https://github.com/ThirteenAG/WidescreenFixesPack/releases/tag/scb |
| Ultimate ASI Loader | `dinput8.dll` 代理 | 含于 FusionFix release |
| OpenCC | 繁 → 简（`tw2s`） | https://github.com/BYVoid/OpenCC |
| 思源黑体 SC（Adobe） | 简体汉字字形 | https://github.com/adobe-fonts/source-han-sans |
| Scaleform GFx SDK | tag 1005 字体格式参考 | https://github.com/ramisp2020/Autodesk-Scaleform-GFx-SDK |
| RAD Video Tools | Bink 编解码 | https://www.radgametools.com/bnkdown.htm |
| FFmpeg | 视频转码 | https://ffmpeg.org |
| splinter-cell-blacklist-tool | 早期 EPCK/GFX 回写参考 | https://github.com/Charles2404200/splinter-cell-blacklist-tool |
| UEViewer `UnUbisoft.cpp` | EPCK 格式参考 | https://github.com/gildor2/UEViewer |

## 许可与声明

- 本项目脚本与文档可自由使用、修改；第三方组件遵循各自许可
  （FusionFix、OpenCC、思源黑体 OFL、RAD Video Tools、FFmpeg）。
- 游戏《Tom Clancy's Splinter Cell: Blacklist》及其文本、字体、视频版权归
  Ubisoft 所有。本仓库**不包含**任何游戏原始文件；请自行从正版游戏提取。
- 本项目仅用于个人学习与本地化研究，请勿用于商业用途。
