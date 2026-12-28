# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller 打包配置（免安装 Python，解压即用）

产物（输出到 dist\\SubtitleTool\\）:
  自动字幕.exe       命令行版（控制台）
  视频字幕工具.exe   图形界面版（双击运行）

依赖库全部打进 _internal\\；运行期资源（tools\\ffmpeg.exe、cuda_stub\\、
models\\、settings.json）放在 exe 同目录，由 build_portable.ps1 复制过去。

构建命令:
  pyinstaller build_portable.spec --noconfirm --clean
"""

from PyInstaller.utils.hooks import collect_all

# ---- 收集重型依赖的二进制/数据/隐式导入 ----
PACKAGES = [
    "ctranslate2",
    "faster_whisper",
    "onnxruntime",
    "av",
    "tokenizers",
    "huggingface_hub",
    "numpy",
]

datas, binaries, hiddenimports = [], [], []
for pkg in PACKAGES:
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as e:  # 缺少某个包时不让整个构建失败
        print(f"[spec] 跳过 {pkg}: {e}")

hiddenimports += [
    "faster_whisper.vad",
    "faster_whisper.audio",
    "faster_whisper.transcribe",
    "faster_whisper.feature_extractor",
    "ctranslate2.converters",
]

EXCLUDES = [
    "matplotlib", "pandas", "scipy", "torch", "torchaudio", "torchvision",
    "PyQt5", "PyQt6", "PySide2", "PySide6", "IPython", "jupyter",
    "notebook", "pytest", "tensorflow", "sklearn", "PIL.ImageQt",
]

COMMON = dict(
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
)

# ---- 1) 命令行程序 ----
a_cli = Analysis(["auto_subtitle.py"], **COMMON)
pyz_cli = PYZ(a_cli.pure)
exe_cli = EXE(
    pyz_cli,
    a_cli.scripts,
    [],
    exclude_binaries=True,
    name="自动字幕",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)

# ---- 2) 图形界面程序 ----
a_gui = Analysis(["subtitle_gui.pyw"], **COMMON)
pyz_gui = PYZ(a_gui.pure)
exe_gui = EXE(
    pyz_gui,
    a_gui.scripts,
    [],
    exclude_binaries=True,
    name="视频字幕工具",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

# ---- 3) 合并到同一输出目录 ----
coll = COLLECT(
    exe_cli,
    a_cli.binaries,
    a_cli.datas,
    exe_gui,
    a_gui.binaries,
    a_gui.datas,
    strip=False,
    upx=False,
    name="SubtitleTool",
)
