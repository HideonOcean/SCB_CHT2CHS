#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
SCBL 字幕表格编辑器（UMDs 文件夹）
==================================

用法：
    python script\subtitle_editor.py "E:\...\src\SYSTEM\UMDs"
    # 或直接双击/运行后点“打开 UMDs 文件夹”

功能：
  * 左侧只列出含字幕条目的 UMD（`tempconversationcht.xml` / `tempmapcht.xml`）；
  * 点击任意条目，右侧表格显示每行字幕的 Name / ID / Mood / Text；
  * 双击单元格可直接编辑；选中行后也可在下方编辑框修改；
  * “保存”把改动写回该 UMD（首次保存生成同名 `.umd.bak`）。

说明：
  * 只修改 `Version="Chinese Traditional"` 的 `<Local Text="...">`；
  * Quote / DialogLine 的 Name、ID、Mood 属性也可编辑；
  * 保留 XML 其余字节、其他语言版本、文件格式；
  * 保存时重建线性归档的 file table / chunk 并重封 EPCK，文本长度可变。

依赖：Python 3.9+、tkinter（标准库）。可选 tkinterdnd2 支持拖放。
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import queue
import re
import shutil
import struct
import sys
import tempfile
import threading
import tkinter as tk
import zlib
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

sys.path.insert(0, str(Path(__file__).resolve().parent))
import umd_io as loc  # noqa: E402  EPCK + 线性归档读写（无文本转换）

dt = loc  # 历史命名：parse_linear / extract_entry / patch_entry 等

SUBTITLE_ENTRIES = ("tempconversationcht.xml", "tempmapcht.xml")
CACHE_DIR = Path(tempfile.gettempdir()) / "scbl_subtitle_cache"

ELEMENT_RE = re.compile(r"<(Quote|DialogLine)\b([^>]*)>(.*?)</\1>", re.S)
LOCAL_RE = re.compile(r"<Local\b([^>]*?)/?>", re.S)
ATTR_RE = re.compile(r"([A-Za-z_][\w:.-]*)\s*=\s*\"([^\"]*)\"")


# ---------------------------------------------------------------------------
# EPCK 前缀读取（扫描时只解压前几页，避免把整个资源 UMD 读进内存）
# ---------------------------------------------------------------------------

def read_epck_prefix(path: Path, limit: int) -> bytes:
    with path.open("rb") as f:
        head = f.read(29)
        if head[:4] != loc.EPCK_MAGIC:
            raise ValueError("not EPCK")
        page_size, file_size, _dir_offset = struct.unpack_from("<III", head, 4)
        flags = head[16]
        data_skip, table_uncompr, table_compr = struct.unpack_from("<III", head, 17)
        if not (flags & loc.FLAG_COMPRESSED_TABLES):
            raise ValueError("unsupported table flags")
        table_raw = f.read(table_compr or table_uncompr)
        table = zlib.decompress(table_raw) if table_compr else table_raw
        if len(table) != table_uncompr:
            raise ValueError("bad page table")
        pos = 0
        num_pages, pos = loc.read_compact_int(table, pos)
        pages = []
        for _ in range(num_pages):
            compressed, pos = loc.read_compact_int(table, pos)
            page_flags = table[pos]
            pos += 1
            pages.append((compressed, page_flags))
        data_start = 29 + (table_compr or table_uncompr)
        f.seek(data_start)
        out = bytearray()
        for i, (compressed, page_flags) in enumerate(pages):
            dst = page_size if i < num_pages - 1 else file_size - i * page_size
            if compressed == 0:
                chunk = f.read(dst)
            else:
                if not (page_flags & loc.FLAG_ZLIB):
                    raise ValueError("unsupported page flags")
                chunk = zlib.decompress(f.read(compressed))
            out += chunk
            if len(out) >= limit:
                break
        return bytes(out)


def read_entries_fast(path: Path) -> list[str]:
    """只解压开头 256 KiB（不够再放大）解析线性归档的 file table。"""
    last_exc = None
    for limit in (256 * 1024, 1024 * 1024, 4 * 1024 * 1024):
        try:
            prefix = read_epck_prefix(path, limit)
            parsed = dt.parse_linear(prefix)
            return [e["name"] for e in parsed["entries"]]
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
    raise last_exc  # type: ignore[misc]


