# SCBL 简体中文化工具集

[English](README.md) | **简体中文**

《细胞分裂：黑名单》（Tom Clancy's Splinter Cell: Blacklist，2013）官方繁体中文 →
简体的配套工具：字体重建、字幕编辑、视频转换，以及文本清单与说明文档。

> 文本的繁 → 简转换使用 [OpenCC](https://github.com/BYVoid/OpenCC) 的 `tw2s` 配置完成，
> 不是翻译；转换脚本不在本仓库内分发。

本仓库只包含脚本、自制工具与文档，不包含游戏本体、原始 UMD、字体或视频文件。

---

## 目录

- [仓库结构](#仓库结构)
- [环境要求](#环境要求)
- [字体工具](#字体工具)
- [字幕编辑器](#字幕编辑器)
- [视频转换](#视频转换)
- [文本清单](#文本清单)
- [部署](#部署)
- [参考与致谢](#参考与致谢)
- [许可与声明](#许可与声明)

## 仓库结构

```
SCBL/
├─ README.md                 English
├─ README.zh-CN.md           本文件（简体中文）
├─ docs/
│  ├─ 文本清单.md            .cht 与字幕 UMD 的清单（表格）
│  ├─ 字幕编辑器使用说明.txt
│  └─ 视频转换说明.txt
├─ script/
│  ├─ build_font_gfx.py     思源黑体 → Scaleform GFx tag 1005
│  ├─ font_metrics_report.py 原版 9 套字体参数报告
│  ├─ check_font_coverage.py 思源对原版码位的覆盖率
│  ├─ umd_io.py             UMD（EPCK + 线性归档）读写
│  ├─ subtitle_editor.py    字幕表格编辑器（源码）
│  ├─ mp4_to_bik.py         MP4 → Bink 1
│  ├─ bik_to_mp4.py         Bink → MP4
│  └─ *.bat                 拖放入口
└─ out/字幕编辑器/
   └─ SCBL字幕编辑器.exe    独立 EXE（PyInstaller onefile，无控制台）
```

## 环境要求

- Windows 10/11 64 位
- Python 3.11（3.9+ 亦可）
- `pip install fonttools`（重建 EXE 另需 `pyinstaller`）
- [RAD Video Tools](https://www.radgametools.com/bnkdown.htm)（视频转换）
- [FFmpeg](https://ffmpeg.org/)（视频转换）
- 游戏文件 + [FusionFix](https://github.com/ThirteenAG/WidescreenFixesPack/releases/tag/scb)

脚本默认工具路径（可用环境变量覆盖）：

| 工具 | 默认路径 | 环境变量 |
| --- | --- | --- |
| `radvideo64.exe` | `D:\Software\RADVideo\` | `SCBL_RADVIDEO` |
| `ffmpeg.exe` / `ffprobe.exe` | `D:\Software\Subtitle Edit\ffmpeg\` | `SCBL_FFMPEG` / `SCBL_FFPROBE` |

## 字体工具

原版 `fonts_cht.gfx` 是 Scaleform GFx `DefineCompactedFont`（tag 1005）矢量字体，
名称 `DFPHeiMediumB5`、nominal 256、CJK advance 191、字面中位 176×173。

`build_font_gfx.py` 用思源黑体 SC 400 重建汉字，并按原版 CJK 度量归一化；
拉丁/数字/符号**逐字节保留原字形数据块**，避免破坏块内 contour reference。

```powershell
python script\build_font_gfx.py build-mixed `
  --font localization\SourceHanSansSC-VF.ttf `
  --template package\font\fonts_cht.gfx `
  --converted-umd temp\build\loc-cht.umd `
  --extra-text temp\build\dialogue_chars.txt `
  --out temp\build\fonts_cht_sc.gfx --weight 400

python script\build_font_gfx.py verify --gfx temp\build\fonts_cht_sc.gfx
```

- GFx 字形坐标 **Y 向下**，`GlobalOffset` 相对字体容器起点（含 `name\0` 头）；
- 汉字新字形追加在原字形块之后，文件比纯重建大约多 0.64 MB；
- 生成结果 3,800,018 B / 3,489 字形，CJK 中位 `xmin/xmax=7/183`、`top/bottom=171/2`。

配套工具：

- `font_metrics_report.py`：导出原版 9 套字体 4,734 个码位的逐字符参数
  （advance / bbox / bearing）；
- `check_font_coverage.py`：检查思源对原版码位的直接覆盖与 fallback 情况。

## 字幕编辑器

`out/字幕编辑器/SCBL字幕编辑器.exe`（约 11.4 MB，PyInstaller onefile + windowed）：

- 双击后选择 `src\SYSTEM\UMDs`，或把文件夹拖到 exe 上；
- 左侧列出含字幕的 UMD，右侧表格按 `Name / ID / Mood / Text` 编辑；
- 保存只替换改动过的属性区间，保留 XML 其余字节与其他语言；
- 回封时重建线性归档并重封 EPCK，支持文本长度变化；
- 首次保存生成 `.umd.bak`；扫描缓存写在系统临时目录；
- 不依赖 Python，复制到任意 Windows 10/11 64 位电脑即可运行。

自检：

```powershell
SCBL字幕编辑器.exe <UMDs 文件夹> --selftest
```

结果写到同目录 `subtitle_editor_selftest.txt`。

源码 `script/subtitle_editor.py`，依赖 `script/umd_io.py`（EPCK + 线性归档读写）。
重建：

```powershell
python -m PyInstaller --noconfirm --clean --onefile --noconsole `
  --name "SCBL字幕编辑器" --distpath "out/字幕编辑器" `
  --workpath temp/pyinstaller --specpath temp/pyinstaller script/subtitle_editor.py
```

## 视频转换

游戏视频是 RAD Game Tools **Bink 1**（魔数 `BIKi`），不是 MP4/AVI。

```powershell
# MP4 -> Bink 1（默认去音轨、120 帧）
python script\mp4_to_bik.py SC6_CHS.mp4 --out temp\build\video\SC6_Disclaimer.bik --verify

# Bink -> 可编辑 MP4
python script\bik_to_mp4.py SC6_Disclaimer.bik --out SC6_Disclaimer.mp4
```

也可以把文件拖到 `script\mp4转bik.bat` / `script\bik转mp4.bat` 上。

两个脚本都处理了 RAD 工具的老问题：

- 不支持中文路径与 `/` 分隔符 → 中间文件放纯 ASCII 临时目录；
- 压缩/解码完成后停在窗口不退出 → 按“输出大小 + 进程 CPU 稳定”判断后结束进程；
- Bink 1 压缩会丢输入最后一帧 → `tpad` 末尾补 1 帧，保持原帧数。

## 文本清单

完整清单（表格）见 [`docs/文本清单.md`](docs/文本清单.md)：

| 类别 | 位置 | 数量 |
| --- | --- | ---: |
| 界面文本 | `loc-cht.umd` 内 `Localization\Loc_*.cht` | 14 个（10 个有改动） |
| 字幕条目 | UMD 内 `tempconversationcht.xml` / `tempmapcht.xml` | 260 个 UMD / 273 个条目 |
| 字幕条数 | `<Local Version="Chinese Traditional" Text>` | 130,917 条 |

## 部署

1. 关闭游戏，备份 `src\SYSTEM\dinput8.dll`、`src\SYSTEM\scripts`、
   `src\SYSTEM\update`、`data\Videos\cht\SC6_Disclaimer.bik`；
2. 把发布包 `游戏根目录` 下的 `src` 与 `data` 合并到游戏根目录；
3. `src\SYSTEM\Blacklist.ini` 的 `[Engine.Engine] Language` 改为 `cht`；
4. 启动游戏检查菜单 / HUD / 字幕 / 免责声明；
5. 回滚：恢复备份，`Language` 改回 `int`。

注意：

- Ultimate ASI Loader 必须是 **`dinput8.dll`**，`version.dll` 形式不加载 ASI；
- 不要覆盖游戏原始 UMD（`loc-cht.umd`、`dynamicwin.umd`、`UMDs\*.umd`）；
- 视频只能直接替换 `data\Videos\cht\SC6_Disclaimer.bik`，update 覆盖不到。

## 参考与致谢

| 项目 | 用途 | 链接 |
| --- | --- | --- |
| Fusion Fix（ThirteenAG） | 松散文件加载（`ResolveOverride`）、ASI | https://github.com/ThirteenAG/WidescreenFixesPack/releases/tag/scb |
| OpenCC | 繁 → 简（`tw2s`） | https://github.com/BYVoid/OpenCC |
| 思源黑体 SC（Adobe） | 简体汉字字形 | https://github.com/adobe-fonts/source-han-sans |
| Scaleform GFx SDK | tag 1005 字体格式参考 | https://github.com/ramisp2020/Autodesk-Scaleform-GFx-SDK |
| RAD Video Tools | Bink 编解码 | https://www.radgametools.com/bnkdown.htm |
| FFmpeg | 视频转码 | https://ffmpeg.org |

## 许可与声明

- 本项目脚本与文档可自由使用、修改；第三方组件遵循各自许可
  （FusionFix、OpenCC、思源黑体 OFL、RAD Video Tools、FFmpeg）。
- 游戏《Tom Clancy's Splinter Cell: Blacklist》及其文本、字体、视频版权归
  Ubisoft 所有。本仓库不包含任何游戏原始文件。
- 本项目仅用于个人学习与本地化研究，请勿用于商业用途。
