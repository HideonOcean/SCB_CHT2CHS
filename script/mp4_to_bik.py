#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
MP4 -> Bink 1 (BIKi) 回封脚本（拖放/命令行）
=============================================

游戏 `data\Videos\cht\SC6_Disclaimer.bik` 是 RAD Game Tools **Bink 1**
（魔数 `BIKi`）视频，不是 MP4/AVI。本脚本把编辑好的 MP4 回封成游戏可直接
使用的 Bink 1 文件：

    MP4 --(ffmpeg)--> 未压缩 AVI --(RADVideo Binkc)--> BIKi

用法
----
    # 拖放：把 mp4 文件拖到 script\mp4转bik.bat 上
    python script\mp4_to_bik.py out\视频修改\SC6_CHS.mp4

    # 指定输出（发布包用）
    python script\mp4_to_bik.py out\视频修改\SC6_CHS.mp4 ^
      --out temp\build\video\SC6_Disclaimer.bik --verify

    # 批量：目录下所有 mp4
    python script\mp4_to_bik.py out\视频修改 --out-dir temp\build\video

依赖
----
* RAD Video Tools（`radvideo64.exe`）：默认 `D:\Software\RADVideo`；
  可用环境变量 `SCBL_RADVIDEO` 指定。
* ffmpeg / ffprobe：默认在 `D:\Software\Subtitle Edit\ffmpeg`、
  `D:\Software\LosslessCut-win-x64\resources` 或 PATH 中查找；
  可用环境变量 `SCBL_FFMPEG` / `SCBL_FFPROBE` 指定。

要点
----
* RAD 工具对**非 ASCII 路径**和 `/` 分隔符支持很差，会把参数当成开关，
  窗口打开后一直是空的。脚本一律先把输入复制到纯 ASCII 临时目录，
  用 Windows 反斜杠路径调用，结束后再把结果复制回目标路径。
* `Binkc` / `binkconv` 压缩/转换完成后**不会自动退出**，会停在
  “Bink Video Compressor” / “Bink Converter - Done!” 窗口。
  脚本通过“输出大小 + 进程 CPU 时间连续稳定”判断完成，然后结束进程。
* 游戏原视频：1280×720 / 30fps / 120 帧 / 无音轨。默认去掉音频
  （`/N-1`），保证与游戏原文件一致；需要保留音频时加 `--keep-audio`。
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

RAD_CANDIDATES = [
    os.environ.get("SCBL_RADVIDEO", ""),
    r"D:\Software\RADVideo\radvideo64.exe",
    r"D:\Software\RADVideo\radvideo32.exe",
    r"C:\Program Files\RADVideo\radvideo64.exe",
    r"C:\Program Files (x86)\RADVideo\radvideo32.exe",
]

FFMPEG_CANDIDATES = [
    os.environ.get("SCBL_FFMPEG", ""),
    r"D:\Software\Subtitle Edit\ffmpeg\ffmpeg.exe",
    r"D:\Software\LosslessCut-win-x64\resources\ffmpeg.exe",
]

FFPROBE_CANDIDATES = [
    os.environ.get("SCBL_FFPROBE", ""),
    r"D:\Software\Subtitle Edit\ffmpeg\ffprobe.exe",
    r"D:\Software\LosslessCut-win-x64\resources\ffprobe.exe",
]


# ---------------------------------------------------------------- 工具定位

def find_exe(candidates: list[str], name: str) -> str | None:
    for c in candidates:
        if not c:
            continue
        p = Path(c)
        if p.is_file():
            return str(p)
    w = shutil.which(name)
    return w


def require_tools() -> tuple[str, str, str | None]:
    rad = find_exe(RAD_CANDIDATES, "radvideo64.exe")
    if not rad:
        raise SystemExit(
            "找不到 RAD Video Tools（radvideo64.exe）。\n"
            "请安装 RAD Video Tools，或设置环境变量 SCBL_RADVIDEO 指向该 exe。"
        )
    ffmpeg = find_exe(FFMPEG_CANDIDATES, "ffmpeg.exe")
    if not ffmpeg:
        raise SystemExit(
            "找不到 ffmpeg.exe。\n"
            "请安装 ffmpeg，或设置环境变量 SCBL_FFMPEG 指向该 exe。"
        )
    ffprobe = find_exe(FFPROBE_CANDIDATES, "ffprobe.exe")
    return rad, ffmpeg, ffprobe