# ---------------------------------------------------------------------------
# XML 解析：记录每个可编辑值在原文中的位置，保存时只替换这些区间
# ---------------------------------------------------------------------------

def parse_attrs(text: str, base: int) -> dict[str, tuple[str, int, int]]:
    out = {}
    for m in ATTR_RE.finditer(text):
        out[m.group(1)] = (
            html.unescape(m.group(2)),
            base + m.start(2),
            base + m.end(2),
        )
    return out


def find_subtitle_rows(text: str) -> list[dict]:
    rows = []
    for m in ELEMENT_RE.finditer(text):
        kind = m.group(1)
        attrs_raw = m.group(2)
        attrs_base = m.start(2)
        inner = m.group(3)
        inner_base = m.start(3)
        local = None
        for lm in LOCAL_RE.finditer(inner):
            attrs = parse_attrs(lm.group(1), inner_base + lm.start(1))
            version = attrs.get("Version", ("", 0, 0))[0].strip().lower()
            if version == "chinese traditional" and "Text" in attrs:
                local = attrs
                break
        if local is None:
            continue
        attrs = parse_attrs(attrs_raw, attrs_base)
        if kind == "Quote":
            name_key = "Name" if "Name" in attrs else None
        else:
            name_key = "File" if "File" in attrs else (
                "CharacterName" if "CharacterName" in attrs else None)
        name = attrs[name_key][0] if name_key else ""
        id_value = attrs.get("ID", ("", 0, 0))[0]
        mood = attrs.get("Mood", ("", 0, 0))[0]
        text_value, text_start, text_end = local["Text"]
        spans = {"text": (text_start, text_end)}
        if name_key:
            spans["name"] = (attrs[name_key][1], attrs[name_key][2])
        if "ID" in attrs:
            spans["id"] = (attrs["ID"][1], attrs["ID"][2])
        if "Mood" in attrs:
            spans["mood"] = (attrs["Mood"][1], attrs["Mood"][2])
        rows.append({
            "kind": kind,
            "name": name,
            "id": id_value,
            "mood": mood,
            "text": text_value,
            "original": {
                "name": name, "id": id_value, "mood": mood, "text": text_value,
            },
            "spans": spans,
        })
    return rows


