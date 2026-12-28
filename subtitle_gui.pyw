#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
视频自动中文字幕 - 图形界面版
双击运行本文件即可（.pyw 不弹黑窗口）。
功能：选择视频 -> 自动启动翻译服务 -> 识别+翻译+生成字幕
内置选项：硬字幕、输出位置。
底层复用 auto_subtitle.py，命令行用法不受影响。
"""

import os
import queue
import socket
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

BASE = (os.path.dirname(os.path.abspath(sys.executable))
        if getattr(sys, "frozen", False)
        else os.path.dirname(os.path.abspath(__file__)))
SUBTITLE_SCRIPT = os.path.join(BASE, "auto_subtitle.py")
SUBTITLE_EXE = os.path.join(BASE, "auto_subtitle.exe")  # 打包版命令行程序
SERVER_BAT = os.path.join(BASE, "start_llama_server.bat")
SETTINGS_FILE = os.path.join(BASE, "settings.json")


def subtitle_cmd():
    """返回调用底层字幕程序的命令前缀（源码运行 / 打包环境）"""
    if getattr(sys, "frozen", False) and os.path.isfile(SUBTITLE_EXE):
        return [SUBTITLE_EXE]
    return [sys.executable, SUBTITLE_SCRIPT]

VIDEO_TYPES = [("视频文件", "*.mp4 *.mkv *.mov *.avi *.flv *.ts"),
               ("所有文件", "*.*")]


def load_settings():
    import json
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_settings(data):
    import json
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def parse_host_port(url):
    from urllib.parse import urlparse
    u = urlparse(url if "://" in url else "http://" + url)
    return u.hostname or "127.0.0.1", u.port or 80


def server_up(url):
    host, port = parse_host_port(url)
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def is_local(url):
    host, _ = parse_host_port(url)
    return host in ("127.0.0.1", "localhost")


class SubtitleApp:
    def __init__(self, root):
        self.root = root
        self.files = []
        self.running = False
        self.queue = queue.Queue()
        settings = load_settings()

        root.title("视频自动中文字幕")
        root.geometry("760x600")

        # ---- 顶部：文件选择 ----
        top = ttk.LabelFrame(root, text="视频列表")
        top.pack(fill="both", expand=False, padx=10, pady=6)

        btn_row = ttk.Frame(top)
        btn_row.pack(fill="x", padx=6, pady=4)
        ttk.Button(btn_row, text="添加视频...", command=self.add_files).pack(side="left")
        ttk.Button(btn_row, text="清空列表", command=self.clear_files).pack(side="left", padx=6)

        self.listbox = tk.Listbox(top, height=4)
        self.listbox.pack(fill="x", padx=6, pady=(0, 6))

        # ---- 选项 ----
        opt = ttk.LabelFrame(root, text="选项")
        opt.pack(fill="x", padx=10, pady=4)

        self.burn_var = tk.BooleanVar(value=True)
        self.burn_chk = ttk.Checkbutton(opt, text="烧录硬字幕（任何播放器可见，耗时较长）",
                                        variable=self.burn_var)
        self.burn_chk.pack(anchor="w", padx=8, pady=2)

        self.srt_only_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(opt, text="只生成字幕文件（不输出视频，速度最快）",
                        variable=self.srt_only_var,
                        command=self.toggle_srt_only).pack(anchor="w", padx=8, pady=2)

        api_row = ttk.Frame(opt)
        api_row.pack(fill="x", padx=8, pady=2)
        ttk.Label(api_row, text="翻译服务地址:").pack(side="left")
        self.api_var = tk.StringVar(value=settings.get("api_url", "http://127.0.0.1:8080"))
        ttk.Entry(api_row, textvariable=self.api_var).pack(side="left", fill="x",
                                                          expand=True, padx=4)
        ttk.Button(api_row, text="检测", command=self.refresh_server_status).pack(side="left")

        key_row = ttk.Frame(opt)
        key_row.pack(fill="x", padx=8, pady=2)
        ttk.Label(key_row, text="API Key:").pack(side="left")
        self.key_var = tk.StringVar(value=settings.get("api_key", ""))
        self.key_entry = ttk.Entry(key_row, textvariable=self.key_var, show="*")
        self.key_entry.pack(side="left", fill="x", expand=True, padx=4)
        self.show_key_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(key_row, text="显示", variable=self.show_key_var,
                        command=self.toggle_key_visible).pack(side="left")

        out_row = ttk.Frame(opt)
        out_row.pack(fill="x", padx=8, pady=2)
        ttk.Label(out_row, text="输出目录:").pack(side="left")
        self.out_var = tk.StringVar(value="")
        ttk.Entry(out_row, textvariable=self.out_var).pack(side="left", fill="x",
                                                          expand=True, padx=4)
        ttk.Button(out_row, text="浏览...", command=self.choose_out).pack(side="left")
        ttk.Label(opt, foreground="#666",
                  text="输出目录留空 = 视频同目录（文件名.zh.mp4 + 同名 .srt；"
                       "只生成字幕时仅有 .zh.srt）；API Key 留空表示本地服务，"
                       "填写后以明文保存在 settings.json"
                  ).pack(anchor="w", padx=8, pady=(0, 4))

        # ---- 操作按钮 ----
        run_row = ttk.Frame(root)
        run_row.pack(fill="x", padx=10, pady=6)
        self.server_btn = ttk.Button(run_row, text="启动翻译服务",
                                     command=self.start_server)
        self.server_btn.pack(side="left")
        self.status_lbl = ttk.Label(run_row, text="")
        self.status_lbl.pack(side="left", padx=8)
        self.run_btn = ttk.Button(run_row, text="开始生成字幕", command=self.start_run)
        self.run_btn.pack(side="right")

        # ---- 日志 ----
        log_frame = ttk.LabelFrame(root, text="运行日志")
        log_frame.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        self.log_text = scrolledtext.ScrolledText(log_frame, height=14, state="disabled",
                                                  font=("Consolas", 9))
        self.log_text.pack(fill="both", expand=True, padx=4, pady=4)

        self.refresh_server_status()
        self.root.after(100, self.poll_queue)

    # ---------------- 界面辅助 ----------------
    def log(self, msg):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", msg + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def refresh_server_status(self):
        if server_up(self.api_var.get()):
            self.status_lbl.configure(text="翻译服务: 在线", foreground="#0a0")
            self.server_btn.configure(text="服务已运行")
        else:
            self.status_lbl.configure(text="翻译服务: 离线", foreground="#c00")
            self.server_btn.configure(text="启动翻译服务")

    def toggle_key_visible(self):
        self.key_entry.configure(show="" if self.show_key_var.get() else "*")

    def toggle_srt_only(self):
        """只生成字幕时，硬字幕选项没有意义，置灰并取消勾选"""
        if self.srt_only_var.get():
            self.burn_var.set(False)
            self.burn_chk.configure(state="disabled")
        else:
            self.burn_chk.configure(state="normal")
            self.burn_var.set(True)

    def add_files(self):
        paths = filedialog.askopenfilenames(title="选择视频", filetypes=VIDEO_TYPES)
        for p in paths:
            if p and p not in self.files:
                self.files.append(p)
                self.listbox.insert("end", p)

    def clear_files(self):
        if self.running:
            return
        self.files.clear()
        self.listbox.delete(0, "end")

    def choose_out(self):
        d = filedialog.askdirectory(title="选择输出目录")
        if d:
            self.out_var.set(d)

    # ---------------- 翻译服务 ----------------
    def start_server(self):
        if server_up():
            self.refresh_server_status()
            return
        url = self.api_var.get().strip()
        if not is_local(url):
            messagebox.showinfo(
                "提示",
                "当前翻译服务地址不是本机，无法自动启动。\n"
                "请确保目标机器上的模型服务已运行且地址可访问。")
            return
        if not os.path.isfile(SERVER_BAT):
            messagebox.showinfo(
                "提示",
                "本机没有 start_llama_server.bat（换电脑后正常）。\n"
                "请在本机启动任意 OpenAI 兼容模型服务（如 LM Studio / "
                "llama.cpp / Ollama），再把地址填到「翻译服务地址」。")
            return
        self.log("正在启动翻译服务（独立窗口，关闭该窗口即停止服务）...")
        try:
            subprocess.Popen(["cmd", "/c", "start", "llama-server", SERVER_BAT],
                             cwd=BASE)
        except Exception as e:
            self.log(f"启动失败: {e}")
            return

        def wait():
            import time
            for _ in range(60):
                if server_up(url):
                    self.queue.put(("status", None))
                    return
                time.sleep(2)
            self.queue.put(("log", "警告: 翻译服务 120 秒内未就绪，请检查服务窗口"))
        threading.Thread(target=wait, daemon=True).start()

    def ensure_server(self):
        url = self.api_var.get().strip()
        if server_up(url):
            return True
        if not is_local(url) or not os.path.isfile(SERVER_BAT):
            self.log(f"错误: 翻译服务 {url} 不可达。请检查地址/网络，"
                     "或先启动本地模型服务再重试")
            return False
        self.log("翻译服务未运行，正在自动启动...")
        self.start_server()
        import time
        for _ in range(60):
            if server_up(url):
                self.log("翻译服务已就绪")
                return True
            time.sleep(2)
        self.log("错误: 翻译服务启动失败，请手动双击 start_llama_server.bat")
        return False

    # ---------------- 主流程 ----------------
    def start_run(self):
        if self.running:
            return
        if not self.files:
            messagebox.showwarning("提示", "请先添加视频文件")
            return
        if not os.path.isfile(subtitle_cmd()[0]):
            messagebox.showerror("错误", "找不到字幕处理程序（auto_subtitle）")
            return

        files = list(self.files)
        out_dir = self.out_var.get().strip()
        burn = self.burn_var.get()
        srt_only = self.srt_only_var.get()
        api_url = self.api_var.get().strip()
        api_key = self.key_var.get().strip()
        save_settings({"api_url": api_url, "api_key": api_key})

        self.running = True
        self.run_btn.configure(state="disabled")
        self.server_btn.configure(state="disabled")
        threading.Thread(target=self.run_worker,
                         args=(files, out_dir, burn, srt_only, api_url, api_key),
                         daemon=True).start()

    def run_worker(self, files, out_dir, burn, srt_only, api_url, api_key):
        try:
            if not self.ensure_server():
                self.queue.put(("done", "翻译服务不可用，已中止"))
                return
            total = len(files)
            ok_count = 0
            for i, video in enumerate(files, 1):
                self.queue.put(("log", f"\n===== ({i}/{total}) {os.path.basename(video)} ====="))
                cmd = subtitle_cmd() + [video, "--api-url", api_url]
                if api_key:
                    cmd += ["--api-key", api_key]
                if srt_only:
                    cmd.append("--srt-only")
                elif burn:
                    cmd.append("--burn")
                if out_dir:
                    stem = os.path.splitext(os.path.basename(video))[0]
                    cmd += ["-o", os.path.join(out_dir, stem + (".zh.srt" if srt_only
                                                               else ".zh.mp4"))]

                env = dict(os.environ, PYTHONIOENCODING="utf-8")
                proc = subprocess.Popen(cmd, cwd=BASE, env=env,
                                        stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT,
                                        text=True, encoding="utf-8", errors="replace")
                for line in proc.stdout:
                    self.queue.put(("log", line.rstrip()))
                proc.wait()
                if proc.returncode == 0:
                    ok_count += 1
                else:
                    self.queue.put(("log", f"该视频处理失败（退出码 {proc.returncode}）"))
            self.queue.put(("done", f"全部完成：成功 {ok_count}/{total}"))
        except Exception as e:
            self.queue.put(("done", f"出错: {e}"))

    # ---------------- 队列轮询（线程安全更新界面） ----------------
    def poll_queue(self):
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                if kind == "log":
                    self.log(payload)
                elif kind == "status":
                    self.refresh_server_status()
                elif kind == "done":
                    self.log(f"\n{payload}")
                    self.running = False
                    self.run_btn.configure(state="normal")
                    self.server_btn.configure(state="normal")
                    self.refresh_server_status()
        except queue.Empty:
            pass
        self.root.after(100, self.poll_queue)


def main():
    root = tk.Tk()
    SubtitleApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