# ---------------------------------------------------------------- 探测

def probe_video(ffprobe: str | None, path: Path) -> dict:
    """用 ffprobe 读宽高/帧率/帧数/音轨；没有 ffprobe 时返回空字典。"""
    if not ffprobe:
        return {}
    cmd = [
        ffprobe, "-v", "error", "-select_streams", "v:0",
        "-show_entries",
        "stream=width,height,r_frame_rate,nb_frames,codec_name,pix_fmt",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1",
        str(path),
    ]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout
    except Exception:
        return {}
    info: dict = {}
    for line in out.splitlines():
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        info[k.strip()] = v.strip()
    rate = info.get("r_frame_rate", "")
    if "/" in rate:
        try:
            num, den = rate.split("/")
            info["fps"] = round(float(num) / float(den), 3) if float(den) else 0
        except ValueError:
            pass
    return info


def bink_header(path: Path) -> dict:
    """解析 Bink 1 头（前 0x30 字节）。"""
    d = path.read_bytes()[:0x30]
    if len(d) < 0x2C:
        return {"ok": False}
    magic = d[:4]
    file_size, frames, largest = struct.unpack_from("<III", d, 4)
    w, h = struct.unpack_from("<II", d, 0x14)
    fps_num, fps_den = struct.unpack_from("<II", d, 0x1C)
    return {
        "ok": magic in (b"BIKi", b"BIKb", b"KB2i", b"KB2a", b"KB2g"),
        "magic": magic.decode("latin1"),
        "bink1": magic.startswith(b"BIK"),
        "file_size": file_size,
        "frames": frames,
        "width": w,
        "height": h,
        "fps_num": fps_num,
        "fps_den": fps_den,
        "fps": (fps_num / fps_den) if fps_den else 0.0,
    }


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- 进程监控

def _win_titles(pid: int) -> list[str]:
    """列出某进程所有带标题的顶层窗口。"""
    if os.name != "nt":
        return []
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    titles: list[str] = []

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _lparam):
        p = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(p))
        if p.value == pid:
            n = user32.GetWindowTextLengthW(ctypes.c_void_p(hwnd))
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(ctypes.c_void_p(hwnd), buf, n + 1)
                titles.append(buf.value)
        return True

    user32.EnumWindows(WNDPROC(_cb), 0)
    return titles


def _cpu_seconds(pid: int) -> float:
    """进程累计 CPU 秒数；失败返回 -1。"""
    if os.name != "nt":
        return -1.0
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = k32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return -1.0
    try:
        creation = ctypes.c_ulonglong()
        exit_t = ctypes.c_ulonglong()
        kernel = ctypes.c_ulonglong()
        user = ctypes.c_ulonglong()
        ok = k32.GetProcessTimes(handle, ctypes.byref(creation), ctypes.byref(exit_t),
                                 ctypes.byref(kernel), ctypes.byref(user))
        if not ok:
            return -1.0
        return (kernel.value + user.value) / 1e7
    finally:
        k32.CloseHandle(handle)


