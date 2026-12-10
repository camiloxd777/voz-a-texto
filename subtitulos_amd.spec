# -*- mode: python ; coding: utf-8 -*-
"""Separate AMD Radeon + Vulkan build; no NVIDIA CUDA."""

from importlib.util import find_spec
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

fw_datas, fw_binaries, fw_hidden = collect_all("faster_whisper")
argos_datas, argos_binaries, argos_hidden = collect_all("argostranslate")
stable_datas, stable_binaries, stable_hidden = collect_all("stable_whisper")

venv_site = Path(r"D:\subtitulos\.venv\Lib\site-packages")

extra_datas = []
extra_binaries = []
extra_hidden = []
for package in ("torchaudio", "torchcodec", "torchvision"):
    if find_spec(package):
        try:
            d, b, h = collect_all(package)
            extra_datas += d
            extra_binaries += b
            extra_hidden += h
        except Exception:
            pass

ffmpeg_dir = venv_site / "imageio_ffmpeg" / "binaries"
ffmpeg_exe = next(ffmpeg_dir.glob("ffmpeg*.exe"), None)
ffmpeg_binaries = [(str(ffmpeg_exe), ".")] if ffmpeg_exe else []

icon_file = Path(r"D:\subtitulos\assets\app_icon.ico")

wdir = Path(r"D:\subtitulos\whisper")
whisper_datas = []
if wdir.is_dir():
    for f in wdir.rglob("*"):
        if f.is_file():
            rel = f.relative_to(wdir)
            whisper_datas.append((str(f), str(Path("whisper") / rel.parent)))

a = Analysis(
    ["gui_amd.py"],
    pathex=[],
    binaries=fw_binaries + argos_binaries + stable_binaries + extra_binaries + ffmpeg_binaries,
    datas=(
        fw_datas + argos_datas + stable_datas + extra_datas + whisper_datas
        + ([(str(icon_file), ".")] if icon_file.exists() else [])
    ),
    hiddenimports=(
        fw_hidden + argos_hidden + stable_hidden + extra_hidden
        + ["ctranslate2", "imageio_ffmpeg", "av", "psutil", "stable_whisper", "torchaudio", "torchcodec"]
    ),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="subtitulos",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(icon_file) if icon_file.exists() else None,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    a.zipfiles,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="subtitulos_amd",
)
