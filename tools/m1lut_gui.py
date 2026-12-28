#!/usr/bin/env python3
"""Small Windows GUI for the M1 second-page CUBE converter.

This is a PC-side tool only. It never accesses a camera or writes an SD card.
The frozen build embeds the precomputed sample data from M1_LUT_Converter.
"""
from __future__ import annotations

import json
import os
import queue
import shutil
import struct
import sys
import threading
import time
import traceback
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

FROZEN = bool(getattr(sys, "frozen", False))
HERE = Path(__file__).resolve().parent
if FROZEN:
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", HERE))
else:
    # Development layout: outputs/lut_m9/M1_LUT_Converter/tools
    RESOURCE_DIR = HERE.parents[2] / "outputs" / "lut_m9" / "M1_LUT_Converter" / "tools"


def load_engine():
    """Load the existing offline fitter with its bundled sample table."""
    if not FROZEN:
        sys.path.insert(0, str(RESOURCE_DIR))
    old_cwd = os.getcwd()
    try:
        # lut.py and cube2look.py resolve samples.npz next to their module.
        os.chdir(RESOURCE_DIR)
        import cube2look as K  # noqa: PLC0415
        import pack_m1_lut as P  # noqa: PLC0415
    finally:
        os.chdir(old_cwd)
    return K, P


def collect_inputs(raw_paths):
    """Expand files/folders, preserve user order, validate the 1-26 bank rules."""
    files = []
    for raw in raw_paths:
        p = Path(raw).expanduser()
        if p.is_dir():
            candidates = sorted(
                (x for x in p.iterdir() if x.is_file() and x.suffix.lower() == ".cube"),
                key=lambda x: x.name.casefold(),
            )
            if not candidates:
                raise ValueError(f"文件夹里没有 .cube 文件：{p}")
            files.extend(candidates)
        elif p.is_file():
            if p.suffix.lower() != ".cube":
                raise ValueError(f"只支持 .cube 文件：{p.name}")
            files.append(p)
        else:
            raise ValueError(f"找不到文件：{p}")
    unique = []
    seen = set()
    for p in files:
        key = str(p.resolve()).casefold()
        if key not in seen:
            seen.add(key)
            unique.append(p.resolve())
    if not 1 <= len(unique) <= BANK_MAX:
        raise ValueError("每次请选择 1～26 个 .cube 文件。")
    names = [p.stem for p in unique]
    folded = [n.casefold() for n in names]
    if len(set(folded)) != len(folded):
        raise ValueError("文件名不能重复（扩展名前的名称相同也算重复）。")
    if "徕卡m9" in folded:
        raise ValueError("徕卡M9 已经内置在相机中，不需要再次添加。")
    return unique


BANK_MAGIC = 0x3141334C
BANK_PROFILE_SIZE = 352
BANK_MAX = 26
BANK_LABEL_OFFSET = 132
BANK_LABEL_SIZE = 220
HUE_NODES = (2000, 7983, 13513, 19673, 23125, 23441, 23613, 24563,
             25913, 28125, 29563, 32925, 34735, 41233, 51291, 55819,
             57555, 57679, 59749, 59885, 60365, 62165, 62259, 64843)


def _validate_profile(rec, index):
    """Mirror the camera's validation of a 352-byte external A profile."""
    if len(rec) != BANK_PROFILE_SIZE:
        raise ValueError(f"现有色表第 {index + 1} 项长度不正确。")
    mode, key = struct.unpack_from("<II", rec, 104)
    matrices = rec[89]
    black, matrix, gamma = struct.unpack_from("<III", rec, 92)
    if (key >> 24) != 0x6C or mode != 40 or matrices != 0 or black or matrix or gamma:
        raise ValueError(f"现有色表第 {index + 1} 项不是兼容的 M1 外置 LUT。")
    last = -1
    for i, origin in enumerate(HUE_NODES):
        turn = rec[3 * i + 2]
        if turn >= 128:
            turn -= 256
        h = origin + 32 * turn
        if h <= last or h > 65535:
            raise ValueError(f"现有色表第 {index + 1} 项的色相数据无效。")
        last = h
    if sum(rec[i] + rec[i + 1] for i in range(72, 88)) != 4095:
        raise ValueError(f"现有色表第 {index + 1} 项的亮度曲线无效。")
    if not any(rec[BANK_LABEL_OFFSET:BANK_LABEL_OFFSET + BANK_LABEL_SIZE]):
        raise ValueError(f"现有色表第 {index + 1} 项缺少图标文字。")