def run_rad(rad: str, args: list[str], output: Path, timeout: float,
            label: str) -> None:
    """启动 RAD 工具并通过“文件大小 + CPU 时间稳定”判断完成，然后结束进程。

    RAD 工具完成后会停在窗口里等用户关闭，所以必须由脚本结束它。
    """
    cmd = [rad] + args
    print(f"  $ {Path(rad).name} {' '.join(args)}")
    proc = subprocess.Popen(cmd, cwd=str(output.parent))
    t0 = time.time()
    last_size = -1
    last_cpu = -1.0
    stable = 0
    done = False
    while True:
        time.sleep(0.5)
        if proc.poll() is not None:
            done = True
            break
        titles = " | ".join(_win_titles(proc.pid))
        if any(k in titles.lower() for k in ("done", "complete", "finished", "完成")):
            done = True
            break
        size = output.stat().st_size if output.exists() else -1
        cpu = _cpu_seconds(proc.pid)
        if size > 0 and size == last_size and cpu >= 0 and abs(cpu - last_cpu) < 0.05:
            stable += 1
        else:
            stable = 0
        last_size, last_cpu = size, cpu
        if stable >= 4:            # 约 2 秒没有写入、也没有消耗 CPU
            done = True
            break
        if time.time() - t0 > timeout:
            print(f"  ! {label} 超时（{timeout:.0f}s），结束进程")
            break
        if int(time.time() - t0) % 10 == 0:
            pct = ""
            if output.exists() and output.stat().st_size:
                pct = f"，输出 {output.stat().st_size/1048576:.1f} MB"
            print(f"  … {label} {time.time()-t0:5.1f}s{pct}")

    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
    if not done or not output.exists() or output.stat().st_size == 0:
        raise SystemExit(f"{label} 失败：没有生成有效输出 {output.name}")


# ---------------------------------------------------------------- 主流程

def convert_one(src: Path, out_bik: Path, rad: str, ffmpeg: str,
                ffprobe: str | None, quality: str | None,
                keep_audio: bool, force_fps: float | None,
                work_root: Path, verify: bool, timeout: float) -> dict:
    print(f"\n=== {src.name} ===")
    info = probe_video(ffprobe, src)
    if info:
        print(f"  源：{info.get('codec_name', '?')} {info.get('width', '?')}x"
              f"{info.get('height', '?')} {info.get('fps', '?')}fps "
              f"{info.get('nb_frames', '?')} 帧 {info.get('duration', '?')}s")

    # RAD 工具不认非 ASCII 路径：工作目录必须是纯 ASCII
    root = work_root if str(work_root).isascii() else Path(tempfile.gettempdir())
    work = Path(tempfile.mkdtemp(prefix="scbl_bik_", dir=str(root)))
    try:
        # 1) MP4 -> 未压缩 AVI（RAD 直接读 MP4 依赖 DirectShow，不同机器不稳定）
        avi = work / "src.avi"
        fps = force_fps or info.get("fps") or 0
        vf = []
        if fps:
            vf.append(f"fps={fps:g}")
            # Bink 1 压缩会丢掉输入的最后一帧（实测 n 帧 -> n-1 帧）。
            # 末尾补 1 帧克隆，保证输出帧数与源视频一致。
            vf.append(f"tpad=stop_mode=clone:stop_duration={1.0 / fps:.6f}")
        cmd = [ffmpeg, "-y", "-v", "error", "-i", str(src)]
        if keep_audio:
            cmd += ["-c:a", "pcm_s16le"]
        else:
            cmd += ["-an"]
        cmd += ["-c:v", "rawvideo", "-pix_fmt", "yuv420p"]
        if vf:
            cmd += ["-vf", ",".join(vf)]
        cmd += ["-f", "avi", str(avi)]
        print("  ffmpeg 转未压缩 AVI …")
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0 or not avi.exists():
            raise SystemExit(f"ffmpeg 失败：\n{r.stderr[-2000:]}")
        print(f"  AVI {avi.stat().st_size/1048576:.1f} MB")

        # 2) AVI -> Bink 1
        bik = work / "out.bik"
        args = ["Binkc", str(avi), str(bik), "/V100", "/P0"]
        if not keep_audio:
            args.append("/N-1")
        if quality:
            args.append(f"/Q{quality}")
        if force_fps:
            args.append(f"/F{force_fps:g}")
        run_rad(rad, args, bik, timeout, "Bink 压缩")

        hdr = bink_header(bik)
        if not hdr.get("bink1"):
            raise SystemExit(
                f"输出不是 Bink 1：magic={hdr.get('magic')!r}（应为 'BIKi'）"
            )

        # 3) 可选解码校验
        if verify:
            dec = work / "check.avi"
            run_rad(rad, ["binkconv", str(bik), str(dec)],
                    dec, timeout, "解码校验")
            if not dec.exists() or dec.stat().st_size == 0:
                raise SystemExit("解码校验失败：binkconv 没有产出 AVI")
            print(f"  解码校验通过：AVI {dec.stat().st_size/1048576:.1f} MB")

        # 4) 写回目标
        out_bik.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(bik, out_bik)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    hdr = bink_header(out_bik)
    size = out_bik.stat().st_size
    digest = sha256(out_bik)
    print(f"  输出：{out_bik}")
    print(f"  {hdr['magic']}  {hdr['width']}x{hdr['height']}  "
          f"{hdr['frames']} 帧  {hdr['fps']:.3f} fps  {size:,} B")
    print(f"  SHA-256 {digest}")
    return {"src": str(src), "out": str(out_bik), **hdr,
            "bytes": size, "sha256": digest}


