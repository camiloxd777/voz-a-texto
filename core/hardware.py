"""Detección de hardware y recomendación (GPU vs CPU)."""

from __future__ import annotations

import platform
import subprocess
import sys
from typing import Any


def _run(cmd: list[str], timeout: int = 10) -> str:
    try:
        kwargs = {}
        if sys.platform == "win32" and hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kwargs)
        if out.returncode == 0:
            return out.stdout.strip()
    except Exception:
        pass
    return ""


def detect_gpu() -> dict[str, Any]:
    """Devuelve {name, vram_mb, cuda}."""
    out = _run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
    if out:
        try:
            line = out.splitlines()[0]
            parts = [p.strip() for p in line.split(",")]
            name = parts[0]
            vram_mb = int(float(parts[1]))
            return {"name": name, "vram_mb": vram_mb, "cuda": True}
        except Exception:
            pass

    # Fallback: ctranslate2 (solo sabe si hay CUDA, no la VRAM).
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() > 0:
            return {"name": "NVIDIA (GPU)", "vram_mb": 0, "cuda": True}
    except Exception:
        pass

    return {"name": None, "vram_mb": 0, "cuda": False}


def _cpu_name() -> str:
    # 1) Registro (fiable en Windows)
    out = _run(["reg", "query", r"HKLM\HARDWARE\DESCRIPTION\System\CentralProcessor\0", "/v", "ProcessorNameString"])
    if out:
        for line in out.splitlines():
            if "REG_SZ" in line:
                val = line.split("REG_SZ", 1)[-1].strip()
                if val:
                    return val
    # 2) wmic
    out = _run(["wmic", "cpu", "get", "name"])
    if out:
        lines = [l.strip() for l in out.splitlines() if l.strip() and l.strip().lower() != "name"]
        if lines:
            return lines[-1]
    # 3) platform
    return platform.processor() or "CPU desconocido"


def detect_cpu() -> dict[str, Any]:
    """Devuelve {name, physical_cores, logical_threads}."""
    name = _cpu_name()

    try:
        import psutil
        physical = psutil.cpu_count(logical=False) or 0
        logical = psutil.cpu_count(logical=True) or 0
    except Exception:
        physical = 0
        logical = 0

    return {"name": name, "physical_cores": physical, "logical_threads": logical}


def detect_ram_gb() -> float:
    try:
        import psutil
        return round(psutil.virtual_memory().total / (1024 ** 3), 1)
    except Exception:
        return 0.0


def _video_controller_names() -> list[str]:
    out = _run(["powershell", "-NoProfile", "-Command",
                "(Get-CimInstance Win32_VideoController).Name"])
    names = [l.strip() for l in out.splitlines() if l.strip()]
    if names:
        return names
    out = _run(["wmic", "path", "win32_VideoController", "get", "name"])
    return [l.strip() for l in out.splitlines() if l.strip() and l.strip().lower() != "name"]


