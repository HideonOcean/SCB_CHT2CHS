#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
Bink (BIK/BK2) -> MP4 转换脚本（拖放/命令行）
==============================================

`mp4_to_bik.py` 的反向工具：把游戏里的 Bink 视频解码成可编辑的 H.264 MP4。

    BIK --RADVideo binkconv--> 未压缩 AVI --ffmpeg--> H.264 MP4

用法
----
    # 拖放：把 .bik 文件拖到 script\bik转mp4.bat 上
    python script\bik_to_mp4.py "E:\...\data\Videos\cht\SC6_Disclaimer.bik"

    # 指定输出
    python script\bik_to_mp4.py SC6_Disclaimer.bik --out out\视频修改\SC6_Disclaimer.mp4

    # 批量：目录下所有 bik
    python script\bik_to_mp4.py "E:\...\data\Videos\cht" --out-dir temp\video_mp4

依赖
----
* RAD Video Tools（`radvideo64.exe`）：默认 `D:\Software\RADVideo`；
  可用环境变量 `SCBL_RADVIDEO` 指定。
* ffmpeg / ffprobe：默认在 `D:\Software\Subtitle Edit\ffmpeg`、
  `D:\Software\LosslessCut-win-x64\resources` 或 PATH 中查找；
  可用 `SCBL_FFMPEG` / `SCBL_FFPROBE` 指定。

要点
----
* RAD 工具不认中文路径与 `/` 分隔符，脚本统一用纯 ASCII 临时目录 + 反斜杠；
* `binkconv` 完成后停在 “Bink Converter - Done!” 窗口，不会自动退出，
  脚本按“输出大小 + 进程 CPU 连续稳定”判断完成后结束进程；
* 默认保留原音轨（Bink 音频转 AAC），`--no-audio` 可去掉；
* 默认 H.264 CRF 18、yuv420p、faststart，可直接用剪辑软件打开。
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
    return shutil.which(name)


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
    return rad, ffmpeg, find_exe(FFPROBE_CANDIDATES, "ffprobe.exe")


# ---------------------------------------------------------------- 探测

def bink_header(path: Path) -> dict:
    """解析 Bink 1 / Bink 2 头的前 0x30 字节。"""
    d = path.read_bytes()[:0x30]
    if len(d) < 0x2C:
        return {"ok": False}
    magic = d[:4]
    file_size, frames, largest = struct.unpack_from("<III", d, 4)
    w, h = struct.unpack_from("<II", d, 0x14)
    fps_num, fps_den = struct.unpack_from("<II", d, 0x1C)
    kind = "Bink 1" if magic.startswith(b"BIK") else (
        "Bink 2" if magic.startswith(b"KB2") else "unknown")
    return {
        "ok": magic[:3] in (b"BIK", b"KB2"),
        "magic": magic.decode("latin1"),
        "kind": kind,
        "file_size": file_size,
        "frames": frames,
        "width": w,
        "height": h,
        "fps_num": fps_num,
        "fps_den": fps_den,
        "fps": (fps_num / fps_den) if fps_den else 0.0,
    }


def probe_media(ffprobe: str | None, path: Path) -> dict:
    if not ffprobe:
        return {}
    cmd = [
        ffprobe, "-v", "error", "-show_entries",
        "stream=codec_type,codec_name,width,height,r_frame_rate,nb_frames",
        "-show_entries", "format=duration,size",
        "-of", "default=noprint_wrappers=1", str(path),
    ]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout
    except Exception:
        return {}
    info: dict = {}
    for line in out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            info[k.strip()] = v.strip()
    rate = info.get("r_frame_rate", "")
    if "/" in rate:
        try:
            n, d = rate.split("/")
            info["fps"] = round(float(n) / float(d), 3) if float(d) else 0
        except ValueError:
            pass
    return info


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- 进程监控

def _win_titles(pid: int) -> list[str]:
    if os.name != "nt":
        return []
    user32 = ctypes.WinDLL("user32", use_last_error=True)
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
    if os.name != "nt":
        return -1.0
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = k32.OpenProcess(0x1000, False, pid)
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
    """启动 RAD 工具，等它真正写完输出后再结束进程（窗口不会自动关）。"""
    cmd = [rad] + args
    print(f"  $ {Path(rad).name} {' '.join(args)}")
    proc = subprocess.Popen(cmd, cwd=str(output.parent))
    t0 = time.time()
    last_size, last_cpu, stable = -1, -1.0, 0
    done = False
    while True:
        time.sleep(0.5)
        if proc.poll() is not None:
            done = True
            break
        titles = " | ".join(_win_titles(proc.pid)).lower()
        if any(k in titles for k in ("done", "complete", "finished", "完成")):
            done = True
            break
        size = output.stat().st_size if output.exists() else -1
        cpu = _cpu_seconds(proc.pid)
        if size > 0 and size == last_size and cpu >= 0 and abs(cpu - last_cpu) < 0.05:
            stable += 1
        else:
            stable = 0
        last_size, last_cpu = size, cpu
        if stable >= 4:
            done = True
            break
        if time.time() - t0 > timeout:
            print(f"  ! {label} 超时（{timeout:.0f}s），结束进程")
            break
        if int(time.time() - t0) % 10 == 0:
            mb = f"，输出 {size/1048576:.1f} MB" if size > 0 else ""
            print(f"  … {label} {time.time()-t0:5.1f}s{mb}")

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