def xml_escape(value: str) -> str:
    return (value.replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def apply_rows(text: str, rows: list[dict]) -> str:
    repls = []
    for row in rows:
        for key, span in row["spans"].items():
            if row[key] != row["original"][key]:
                repls.append((span[0], span[1], xml_escape(row[key])))
    for start, end, value in sorted(repls, reverse=True):
        text = text[:start] + value + text[end:]
    return text


# ---------------------------------------------------------------------------
# 扫描
# ---------------------------------------------------------------------------

def _cache_path(folder: Path) -> Path:
    key = hashlib.sha1(str(folder.resolve()).lower().encode("utf-8")).hexdigest()
    return CACHE_DIR / f"{key}.json"


def load_cache(folder: Path) -> dict:
    try:
        return json.loads(_cache_path(folder).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def save_cache(folder: Path, cache: dict) -> None:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _cache_path(folder).write_text(
            json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def scan_folder(folder: Path, progress=None) -> list[dict]:
    """返回 [{path, name, entries}]，只含字幕条目。"""
    cache = load_cache(folder)
    new_cache = {}
    items = []
    umd_files = sorted(p for p in folder.glob("*.umd") if p.is_file())
    for index, path in enumerate(umd_files, 1):
        st = path.stat()
        key = path.name
        cached = cache.get(key)
        if cached and cached.get("mtime") == st.st_mtime and cached.get("size") == st.st_size:
            names = cached.get("entries", [])
        else:
            try:
                names = read_entries_fast(path)
            except Exception:  # noqa: BLE001
                names = []
            new_cache[key] = {"mtime": st.st_mtime, "size": st.st_size, "entries": names}
        hits = [n for n in SUBTITLE_ENTRIES if n in names]
        if hits:
            items.append({"path": path, "name": path.name, "entries": hits})
        if progress and index % 10 == 0:
            progress(index, len(umd_files), path.name)
    # 未变化的缓存项原样保留
    for key, value in cache.items():
        if key not in new_cache and (folder / key).exists():
            new_cache[key] = value
    save_cache(folder, new_cache)
    return items


# ---------------------------------------------------------------------------
# 读取 / 保存单个 UMD 条目
# ---------------------------------------------------------------------------

def load_xml_text(umd_path: Path, entry: str) -> tuple[str, dict]:
    info = loc.read_epck(umd_path)
    data = dt.extract_entry(info["payload"], entry)
    return dt.decode_text(data), info


def save_xml_text(umd_path: Path, entry: str, text: str) -> Path:
    info = loc.read_epck(umd_path)
    payload = info["payload"]
    new_data = dt.encode_text(text)
    payload = dt.patch_entry(payload, entry, new_data)
    if dt.extract_entry(payload, entry) != new_data:
        raise RuntimeError("回读条目与写入内容不一致")
    packed = loc.write_epck(payload, page_size=info["page_size"],
                            dir_offset=info["dir_offset"])
    backup = umd_path.with_name(umd_path.name + ".bak")
    if not backup.exists():
        shutil.copy2(umd_path, backup)
    tmp = umd_path.with_name(umd_path.name + ".tmp")
    tmp.write_bytes(packed)
    os.replace(tmp, umd_path)
    return backup


# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------

class SubtitleEditor:
    def __init__(self, root: tk.Tk, folder: Path | None = None):
        self.root = root
        self.root.title("SCBL 字幕编辑器")
        self.root.geometry("1280x800")
        self.folder: Path | None = None
        self.items: list[dict] = []
        self.current: dict | None = None
        self.rows: list[dict] = []
        self.detail_row: int | None = None
        self.dirty = False
        self.scan_queue: queue.Queue = queue.Queue()
        self.scanning = False

        self._build_ui()
        self.root.after(100, self._poll_scan)
        if folder:
            self.open_folder(folder)

    # ---------- UI ----------
    def _build_ui(self):
        top = ttk.Frame(self.root, padding=6)
        top.pack(fill="x")
        ttk.Button(top, text="打开 UMDs 文件夹", command=self.choose_folder).pack(side="left")
        ttk.Button(top, text="重新扫描", command=self.rescan).pack(side="left", padx=4)
        self.path_var = tk.StringVar(value="（未选择文件夹）")
        ttk.Label(top, textvariable=self.path_var).pack(side="left", padx=8)
        ttk.Button(top, text="保存当前文件", command=self.save_current).pack(side="right")
        self.dirty_label = ttk.Label(top, text="")
        self.dirty_label.pack(side="right", padx=8)

        paned = ttk.Panedwindow(self.root, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=6, pady=(0, 6))

        left = ttk.Frame(paned, width=360)
        paned.add(left, weight=1)
        self.file_tree = ttk.Treeview(left, columns=("file", "entry"), show="headings")
        self.file_tree.heading("file", text="UMD 文件")
        self.file_tree.heading("entry", text="字幕条目")
        self.file_tree.column("file", width=190, anchor="w")
        self.file_tree.column("entry", width=150, anchor="w")
        lsy = ttk.Scrollbar(left, orient="vertical", command=self.file_tree.yview)
        self.file_tree.configure(yscrollcommand=lsy.set)
        self.file_tree.pack(side="left", fill="both", expand=True)
        lsy.pack(side="right", fill="y")
        self.file_tree.bind("<<TreeviewSelect>>", self.on_file_select)

        right = ttk.Frame(paned)
        paned.add(right, weight=3)

        self.title_var = tk.StringVar(value="选择左侧字幕条目")
        ttk.Label(right, textvariable=self.title_var, font=("", 10, "bold")).pack(
            anchor="w", padx=4, pady=4)

        table_frame = ttk.Frame(right)
        table_frame.pack(fill="both", expand=True)
        columns = ("index", "name", "id", "mood", "text")
        self.table = ttk.Treeview(table_frame, columns=columns, show="headings")
        headings = {"index": "#", "name": "Name / File", "id": "ID",
                    "mood": "Mood", "text": "Text"}
        widths = {"index": 54, "name": 250, "id": 100, "mood": 60, "text": 620}
        for col in columns:
            self.table.heading(col, text=headings[col])
            self.table.column(col, width=widths[col],
                              anchor="w" if col != "index" else "center",
                              stretch=(col == "text"))
        ysb = ttk.Scrollbar(table_frame, orient="vertical", command=self.table.yview)
        xsb = ttk.Scrollbar(table_frame, orient="horizontal", command=self.table.xview)
        self.table.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)
        self.table.grid(row=0, column=0, sticky="nsew")
        ysb.grid(row=0, column=1, sticky="ns")
        xsb.grid(row=1, column=0, sticky="ew")
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        self.table.bind("<Double-1>", self.on_table_double_click)
        self.table.bind("<<TreeviewSelect>>", self.on_row_select)

        edit = ttk.LabelFrame(right, text="编辑选中行", padding=6)
        edit.pack(fill="x", pady=(6, 0))
        row1 = ttk.Frame(edit)
        row1.pack(fill="x")
        self.name_var = tk.StringVar()
        self.id_var = tk.StringVar()
        self.mood_var = tk.StringVar()
        for label, var, width in (("Name", self.name_var, 54),
                                  ("ID", self.id_var, 14),
                                  ("Mood", self.mood_var, 8)):
            ttk.Label(row1, text=label).pack(side="left")
            ttk.Entry(row1, textvariable=var, width=width).pack(side="left", padx=(2, 10))
        ttk.Button(row1, text="应用修改", command=self.apply_edit_fields).pack(side="right")
        ttk.Label(edit, text="Text").pack(anchor="w", pady=(4, 0))
        self.text_box = ScrolledText(edit, height=5, wrap="word")
        self.text_box.pack(fill="x", expand=False)

        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(self.root, textvariable=self.status_var, relief="sunken",
                  anchor="w").pack(fill="x", side="bottom")

    # ---------- 文件夹 / 扫描 ----------
    def choose_folder(self):
        folder = filedialog.askdirectory(title="选择包含 .umd 的 UMDs 文件夹")
        if folder:
            self.open_folder(Path(folder))

    def open_folder(self, folder: Path):
        if not folder.is_dir():
            messagebox.showerror("错误", f"不是文件夹：{folder}")
            return
        self.folder = folder
        self.path_var.set(str(folder))
        self.rescan()

    def rescan(self):
        if not self.folder:
            self.choose_folder()
            return
        if self.scanning:
            return
        if not self.confirm_discard():
            return
        self.file_tree.delete(*self.file_tree.get_children())
        self.table.delete(*self.table.get_children())
        self.rows = []
        self.current = None
        self.title_var.set("正在扫描…")
        self.scanning = True
        self.status_var.set("扫描 UMD 文件…")
        thread = threading.Thread(target=self._scan_worker, daemon=True)
        thread.start()

    def _scan_worker(self):
        try:
            items = scan_folder(self.folder, progress=lambda i, n, name:
                                self.scan_queue.put(("progress", i, n, name)))
            self.scan_queue.put(("done", items, None, None))
        except Exception as exc:  # noqa: BLE001
            self.scan_queue.put(("error", str(exc), None, None))

    def _poll_scan(self):
        try:
            while True:
                kind, a, b, c = self.scan_queue.get_nowait()
                if kind == "progress":
                    self.status_var.set(f"扫描 {a}/{b}：{c}")
                elif kind == "done":
                    self.scanning = False
                    self.items = a
                    self._fill_file_tree()
                    self.status_var.set(
                        f"找到 {len(self.items)} 个 UMD、"
                        f"{sum(len(x['entries']) for x in self.items)} 个字幕条目")
                elif kind == "error":
                    self.scanning = False
                    self.status_var.set("扫描失败")
                    messagebox.showerror("扫描失败", a)
        except queue.Empty:
            pass
        self.root.after(150, self._poll_scan)

    def _fill_file_tree(self):
        self.file_tree.delete(*self.file_tree.get_children())
        for idx, item in enumerate(self.items):
            for entry in item["entries"]:
                self.file_tree.insert("", "end", iid=f"{idx}|{entry}",
                                      values=(item["name"], entry))
        if self.items:
            first = self.file_tree.get_children()[0]
            self.file_tree.selection_set(first)
            self.file_tree.focus(first)

    # ---------- 条目加载 ----------
    def on_file_select(self, _event=None):
        selection = self.file_tree.selection()
        if not selection:
            return
        iid = selection[0]
        idx_s, entry = iid.split("|", 1)
        item = self.items[int(idx_s)]
        if (self.current and self.current["path"] == item["path"]
                and self.current["entry"] == entry):
            return
        if not self.confirm_discard():
            return
        try:
            text, _info = load_xml_text(item["path"], entry)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("读取失败", f"{item['name']}/{entry}\n{exc}")
            return
        self.rows = find_subtitle_rows(text)
        self.current = {"path": item["path"], "entry": entry, "text": text}
        self.dirty = False
        self.title_var.set(f"{item['name']} — {entry}（{len(self.rows)} 行）")
        self._fill_table()
        self.status_var.set(f"已载入 {item['name']}/{entry}，{len(self.rows)} 行")
        self._update_dirty_label()

    def _fill_table(self):
        self.table.delete(*self.table.get_children())
        self.detail_row = None
        for i, row in enumerate(self.rows):
            self.table.insert("", "end", iid=str(i), values=(
                i + 1, row["name"], row["id"], row["mood"],
                row["text"].replace("\n", " ")))

    def _write_fields_to(self, i: int):
        row = self.rows[i]
        new = {
            "name": self.name_var.get(), "id": self.id_var.get(),
            "mood": self.mood_var.get(), "text": self.text_box.get("1.0", "end-1c"),
        }
        if any(row[k] != new[k] for k in new):
            row.update(new)
            self.table.item(str(i), values=(
                i + 1, row["name"], row["id"], row["mood"],
                row["text"].replace("\n", " ")))
            self.dirty = True
            self._update_dirty_label()

    # ---------- 行编辑 ----------
    def on_row_select(self, _event=None):
        selection = self.table.selection()
        if not selection:
            return
        i = int(selection[0])
        # 切换行前，把上一行在下方编辑框里的改动写回，避免丢失。
        if self.detail_row is not None and self.detail_row != i:
            self._write_fields_to(self.detail_row)
        self.detail_row = i
        row = self.rows[i]
        self.name_var.set(row["name"])
        self.id_var.set(row["id"])
        self.mood_var.set(row["mood"])
        self.text_box.delete("1.0", "end")
        self.text_box.insert("1.0", row["text"])

    def apply_edit_fields(self):
        selection = self.table.selection()
        if not selection:
            return
        i = int(selection[0])
        self.detail_row = i
        self._write_fields_to(i)

    def on_table_double_click(self, event):
        region = self.table.identify_region(event.x, event.y)
        if region != "cell":
            return
        col = self.table.identify_column(event.x)
        row_id = self.table.identify_row(event.y)
        if not row_id:
            return
        col_index = int(col[1:]) - 1
        keys = ("index", "name", "id", "mood", "text")
        key = keys[col_index]
        if key == "index":
            return
        i = int(row_id)
        row = self.rows[i]
        bbox = self.table.bbox(row_id, col)
        if not bbox:
            return
        x, y, w, h = bbox
        entry = ttk.Entry(self.table)
        entry.place(x=x, y=y, width=max(w, 120), height=h)
        entry.insert(0, row[key])
        entry.select_range(0, "end")
        entry.focus_set()
        state = {"done": False}

        def commit(_event=None):
            if state["done"]:
                return
            state["done"] = True
            row[key] = entry.get()
            self.table.item(row_id, values=(
                i + 1, row["name"], row["id"], row["mood"],
                row["text"].replace("\n", " ")))
            self.dirty = True
            self._update_dirty_label()
            if self.table.selection() and int(self.table.selection()[0]) == i:
                self.on_row_select()
            entry.destroy()

        def cancel(_event=None):
            state["done"] = True
            entry.destroy()

        entry.bind("<Return>", commit)
        entry.bind("<FocusOut>", commit)
        entry.bind("<Escape>", cancel)

    # ---------- 保存 ----------
    def save_current(self):
        if not self.current:
            return
        self.apply_edit_fields()
        text = apply_rows(self.current["text"], self.rows)
        if text == self.current["text"]:
            self.status_var.set("没有改动")
            return
        try:
            backup = save_xml_text(self.current["path"], self.current["entry"], text)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("保存失败", str(exc))
            return
        # 保存后文本长度/位置已变，必须重新解析，刷新每个可编辑值的 span。
        self.current["text"] = text
        self.rows = find_subtitle_rows(text)
        self._fill_table()
        self.dirty = False
        self._update_dirty_label()
        self.status_var.set(f"已保存 {self.current['path'].name}；备份 {backup.name}")
        messagebox.showinfo("保存成功",
                            f"已写回：\n{self.current['path']}\n\n原文件备份：\n{backup}")

    # ---------- 脏标记 ----------
    def _update_dirty_label(self):
        self.dirty_label.config(text="未保存 *" if self.dirty else "")

    def confirm_discard(self) -> bool:
        if not self.dirty:
            return True
        answer = messagebox.askyesnocancel("未保存", "当前修改尚未保存，是否保存？")
        if answer is None:
            return False
        if answer:
            self.save_current()
            return not self.dirty
        self.dirty = False
        self._update_dirty_label()
        return True


def _log_path(name: str) -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / name
    return Path(tempfile.gettempdir()) / name


def run_selftest(folder: Path) -> int:
    """无 GUI 自检：扫描、解析第一个字幕条目，把结果写到日志。"""
    lines = [f"folder={folder}"]
    try:
        items = scan_folder(folder)
        lines.append(f"umd_with_subtitles={len(items)}")
        lines.append(f"entries={sum(len(x['entries']) for x in items)}")
        if items:
            item = items[0]
            text, _info = load_xml_text(item["path"], item["entries"][0])
            rows = find_subtitle_rows(text)
            lines.append(f"first={item['name']}/{item['entries'][0]}")
            lines.append(f"rows={len(rows)}")
            if rows:
                lines.append(f"first_row_name={rows[0]['name']}")
                lines.append(f"first_row_id={rows[0]['id']}")
                lines.append(f"first_row_mood={rows[0]['mood']}")
                lines.append(f"first_row_text={rows[0]['text'][:80]}")
        ok = bool(items)
    except Exception:
        import traceback
        lines.append(traceback.format_exc())
        ok = False
    lines.append("RESULT=" + ("OK" if ok else "FAIL"))
    _log_path("subtitle_editor_selftest.txt").write_text(
        "\n".join(lines), encoding="utf-8")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser(description="SCBL 字幕表格编辑器")
    ap.add_argument("folder", nargs="?", help="包含 .umd 的 UMDs 文件夹")
    ap.add_argument("--selftest", action="store_true",
                    help="不开窗口，只扫描并解析第一个条目，写自检日志")
    ap.add_argument("--selftest-gui", action="store_true",
                    help="创建并立即销毁隐藏窗口，验证 tkinter 可用")
    args = ap.parse_args()
    folder = Path(args.folder) if args.folder else None
    if args.selftest:
        if not folder:
            ap.error("--selftest 需要文件夹参数")
        raise SystemExit(run_selftest(folder))
    if args.selftest_gui:
        try:
            root = tk.Tk()
            root.withdraw()
            SubtitleEditor(root, folder)
            root.update_idletasks()
            root.update()
            root.destroy()
            _log_path("subtitle_editor_gui_selftest.txt").write_text(
                "RESULT=OK", encoding="utf-8")
            raise SystemExit(0)
        except SystemExit:
            raise
        except Exception:
            import traceback
            _log_path("subtitle_editor_gui_selftest.txt").write_text(
                traceback.format_exc(), encoding="utf-8")
            raise SystemExit(1)

    try:
        try:
            from tkinterdnd2 import DND_FILES, TkinterDnD  # type: ignore
            root = TkinterDnD.Tk()
            dnd_available = True
        except Exception:  # noqa: BLE001
            root = tk.Tk()
            dnd_available = False

        app = SubtitleEditor(root, folder)

        if dnd_available:
            def on_drop(event):
                paths = root.tk.splitlist(event.data)
                if paths:
                    p = Path(paths[0])
                    app.open_folder(p if p.is_dir() else p.parent)
            root.drop_target_register(DND_FILES)
            root.dnd_bind("<<Drop>>", on_drop)

        root.mainloop()
    except Exception:
        import traceback
        log = _log_path("subtitle_editor_error.txt")
        log.write_text(traceback.format_exc(), encoding="utf-8")
        try:
            messagebox.showerror("启动失败", f"错误日志：\n{log}")
        except Exception:  # noqa: BLE001
            pass
        raise


if __name__ == "__main__":
    main()