def _vulkan_device_names_ctypes() -> list[str]:
    """Consulta vulkan-1.dll sin exigir Vulkan SDK ni `vulkaninfo`."""
    try:
        import ctypes

        if sys.platform == "win32":
            lib = ctypes.WinDLL("vulkan-1.dll")
        else:
            lib = ctypes.CDLL("libvulkan.so.1")

        c_char_p = ctypes.c_char_p
        c_uint32 = ctypes.c_uint32
        c_void_p = ctypes.c_void_p
        c_int = ctypes.c_int

        class VkApplicationInfo(ctypes.Structure):
            _fields_ = [
                ("sType", c_int), ("pNext", c_void_p),
                ("pApplicationName", c_char_p), ("applicationVersion", c_uint32),
                ("pEngineName", c_char_p), ("engineVersion", c_uint32),
                ("apiVersion", c_uint32),
            ]

        class VkInstanceCreateInfo(ctypes.Structure):
            _fields_ = [
                ("sType", c_int), ("pNext", c_void_p), ("flags", c_uint32),
                ("pApplicationInfo", c_void_p), ("enabledLayerCount", c_uint32),
                ("ppEnabledLayerNames", c_void_p), ("enabledExtensionCount", c_uint32),
                ("ppEnabledExtensionNames", c_void_p),
            ]

        app = VkApplicationInfo(
            0, None, b"SubtitulosAutomaticos", 1, b"SubtitulosAutomaticos", 1, 1 << 22
        )
        info = VkInstanceCreateInfo(1, None, 0, ctypes.addressof(app), 0, None, 0, None)

        vk_create_instance = lib.vkCreateInstance
        vk_create_instance.argtypes = [ctypes.POINTER(VkInstanceCreateInfo), c_void_p, ctypes.POINTER(c_void_p)]
        vk_create_instance.restype = c_int

        instance = c_void_p()
        if vk_create_instance(ctypes.byref(info), None, ctypes.byref(instance)) != 0:
            return []

        vk_enum = lib.vkEnumeratePhysicalDevices
        vk_enum.argtypes = [c_void_p, ctypes.POINTER(c_uint32), ctypes.POINTER(c_void_p)]
        vk_enum.restype = c_int

        vk_get_props = lib.vkGetPhysicalDeviceProperties
        vk_get_props.argtypes = [c_void_p, c_void_p]
        vk_get_props.restype = None

        vk_destroy = lib.vkDestroyInstance
        vk_destroy.argtypes = [c_void_p, c_void_p]
        vk_destroy.restype = None

        try:
            count = c_uint32(0)
            if vk_enum(instance, ctypes.byref(count), None) != 0 or count.value == 0:
                return []
            n = count.value
            physical_devices = (c_void_p * n)()
            if vk_enum(instance, ctypes.byref(count), physical_devices) != 0:
                return []

            names: list[str] = []
            # VkPhysicalDeviceProperties: 4×uint32 + VkPhysicalDeviceType + deviceName[256]
            name_offset = 20
            for i in range(min(n, count.value)):
                props = ctypes.create_string_buffer(4096)
                vk_get_props(physical_devices[i], props)
                raw_name = props.raw[name_offset:name_offset + 256].split(b"\0", 1)[0]
                name = raw_name.decode("utf-8", "replace").strip()
                if name:
                    names.append(name)
            return names
        finally:
            try:
                vk_destroy(instance, None)
            except Exception:
                pass
    except Exception:
        return []


def _vulkan_device_names() -> list[str]:
    """Nombres reales de dispositivos Vulkan, no meramente GPUs Windows."""
    names = _vulkan_device_names_ctypes()
    if names:
        return names

    # Respaldo si la consulta directa no puede leer una implementación concreta.
    if __import__("shutil").which("vulkaninfo"):
        out = _run(["vulkaninfo", "--summary"], timeout=8)
        for line in out.splitlines():
            if "deviceName" in line and "=" in line:
                value = line.split("=", 1)[1].strip()
                if value:
                    names.append(value)
    return names


def _name_any(lower_names: list[str], needles: tuple[str, ...]) -> bool:
    return any(any(needle in name for needle in needles) for name in lower_names)


