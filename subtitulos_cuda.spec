# -*- mode: python ; coding: utf-8 -*-
"""Separate NVIDIA CUDA build; no Vulkan whisper component."""

from importlib.util import find_spec
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

fw_datas, fw_binaries, fw_hidden = collect_all("faster_whisper")
argos_datas, argos_binaries, argos_hidden = collect_all("argostranslate")
stable_datas, stable_binaries, stable_hidden = collect_all("stable_whisper")

venv_site = Path(r"D:\subtitulos\.venv\Lib\site-packages")

# Extra pieces that may be pulled dynamically by stable-ts / torchaudio.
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

cuda_files = [
    venv_site / "nvidia" / "cublas" / "bin" / "cublas64_12.dll",
    venv_site / "nvidia" / "cublas" / "bin" / "cublasLt64_12.dll",
    venv_site / "nvidia" / "cuda_runtime" / "bin" / "cudart64_12.dll",
]
cuda_binaries = [(str(p), "nvidia") for p in cuda_files if p.exists()]

ffmpeg_dir = venv_site / "imageio_ffmpeg" / "binaries"
ffmpeg_exe = next(ffmpeg_dir.glob("ffmpeg*.exe"), None)
ffmpeg_binaries = [(str(ffmpeg_exe), ".")] if ffmpeg_exe else []

icon_file = Path(r"D:\subtitulos\assets\app_icon.ico")

a = Analysis(
    ["gui_cuda.py"],
    pathex=[],
    binaries=fw_binaries + argos_binaries + stable_binaries + extra_binaries + cuda_binaries + ffmpeg_binaries,
    datas=fw_datas + argos_datas + stable_datas + extra_datas + ([(str(icon_file), ".")] if icon_file.exists() else []),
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
    name="subtitulos_cuda",
)