def read_existing_bank(data):
    """Validate an existing M1LUT.BIN and return its original profile bytes."""
    if len(data) < 16 + BANK_PROFILE_SIZE or (len(data) - 16) % BANK_PROFILE_SIZE:
        raise ValueError("不是有效的 M1LUT.BIN：文件长度不正确。")
    magic, count, size, _checksum = struct.unpack_from("<4I", data, 0)
    if magic != BANK_MAGIC:
        raise ValueError("不是有效的 M1LUT.BIN：文件头不匹配（请不要选择 M1PLUS.BIN 或 firmware.bin）。")
    if not 1 <= count <= BANK_MAX:
        raise ValueError("现有 M1LUT.BIN 中的 LUT 数量无效。")
    if size != BANK_PROFILE_SIZE or len(data) != 16 + count * BANK_PROFILE_SIZE:
        raise ValueError("现有 M1LUT.BIN 的长度与 LUT 数量不一致。")
    if sum(struct.unpack_from(f"<{len(data) // 4}I", data)) & 0xFFFFFFFF:
        raise ValueError("现有 M1LUT.BIN 校验失败，文件可能已损坏。")
    profiles = []
    keys = set()
    for i in range(count):
        start = 16 + i * BANK_PROFILE_SIZE
        rec = bytes(data[start:start + BANK_PROFILE_SIZE])
        _validate_profile(rec, i)
        key = struct.unpack_from("<I", rec, 108)[0]
        if key in keys:
            raise ValueError("现有 M1LUT.BIN 中存在重复的 LUT 标识。")
        keys.add(key)
        profiles.append(rec)
    return profiles


def _fit_cubes(files, progress=None, K=None, P=None):
    entries = []
    for idx, p in enumerate(files, 1):
        if progress:
            progress(idx, len(files), f"正在拟合 {p.name}")
        try:
            target = K.lut.Cube.read(str(p))
            if target.dim != 3:
                raise ValueError("需要三维 LUT（LUT_3D_SIZE）。")
            fit = K.describe(*K.convert(target))
            entries.append(P.item(p.stem, fit))
        except Exception as exc:
            raise ValueError(f"{p.name}：{exc}") from exc
        if progress:
            progress(idx, len(files), f"{p.name} 已拟合")
    return entries