def _vulkan_runtime() -> bool:
    import os
    from pathlib import Path as _P

    sys32 = _P(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "vulkan-1.dll"
    return sys32.exists() or bool(__import__("shutil").which("vulkan-1.dll"))


def detect_vulkan_gpu() -> dict[str, Any]:
    """Diagnóstico Vulkan real: dispositivo + runtime (AMD Radeon / Intel / NVIDIA)."""
    vulkan_names = _vulkan_device_names()
    lower = [n.lower() for n in vulkan_names]
    os_names = _video_controller_names()
    os_lower = [n.lower() for n in os_names]

    amd = _name_any(lower, ("amd", "radeon", "advanced micro devices"))
    intel = _name_any(lower, ("intel",))
    nvidia = _name_any(lower, ("nvidia",))
    gpu_detected = amd or intel or nvidia
    radeon = _name_any(lower, ("radeon",)) or (amd and _name_any(os_lower, ("radeon",)))

    return {
        "gpu_detected": gpu_detected,
        "amd": amd,
        "intel": intel,
        "nvidia": nvidia,
        "radeon": radeon,
        "runtime": _vulkan_runtime(),
        "names": vulkan_names or os_names,
        "vulkan_names": vulkan_names,
        "os_names": os_names,
        "os_amd": _name_any(os_lower, ("amd", "radeon", "advanced micro devices")),
        "os_intel": _name_any(os_lower, ("intel",)),
    }


def vulkan_backend_ready() -> bool:
    """Backend + modelo + runtime + GPU Vulkan realmente disponibles."""
    try:
        from .transcriber_vulkan import find_ggml_model, find_whisper_cli
        if not (find_whisper_cli() and find_ggml_model()):
            return False
    except Exception:
        return False
    try:
        vk = detect_vulkan_gpu()
        return bool(vk["gpu_detected"] and vk["runtime"])
    except Exception:
        return False


def detect_all() -> dict[str, Any]:
    vulkan = detect_vulkan_gpu()
    vulkan["backend_ready"] = vulkan_backend_ready()
    return {
        "gpu": detect_gpu(),
        "cpu": detect_cpu(),
        "ram_gb": detect_ram_gb(),
        "vulkan": vulkan,
    }


def recommendation(hw: dict[str, Any]) -> dict[str, Any]:
    """Devuelve {mode, summary_html, warnings} con la recomendación."""
    gpu = hw["gpu"]
    cpu = hw["cpu"]
    ram = hw["ram_gb"]
    vulkan = hw.get("vulkan") or {}

    warnings: list[str] = []

    vulkan_gpu = bool(vulkan.get("gpu_detected"))
    vulkan_runtime = bool(vulkan.get("runtime"))
    vulkan_backend = bool(vulkan.get("backend_ready")) if "backend_ready" in vulkan else vulkan_backend_ready()
    vulkan_ready = bool(vulkan_gpu and vulkan_runtime and vulkan_backend)
    vulkan_names = list(vulkan.get("vulkan_names") or [])
    vulkan_txt = ", ".join(vulkan_names[:3]) if vulkan_names else "GPU Vulkan"

    os_lower = [n.lower() for n in (vulkan.get("os_names") or [])]
    gpu_name = (gpu.get("name") or "").lower()
    os_amd = bool(vulkan.get("os_amd")) or _name_any(os_lower, ("amd", "radeon", "advanced micro devices"))
    os_intel = bool(vulkan.get("os_intel")) or _name_any(os_lower, ("intel",))
    vulkan_amd = bool(vulkan.get("amd")) or _name_any([n.lower() for n in vulkan_names], ("amd", "radeon", "advanced micro devices"))
    vulkan_intel = bool(vulkan.get("intel")) or _name_any([n.lower() for n in vulkan_names], ("intel",))
    os_amd = os_amd or "radeon" in gpu_name or "amd" in gpu_name
    os_intel = os_intel or "intel" in gpu_name
    other_vulkan = vulkan_amd or vulkan_intel or vulkan_gpu or os_amd or os_intel

    if gpu["cuda"] and gpu["vram_mb"] >= 6000:
        mode = "gpu"
    elif gpu["cuda"]:
        mode = "gpu"
        warnings.append("TU NVIDIA TIENE POCA VRAM (< 6 GB). LA GPU PUEDE IR JUSTA O FALLAR.")
    else:
        mode = "cpu"
        if vulkan_ready:
            # No añadimos 'no NVIDIA': puede ser AMD Radeon o Intel + Vulkan.
            pass
        elif other_vulkan:
            if os_amd or os_intel or vulkan_amd or vulkan_intel:
                warnings.append("SE DETECTÓ AMD/INTEL, PERO NO VULKAN O FALTA EL MOTOR. SE USARÁ CPU.")
            else:
                warnings.append("NO SE DETECTÓ UNA GPU VULKAN COMPATIBLE. SE USARÁ CPU.")
        else:
            warnings.append("NO SE DETECTÓ GPU NVIDIA. SE USARÁ CPU (MÁS LENTO).")

    if ram and ram < 8:
        warnings.append("TIENES MENOS DE 8 GB DE RAM. EL PROGRAMA PUEDE IR MUY LENTO O FALLAR.")
    elif mode == "cpu" and ram and ram < 16:
        warnings.append("PARA CPU SE RECOMIENDAN 16 GB DE RAM O MÁS.")

    gpu_txt = f"{gpu['name']} ({gpu['vram_mb'] / 1024:.0f} GB VRAM)" if gpu["cuda"] else "No detectada"
    cpu_txt = cpu["name"] if cpu["name"] else "Desconocido"
    threads = cpu["logical_threads"]

    if mode == "gpu":
        summary = f"Se usará la <b>GPU</b>: {gpu_txt}. Transcribirá rápido."
    elif vulkan_ready:
        summary = (
            f"Se puede usar la <b>GPU con Vulkan</b>: {vulkan_txt}. "
            "Activa <i>Acelerar con GPU AMD/Intel (Radeon) vía Vulkan</i> para intentar acelerar."
        )
    else:
        summary = f"Se usará la <b>CPU</b>: {cpu_txt} ({threads} hilos). Transcribirá más lento."

    return {"mode": mode, "summary": summary, "warnings": warnings,
            "gpu_txt": gpu_txt, "cpu_txt": cpu_txt, "threads": threads, "ram_gb": ram}


def is_low_end(hw: dict[str, Any]) -> bool:
    """True si el hardware está justo (para avisar en máxima calidad)."""
    rec = recommendation(hw)
    return rec["mode"] == "cpu" or bool(rec["warnings"])