def main():
    ap = argparse.ArgumentParser(
        description="MP4 -> 游戏用 Bink 1 (BIKi) 回封（支持拖放）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例：\n"
               r"  python script\mp4_to_bik.py out\视频修改\SC6_CHS.mp4" "\n"
               r"  python script\mp4_to_bik.py SC6_CHS.mp4 --out temp\build\video\SC6_Disclaimer.bik" "\n",
    )
    ap.add_argument("inputs", nargs="+", help="MP4 文件，或包含 MP4 的目录")
    ap.add_argument("--out", default="", help="输出 .bik 路径（仅单个输入时有效）")
    ap.add_argument("--out-dir", default="", help="输出目录（默认与输入同目录）")
    ap.add_argument("--quality", default="",
                    help="Bink 质量 0.001~1.0；留空用 RAD 默认")
    ap.add_argument("--keep-audio", action="store_true",
                    help="保留音轨（默认去掉，与游戏原视频一致）")
    ap.add_argument("--fps", type=float, default=0,
                    help="强制输出帧率，如 30")
    ap.add_argument("--verify", action="store_true",
                    help="回封后再用 binkconv 解码一次，确认可播放")
    ap.add_argument("--timeout", type=float, default=900,
                    help="单步超时秒数（默认 900）")
    args = ap.parse_args()

    files: list[Path] = []
    for raw in args.inputs:
        p = Path(raw)
        if p.is_dir():
            files += sorted(x for x in p.iterdir()
                            if x.suffix.lower() in (".mp4", ".mov", ".m4v"))
        elif p.is_file():
            files.append(p)
        else:
            raise SystemExit(f"找不到输入：{p}")
    if not files:
        raise SystemExit("没有可处理的 MP4 文件")

    if args.out and len(files) > 1:
        raise SystemExit("--out 只能配合单个输入使用；多个文件请用 --out-dir")

    rad, ffmpeg, ffprobe = require_tools()
    print(f"RAD      : {rad}")
    print(f"ffmpeg   : {ffmpeg}")
    print(f"ffprobe  : {ffprobe or '(未找到，跳过探测)'}")

    # 使用项目 temp 作为工作区，避免系统盘空间不足
    work_root = ROOT / "temp"
    work_root.mkdir(parents=True, exist_ok=True)

    results = []
    for i, src in enumerate(files, 1):
        if args.out:
            out_bik = Path(args.out)
        else:
            base = Path(args.out_dir) if args.out_dir else src.parent
            out_bik = base / (src.stem + ".bik")
        results.append(convert_one(
            src, out_bik, rad, ffmpeg, ffprobe,
            args.quality or None, args.keep_audio,
            args.fps or None, work_root, args.verify, args.timeout,
        ))

    print("\n完成：")
    for r in results:
        print(f"  {r['out']}  {r['magic']} {r['width']}x{r['height']} "
              f"{r['frames']}f {r['fps']:.2f}fps {r['bytes']:,} B")
    if any(r["out"].lower().endswith("sc6_disclaimer.bik") for r in results):
        print("\n部署：关闭游戏后，先备份游戏原文件，再用输出覆盖")
        print(r"  <游戏根>\data\Videos\cht\SC6_Disclaimer.bik")


if __name__ == "__main__":
    main()