def _write_bank(out_path, data, source_existing=None):
    out_path.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if source_existing is not None and out_path.resolve() == Path(source_existing).resolve():
        src = Path(source_existing)
        candidate = src.with_name(src.name + ".bak")
        if not candidate.exists():
            shutil.copy2(src, candidate)
            backup = candidate
        elif candidate.read_bytes() != src.read_bytes():
            stamp = time.strftime("%Y%m%d_%H%M%S")
            candidate = src.with_name(f"{src.stem}.bak_{stamp}{src.suffix}")
            n = 1
            while candidate.exists():
                candidate = src.with_name(f"{src.stem}.bak_{stamp}_{n}{src.suffix}")
                n += 1
            shutil.copy2(src, candidate)
            backup = candidate
        else:
            backup = candidate
    tmp = out_path.with_name(out_path.name + ".tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, out_path)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    return backup


def convert_files(files, out_path, progress=None, K=None, P=None):
    """Fit 1-26 cubes into one M1LUT.BIN and write it atomically."""
    if K is None or P is None:
        K, P = load_engine()
    if not 1 <= len(files) <= BANK_MAX:
        raise ValueError("每次请选择 1～26 个 .cube 文件。")
    out_path = Path(out_path)
    if out_path.name.upper() != "M1LUT.BIN":
        raise ValueError("输出文件名必须是 M1LUT.BIN。")
    entries = _fit_cubes(files, progress, K, P)
    data = P.bank(entries)
    _write_bank(out_path, data)
    if progress:
        progress(len(files), len(files), "M1LUT.BIN 已生成")
    return len(data)


def convert_append(existing_path, files, out_path, progress=None, K=None, P=None):
    """Read an existing bank, append new profiles, and write a valid bank.

    Existing records are preserved byte-for-byte. At most 26 external LUTs total.
    Returns (output_bytes, total_lut_count, backup_path_or_None).
    """
    if K is None or P is None:
        K, P = load_engine()
    if not 1 <= len(files) <= BANK_MAX:
        raise ValueError("每次请选择 1～26 个 .cube 文件。")
    out_path = Path(out_path)
    if out_path.name.upper() != "M1LUT.BIN":
        raise ValueError("输出文件名必须是 M1LUT.BIN。")
    existing_path = Path(existing_path)
    try:
        existing = read_existing_bank(existing_path.read_bytes())
    except OSError as exc:
        raise ValueError(f"无法读取现有 M1LUT.BIN：{existing_path}（{exc}）") from exc
    remaining = BANK_MAX - len(existing)
    if remaining <= 0:
        raise ValueError(f"现有色表已有 {len(existing)} 个 LUT，已达到最多 26 个的上限。")
    if len(files) > remaining:
        raise ValueError(
            f"现有色表已有 {len(existing)} 个 LUT，还能添加 {remaining} 个；"
            f"本次选择了 {len(files)} 个。请减少新文件，或先重新生成整套色表。"
        )
    entries = _fit_cubes(files, progress, K, P)
    existing_keys = {struct.unpack_from("<I", rec, 108)[0] for rec in existing}
    existing_labels = {rec[BANK_LABEL_OFFSET:BANK_LABEL_OFFSET + BANK_LABEL_SIZE] for rec in existing}
    duplicates = []
    for p, rec in zip(files, entries):
        key = struct.unpack_from("<I", rec, 108)[0]
        label = rec[BANK_LABEL_OFFSET:BANK_LABEL_OFFSET + BANK_LABEL_SIZE]
        if key in existing_keys or label in existing_labels:
            duplicates.append(p.name)
    if duplicates:
        raise ValueError("以下文件与现有色表中的 LUT 重复（同名或同一色彩）：\n" + "\n".join(duplicates))
    data = P.bank(existing + entries)
    backup = _write_bank(out_path, data, source_existing=existing_path)
    if progress:
        progress(len(files), len(files), "M1LUT.BIN 已更新")
    return len(data), len(existing) + len(entries), backup


def run_cli(args):
    """Headless mode used for automated verification and scripting."""
    out = None
    existing = None
    inputs = []
    i = 0
    while i < len(args):
        if args[i] == "--out":
            if i + 1 >= len(args):
                raise ValueError("--out 后面需要输出路径。")
            out = Path(args[i + 1])
            i += 2
        elif args[i] == "--append":
            if i + 1 >= len(args):
                raise ValueError("--append 后面需要现有的 M1LUT.BIN 路径。")
            existing = Path(args[i + 1])
            i += 2
        else:
            inputs.append(args[i])
            i += 1
    if out is None:
        out = Path.cwd() / "M1LUT.BIN"
    files = collect_inputs(inputs)

    def progress(done, total, text):
        print(f"[{done}/{total}] {text}", flush=True)

    if existing is None:
        size = convert_files(files, out, progress)
        print(f"OK: {out} ({len(files)} LUT, {size} bytes)", flush=True)
    else:
        size, total, backup = convert_append(existing, files, out, progress)
        print(f"OK: {out} (+{len(files)}, {total} LUT total, {size} bytes, backup={backup})", flush=True)
    return 0


def _simulate_drop(root, paths):
    """Inject a real WM_DROPFILES message; used only by the --drop-test check."""
    import ctypes
    header = struct.pack("<IiiII", 20, 0, 0, 0, 1)
    payload = header + ("\0".join(str(p) for p in paths) + "\0\0").encode("utf-16le")
    kernel = ctypes.windll.kernel32
    kernel.GlobalAlloc.restype = ctypes.c_void_p
    kernel.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel.GlobalLock.restype = ctypes.c_void_p
    kernel.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel.GlobalUnlock.argtypes = [ctypes.c_void_p]
    hdrop = kernel.GlobalAlloc(0x0002, len(payload))
    ptr = kernel.GlobalLock(hdrop)
    ctypes.memmove(ptr, payload, len(payload))
    kernel.GlobalUnlock(hdrop)
    send = ctypes.windll.user32.SendMessageW
    send.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    send.restype = ctypes.c_ssize_t
    send(root.winfo_id(), 0x233, hdrop, 0)


def _install_drop_hook(root, callback):
    """Install a native WM_DROPFILES hook with correct 64-bit prototypes.

    Do not use windnd here: its ANSI Get/SetWindowLongPtr calls return a
    truncated value for Tk's window procedure on this 64-bit build, and the
    next CallWindowProc jumps to a bad address (BEX64 / 0xc0000409).  Keep the
    WNDPROC callback referenced for the lifetime of the Tk root.
    """
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    s = ctypes.windll.shell32
    p = ctypes.c_void_p
    hwnd = p(root.winfo_id())
    GWLP_WNDPROC = -4
    WM_DROPFILES = 0x0233

    get = u.GetWindowLongPtrW
    get.argtypes = [p, ctypes.c_int]
    get.restype = p
    setw = u.SetWindowLongPtrW
    setw.argtypes = [p, ctypes.c_int, p]
    setw.restype = p
    call = u.CallWindowProcW
    call.argtypes = [p, p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    call.restype = ctypes.c_ssize_t
    accept = s.DragAcceptFiles
    accept.argtypes = [p, ctypes.c_int]
    accept.restype = None
    query = s.DragQueryFileW
    query.argtypes = [p, ctypes.c_uint, p, ctypes.c_uint]
    query.restype = ctypes.c_uint
    finish = s.DragFinish
    finish.argtypes = [p]
    finish.restype = None

    old_proc = get(hwnd, GWLP_WNDPROC)
    if not old_proc:
        raise OSError("GetWindowLongPtrW failed")
    proc_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, p, ctypes.c_uint,
                                   ctypes.c_size_t, ctypes.c_ssize_t)

    def wnd_proc(h, msg, wp, lp):
        if msg == WM_DROPFILES:
            try:
                count = query(p(wp), 0xFFFFFFFF, None, 0)
                paths = []
                for i in range(count):
                    n = query(p(wp), i, None, 0)
                    if not n:
                        continue
                    buf = ctypes.create_unicode_buffer(n + 1)
                    if query(p(wp), i, buf, n + 1):
                        paths.append(buf.value)
                finish(p(wp))
                if paths:
                    callback(paths)
            except Exception:
                pass
            return 0
        return call(old_proc, h, msg, wp, lp)

    proc = proc_type(wnd_proc)
    setw(hwnd, GWLP_WNDPROC, ctypes.cast(proc, p))
    accept(hwnd, 1)
    root._drop_hook_proc = proc
    root._drop_hook_old = old_proc


def run_gui(initial_paths=None, smoke=False, drop_test=None, drop_result=None):
    import tkinter as tk  # noqa: PLC0415
    from tkinter import filedialog, messagebox, ttk  # noqa: PLC0415

    # Crisp fonts on scaled Windows desktops; harmless elsewhere.
    try:
        import ctypes  # noqa: PLC0415
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    BG = "#f4f6f8"
    CARD = "#ffffff"
    INK = "#17212b"
    MUTED = "#64748b"
    ACCENT = "#e05a2b"
    ACCENT_HOVER = "#c94a20"
    BORDER = "#dbe2ea"

    root = tk.Tk()
    root.title("小蚁 M1 · LUT 转换工具")
    root.configure(bg=BG)
    root.geometry("760x590")
    root.minsize(700, 530)
    try:
        root.iconbitmap(default=str(Path(sys.executable).with_suffix(".ico")) if FROZEN else "")
    except Exception:
        pass

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=INK,
                    rowheight=30, font=("Microsoft YaHei UI", 10), borderwidth=0)
    style.configure("Treeview.Heading", background="#eef2f6", foreground=INK,
                    font=("Microsoft YaHei UI", 10, "bold"), relief="flat", padding=6)
    style.map("Treeview", background=[("selected", "#dce9f7")],
              foreground=[("selected", INK)])
    style.configure("Horizontal.TProgressbar", troughcolor="#e7edf3",
                    background=ACCENT, lightcolor=ACCENT, darkcolor=ACCENT, bordercolor="#e7edf3")

    header = tk.Frame(root, bg="#182430", height=100)
    header.pack(fill="x")
    header.pack_propagate(False)
    tk.Label(header, text="小蚁 M1 · LUT 转换工具", bg="#182430", fg="#ffffff",
             font=("Microsoft YaHei UI", 20, "bold")).pack(anchor="w", padx=28, pady=(20, 2))
    tk.Label(header, text="将 .cube 转换并打包成相机可用的 M1LUT.BIN", bg="#182430",
             fg="#cbd5e1", font=("Microsoft YaHei UI", 10)).pack(anchor="w", padx=30)

    body = tk.Frame(root, bg=BG)
    body.pack(fill="both", expand=True, padx=24, pady=18)
    top = tk.Frame(body, bg=BG)
    top.pack(fill="x")
    tk.Label(top, text="待转换的 CUBE 文件", bg=BG, fg=INK,
             font=("Microsoft YaHei UI", 11, "bold")).pack(side="left")
    count_label = tk.Label(top, text="已选 0 / 26", bg=BG, fg=MUTED,
                           font=("Microsoft YaHei UI", 10))
    count_label.pack(side="right")

    list_frame = tk.Frame(body, bg=CARD, highlightthickness=1,
                          highlightbackground=BORDER, highlightcolor=BORDER)
    list_frame.pack(fill="both", expand=True, pady=(8, 12))
    tree = ttk.Treeview(list_frame, columns=("name", "size", "state"),
                        show="headings", selectmode="extended", height=8)
    tree.heading("name", text="文件名", anchor="w")
    tree.heading("size", text="大小", anchor="w")
    tree.heading("state", text="状态", anchor="w")
    tree.column("name", width=410, minwidth=240, stretch=True, anchor="w")
    tree.column("size", width=110, minwidth=90, stretch=False, anchor="w")
    tree.column("state", width=150, minwidth=110, stretch=False, anchor="w")
    yscroll = ttk.Scrollbar(list_frame, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=yscroll.set)
    tree.pack(side="left", fill="both", expand=True, padx=(2, 0), pady=2)
    yscroll.pack(side="right", fill="y", pady=2)
    empty_hint = tk.Label(list_frame, text="还没有选择文件\n点击下方「添加 CUBE 文件」开始",
                          bg=CARD, fg="#94a3b8", justify="center",
                          font=("Microsoft YaHei UI", 11))
    empty_hint.place(relx=0.5, rely=0.55, anchor="center")

    controls = tk.Frame(body, bg=BG)
    controls.pack(fill="x")

    def make_button(parent, text, command, primary=False, width=None):
        btn = tk.Button(parent, text=text, command=command, relief="flat", bd=0,
                        font=("Microsoft YaHei UI", 10, "bold" if primary else "normal"),
                        cursor="hand2", padx=14, pady=7,
                        bg=ACCENT if primary else "#e8edf3",
                        fg="#ffffff" if primary else INK,
                        activebackground=ACCENT_HOVER if primary else "#d8e1eb",
                        activeforeground="#ffffff" if primary else INK,
                        disabledforeground="#94a3b8")
        if width:
            btn.configure(width=width)
        return btn

    add_btn = make_button(controls, "＋ 添加 CUBE 文件", lambda: add_dialog(), primary=True)
    add_btn.pack(side="left")
    remove_btn = make_button(controls, "移除所选", lambda: remove_selected())
    remove_btn.pack(side="left", padx=(10, 0))
    clear_btn = make_button(controls, "清空列表", lambda: clear_all())
    clear_btn.pack(side="left", padx=(10, 0))

    tip = tk.Label(body, text="提示：把 .cube 文件或文件夹直接拖进此窗口，或拖到程序图标上。"
                              "徕卡 M9 已内置，无需添加。", bg=BG, fg=MUTED,
                   justify="left", anchor="w", font=("Microsoft YaHei UI", 9))
    tip.pack(fill="x", pady=(12, 8))

    footer = tk.Frame(body, bg=CARD, highlightthickness=1, highlightbackground=BORDER)
    footer.pack(fill="x", pady=(2, 0))
    inner = tk.Frame(footer, bg=CARD)
    inner.pack(fill="x", padx=14, pady=12)
    run_btn = make_button(inner, "生成 M1LUT.BIN", lambda: start_convert(), primary=True)
    run_btn.pack(side="left")
    append_btn = make_button(inner, "添加到现有 M1LUT.BIN", lambda: start_append())
    append_btn.pack(side="left", padx=(10, 0))
    open_btn = make_button(inner, "打开输出文件夹", lambda: open_output(), width=15)
    open_btn.pack(side="left", padx=(10, 0))
    open_btn.configure(state="disabled")
    status_var = tk.StringVar(value="请选择 1–26 个三维 CUBE 文件，再生成新色表或添加到现有 M1LUT.BIN。")
    status = tk.Label(body, textvariable=status_var, bg=BG, fg=INK, anchor="w",
                      font=("Microsoft YaHei UI", 9))
    status.pack(fill="x", pady=(8, 2))
    progress = ttk.Progressbar(body, orient="horizontal", mode="determinate",
                               maximum=100, style="Horizontal.TProgressbar")
    progress.pack(fill="x", pady=(2, 0))

    state = {"rows": [], "busy": False, "last_output": None, "job_mode": "new"}
    msg_queue = queue.Queue()

    def refresh_empty():
        if state["rows"]:
            empty_hint.place_forget()
        else:
            empty_hint.place(relx=0.5, rely=0.55, anchor="center")
        count_label.configure(text=f"已选 {len(state['rows'])} / 26")
        can_run = bool(state["rows"]) and not state["busy"]
        run_btn.configure(state="normal" if can_run else "disabled")
        append_btn.configure(state="normal" if can_run else "disabled")

    def set_busy(busy):
        state["busy"] = busy
        for b in (add_btn, remove_btn, clear_btn):
            b.configure(state="disabled" if busy else "normal")
        run_btn.configure(state="disabled" if busy or not state["rows"] else "normal")
        append_btn.configure(state="disabled" if busy or not state["rows"] else "normal")
        open_btn.configure(state="normal" if (not busy and state["last_output"]) else "disabled")

    def add_paths(paths, quiet=False):
        if state["busy"]:
            return
        rejected = []
        try:
            files = collect_inputs(paths)
        except Exception as exc:
            if not quiet:
                messagebox.showwarning("无法添加", str(exc), parent=root)
            return
        existing = {str(r["path"]).casefold() for r in state["rows"]}
        existing_names = {r["path"].stem.casefold() for r in state["rows"]}
        added = 0
        for p in files:
            if len(state["rows"]) >= BANK_MAX:
                rejected.append(f"最多 26 个，已忽略：{p.name}")
                continue
            if str(p).casefold() in existing or p.stem.casefold() in existing_names:
                continue
            if p.stem.casefold() == "徕卡m9":
                rejected.append(f"徕卡 M9 已内置：{p.name}")
                continue
            iid = tree.insert("", "end", values=(p.name, size_text(p), "等待转换"))
            state["rows"].append({"path": p, "iid": iid})
            existing.add(str(p).casefold())
            existing_names.add(p.stem.casefold())
            added += 1
        refresh_empty()
        if rejected:
            messagebox.showinfo("部分文件未加入", "\n".join(rejected), parent=root)
        elif added and not quiet:
            status_var.set(f"已加入 {added} 个文件，点击「生成 M1LUT.BIN」或「添加到现有 M1LUT.BIN」。")

    def size_text(p):
        try:
            n = p.stat().st_size
            return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{n / 1024:.0f} KB"
        except OSError:
            return "-"

    def add_dialog():
        if state["busy"]:
            return
        paths = filedialog.askopenfilenames(
            parent=root, title="选择 CUBE 文件（最多 26 个）",
            filetypes=[("CUBE 色彩查找表", "*.cube"), ("所有文件", "*.*")],
        )
        if paths:
            add_paths(list(paths))

    def remove_selected():
        if state["busy"]:
            return
        selected = set(tree.selection())
        if not selected:
            return
        state["rows"] = [r for r in state["rows"] if r["iid"] not in selected]
        for iid in selected:
            tree.delete(iid)
        refresh_empty()
        status_var.set(f"还剩 {len(state['rows'])} 个文件。")

    def clear_all():
        if state["busy"]:
            return
        state["rows"].clear()
        for iid in tree.get_children():
            tree.delete(iid)
        refresh_empty()
        status_var.set("列表已清空。")

    def open_output():
        if state["last_output"] and Path(state["last_output"]).exists():
            try:
                os.startfile(str(Path(state["last_output"]).parent))
            except Exception as exc:
                messagebox.showerror("无法打开文件夹", str(exc), parent=root)

    def default_output_dir():
        if FROZEN:
            return Path(sys.executable).resolve().parent
        return Path.home() / "Desktop"

    def set_row_state(index, text):
        if 0 <= index < len(state["rows"]):
            iid = state["rows"][index]["iid"]
            vals = list(tree.item(iid, "values"))
            vals[2] = text
            tree.item(iid, values=vals)

    def make_progress_cb(files):
        def progress_cb(done, total, text):
            idx = max(0, min(done - 1, len(files) - 1))
            if text.startswith("正在拟合"):
                # done is the 1-based file currently being fitted.
                msg_queue.put(("stage", (idx, "正在拟合", done - 1, total)))
            else:
                # done files are complete; the final status is done too.
                msg_queue.put(("stage", (idx, "已完成", done, total)))
        return progress_cb

    def poll_queue():
        if not root.winfo_exists():
            return
        try:
            while True:
                kind, payload = msg_queue.get_nowait()
                if kind == "stage":
                    idx, text, done, total = payload
                    set_row_state(idx, text)
                    status_var.set(text)
                    progress["value"] = (done / total * 100) if total else 0
                elif kind == "done":
                    path, count, size, backup = payload
                    state["last_output"] = str(path)
                    set_busy(False)
                    progress["value"] = 100
                    if state["job_mode"] == "append":
                        status_var.set(f"已更新：{path}（共 {count} 个 LUT，{size} 字节）")
                        backup_text = f"\n原文件备份：\n{backup}\n" if backup else ""
                        messagebox.showinfo(
                            "已添加到现有色表",
                            f"已更新：\n{path}\n\n现在共有 {count} 个外置 LUT。{backup_text}\n"
                            "下一步：正常关机后，把更新后的 M1LUT.BIN 放到 SD 卡根目录，\n"
                            "与 M1PLUS.BIN 并列，然后开机即可。",
                            parent=root,
                        )
                    else:
                        status_var.set(f"完成：{path}（{count} 个 LUT，{size} 字节）")
                        messagebox.showinfo(
                            "转换完成",
                            f"已生成：\n{path}\n\n共 {count} 个 LUT。\n\n"
                            "下一步：正常关机后，把 M1LUT.BIN 复制到 SD 卡根目录，\n"
                            "与 M1PLUS.BIN 并列。安全弹出后开机即可。\n"
                            "不要覆盖或修改主固件。",
                            parent=root,
                        )
                elif kind == "error":
                    idx, message, tb = payload
                    if idx is not None:
                        set_row_state(idx, "转换失败")
                    set_busy(False)
                    status_var.set("转换失败，请检查文件后重试。")
                    messagebox.showerror("转换失败", message, parent=root)
        except queue.Empty:
            pass
        root.after(80, poll_queue)

    def start_convert():
        if state["busy"] or not state["rows"]:
            return
        files = [r["path"] for r in state["rows"]]
        try:
            files = collect_inputs(files)
        except Exception as exc:
            messagebox.showwarning("无法转换", str(exc), parent=root)
            return
        default_name = "M1LUT.BIN"
        out = filedialog.asksaveasfilename(
            parent=root, title="保存 M1LUT.BIN",
            initialdir=str(default_output_dir()), initialfile=default_name,
            defaultextension=".bin",
            filetypes=[("M1 LUT 色表", "*.bin"), ("所有文件", "*.*")],
        )
        if not out:
            return
        out_path = Path(out)
        if out_path.name.upper() != "M1LUT.BIN":
            messagebox.showwarning("文件名不正确", "输出文件必须命名为 M1LUT.BIN。", parent=root)
            return
        state["last_output"] = None
        state["job_mode"] = "new"
        set_busy(True)
        progress["value"] = 0
        for i, r in enumerate(state["rows"]):
            set_row_state(i, "排队中")
        status_var.set("正在准备转换引擎…")

        def worker():
            try:
                K, P = load_engine()
                size = convert_files(files, out_path, make_progress_cb(files), K, P)
                msg_queue.put(("done", (out_path.resolve(), len(files), size, None)))
            except Exception as exc:
                tb = traceback.format_exc()
                idx = None
                msg_queue.put(("error", (idx, str(exc), tb)))

        threading.Thread(target=worker, daemon=True).start()

    def start_append():
        if state["busy"] or not state["rows"]:
            return
        files = [r["path"] for r in state["rows"]]
        try:
            files = collect_inputs(files)
        except Exception as exc:
            messagebox.showwarning("无法添加", str(exc), parent=root)
            return
        existing = filedialog.askopenfilename(
            parent=root, title="选择现有的 M1LUT.BIN",
            filetypes=[("M1 LUT 色表", "*.bin"), ("所有文件", "*.*")],
        )
        if not existing:
            return
        existing_path = Path(existing)
        try:
            profiles = read_existing_bank(existing_path.read_bytes())
        except Exception as exc:
            messagebox.showerror("无法读取现有色表", str(exc), parent=root)
            return
        remaining = BANK_MAX - len(profiles)
        if remaining <= 0:
            messagebox.showwarning(
                "已达到上限",
                f"现有色表已有 {len(profiles)} 个外置 LUT，最多只能有 26 个。\n"
                "请先减少现有项，或使用「生成 M1LUT.BIN」重新生成整套色表。",
                parent=root,
            )
            return
        if len(files) > remaining:
            messagebox.showwarning(
                "数量超出上限",
                f"现有色表已有 {len(profiles)} 个 LUT，还能添加 {remaining} 个；\n"
                f"本次选择了 {len(files)} 个。请减少新文件，或重新生成整套色表。",
                parent=root,
            )
            return
        out = filedialog.asksaveasfilename(
            parent=root, title="保存添加后的 M1LUT.BIN",
            initialdir=str(existing_path.parent), initialfile="M1LUT.BIN",
            defaultextension=".bin",
            filetypes=[("M1 LUT 色表", "*.bin"), ("所有文件", "*.*")],
        )
        if not out:
            return
        out_path = Path(out)
        if out_path.name.upper() != "M1LUT.BIN":
            messagebox.showwarning("文件名不正确", "输出文件必须命名为 M1LUT.BIN。", parent=root)
            return
        total_count = len(profiles) + len(files)
        same_file = out_path.resolve() == existing_path.resolve()
        if same_file:
            ok = messagebox.askyesno(
                "写回现有 M1LUT.BIN",
                f"现有 {len(profiles)} 个 LUT，新增 {len(files)} 个，共 {total_count} 个。\n\n"
                f"将写回：\n{existing_path}\n\n覆盖前会自动保留一份备份。继续？",
                parent=root,
            )
        else:
            ok = messagebox.askyesno(
                "确认添加",
                f"现有 {len(profiles)} 个 LUT，新增 {len(files)} 个，共 {total_count} 个。\n\n"
                f"保存到：\n{out_path}\n\n继续？",
                parent=root,
            )
        if not ok:
            return
        state["last_output"] = None
        state["job_mode"] = "append"
        set_busy(True)
        progress["value"] = 0
        for i, r in enumerate(state["rows"]):
            set_row_state(i, "排队中")
        status_var.set("正在读取现有色表并准备转换引擎…")

        def worker():
            try:
                K, P = load_engine()
                size, total, backup = convert_append(
                    existing_path, files, out_path, make_progress_cb(files), K, P
                )
                msg_queue.put(("done", (out_path.resolve(), total, size, backup)))
            except Exception as exc:
                tb = traceback.format_exc()
                msg_queue.put(("error", (None, str(exc), tb)))

        threading.Thread(target=worker, daemon=True).start()

    # Native Windows file drop onto the open window. windnd subclasses the
    # Tk HWND and forwards WM_DROPFILES; defer UI work until Tk's event loop.
    def on_window_drop(paths):
        root.after(0, lambda items=list(paths): add_paths(items))

    try:
        _install_drop_hook(root, on_window_drop)
        state["dnd_ready"] = True
    except Exception:
        state["dnd_ready"] = False

    # Initial paths: files/folders dragged onto the EXE, or command-line arguments.
    if initial_paths:
        add_paths(initial_paths, quiet=True)
        if state["rows"]:
            status_var.set(f"已加入 {len(state['rows'])} 个文件，可生成新色表或添加到现有 M1LUT.BIN。")
    refresh_empty()
    root.after(80, poll_queue)
    if drop_test:
        def run_drop_test():
            try:
                _simulate_drop(root, [drop_test])
            except Exception as exc:
                state["drop_error"] = str(exc)
        root.after(250, run_drop_test)

        def finish_drop_test():
            if drop_result:
                Path(drop_result).write_text(
                    json.dumps({
                        "dnd_ready": state.get("dnd_ready"),
                        "rows": [r["path"].name for r in state["rows"]],
                        "error": state.get("drop_error"),
                    }, ensure_ascii=False),
                    encoding="utf8",
                )
            root.destroy()
        root.after(1400, finish_drop_test)
    elif smoke:
        root.after(1800, root.destroy)
    root.mainloop()
    return 0


def main():
    args = sys.argv[1:]
    if "--cli" in args:
        args.remove("--cli")
        try:
            return run_cli(args)
        except Exception as exc:
            print(f"ERROR: {exc}", file=sys.stderr, flush=True)
            return 1
    if "--smoke-gui" in args:
        args.remove("--smoke-gui")
        return run_gui(initial_paths=args, smoke=True)
    if "--drop-test" in args:
        i = args.index("--drop-test")
        if i + 1 >= len(args):
            return 2
        drop_test = args[i + 1]
        del args[i:i + 2]
        drop_result = None
        if "--drop-result" in args:
            i = args.index("--drop-result")
            if i + 1 >= len(args):
                return 2
            drop_result = args[i + 1]
            del args[i:i + 2]
        return run_gui(initial_paths=args, drop_test=drop_test, drop_result=drop_result)
    return run_gui(initial_paths=args)


if __name__ == "__main__":
    raise SystemExit(main())