def convert_one(src: Path, out_mp4: Path, rad: str, ffmpeg: str,
                ffprobe: str | None, crf: int, no_audio: bool,
                work_root: Path, verify: bool, timeout: float) -> dict:
    print(f"\n=== {src.name} ===")
    hdr = bink_header(src)
    if not hdr.get("ok"):
        raise SystemExit(f"不是 Bink 文件：magic={hdr.get('magic')!r}")
    print(f"  源：{hdr['kind']} {hdr['width']}x{hdr['height']} "
          f"{hdr['fps']:.3f}fps {hdr['frames']} 帧 {src.stat().st_size:,} B")

    root = work_root if str(work_root).isascii() else Path(tempfile.gettempdir())
    work = Path(tempfile.mkdtemp(prefix="scbl_mp4_", dir=str(root)))
    try:
        # 1) BIK -> 未压缩 AVI（RAD 的 binkconv）
        #    RAD 不认中文路径：先把源文件复制成 ASCII 文件名
        bik = work / "in.bik"
        shutil.copy2(src, bik)
        avi = work / "src.avi"
        run_rad(rad, ["binkconv", str(bik), str(avi)], avi, timeout, "Bink 解码")
        if not avi.exists() or avi.stat().st_size == 0:
            raise SystemExit("解码失败：没有生成 AVI")
        print(f"  AVI {avi.stat().st_size/1048576:.1f} MB")

        # 2) AVI -> H.264 MP4
        mp4_tmp = work / "out.mp4"
        cmd = [ffmpeg, "-y", "-v", "error", "-i", str(avi),
               "-c:v", "libx264", "-crf", str(crf), "-preset", "medium",
               "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
        if no_audio:
            cmd.append("-an")
        else:
            cmd += ["-c:a", "aac", "-b:a", "192k"]
        cmd.append(str(mp4_tmp))
        print("  ffmpeg 编码 H.264 …")
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0 or not mp4_tmp.exists():
            raise SystemExit(f"ffmpeg 失败：\n{r.stderr[-2000:]}")

        # 3) 可选：整段解码校验
        if verify:
            r = subprocess.run([ffmpeg, "-v", "error", "-i", str(mp4_tmp), "-f", "null", "-"],
                               capture_output=True, text=True)
            if r.returncode != 0:
                raise SystemExit(f"解码校验失败：\n{r.stderr[-2000:]}")
            print("  解码校验通过")

        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(mp4_tmp, out_mp4)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    info = probe_media(ffprobe, out_mp4)
    if info:
        print(f"  输出：{out_mp4}")
        print(f"  {info.get('codec_name', '?')} {info.get('width', '?')}x"
              f"{info.get('height', '?')} {info.get('fps', '?')}fps "
              f"{info.get('duration', '?')}s {out_mp4.stat().st_size:,} B")
    else:
        print(f"  输出：{out_mp4}（{out_mp4.stat().st_size:,} B）")
    digest = sha256(out_mp4)
    print(f"  SHA-256 {digest}")
    return {"src": str(src), "out": str(out_mp4), "bytes": out_mp4.stat().st_size,
            "sha256": digest, **{k: v for k, v in info.items() if k != "size"}}


def main():
    ap = argparse.ArgumentParser(
        description="Bink (BIK/BK2) -> H.264 MP4（支持拖放）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例：\n"
               r"  python script\bik_to_mp4.py SC6_Disclaimer.bik" "\n"
               r"  python script\bik_to_mp4.py SC6_Disclaimer.bik --out out\SC6_Disclaimer.mp4" "\n",
    )
    ap.add_argument("inputs", nargs="+", help="BIK 文件，或包含 BIK 的目录")
    ap.add_argument("--out", default="", help="输出 .mp4 路径（仅单个输入时有效）")
    ap.add_argument("--out-dir", default="", help="输出目录（默认与输入同目录）")
    ap.add_argument("--crf", type=int, default=18, help="H.264 质量，越小越好（默认 18）")
    ap.add_argument("--no-audio", action="store_true", help="不保留音轨")
    ap.add_argument("--verify", action="store_true", help="编码后整段解码校验")
    ap.add_argument("--timeout", type=float, default=900, help="单步超时秒数（默认 900）")
    args = ap.parse_args()

    files: list[Path] = []
    for raw in args.inputs:
        p = Path(raw)
        if p.is_dir():
            files += sorted(x for x in p.iterdir()
                            if x.suffix.lower() in (".bik", ".bk2"))
        elif p.is_file():
            files.append(p)
        else:
            raise SystemExit(f"找不到输入：{p}")
    if not files:
        raise SystemExit("没有可处理的 BIK 文件")
    if args.out and len(files) > 1:
        raise SystemExit("--out 只能配合单个输入使用；多个文件请用 --out-dir")

    rad, ffmpeg, ffprobe = require_tools()
    print(f"RAD      : {rad}")
    print(f"ffmpeg   : {ffmpeg}")
    print(f"ffprobe  : {ffprobe or '(未找到，跳过探测)'}")

    work_root = ROOT / "temp"
    work_root.mkdir(parents=True, exist_ok=True)

    results = []
    for src in files:
        if args.out:
            out_mp4 = Path(args.out)
        else:
            base = Path(args.out_dir) if args.out_dir else src.parent
            out_mp4 = base / (src.stem + ".mp4")
        results.append(convert_one(
            src, out_mp4, rad, ffmpeg, ffprobe, args.crf, args.no_audio,
            work_root, args.verify, args.timeout,
        ))

    print("\n完成：")
    for r in results:
        print(f"  {r['out']}  {r['bytes']:,} B")


if __name__ == "__main__":
    main()
