"""Motor de transcripción basado en faster-whisper (Whisper local).

Usa GPU CUDA cuando está disponible (float16) y devuelve tanto segmentos
como palabras con marcas de tiempo, necesarias para generar subtítulos
estilo Premiere.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path


def _register_nvidia_dll_paths() -> None:
    """Añade los directorios con las DLLs de CUDA (cuBLAS) al PATH.

    ctranslate2 carga cuBLAS (cublas64_12.dll) con LoadLibrary, que busca en el
    PATH del proceso (pero NO en os.add_dll_directory). Registramos ambos por
    si acaso. Necesario cuando CUDA 12 se instala vía pip (nvidia-cublas-cu12)
    sin tener el CUDA Toolkit del sistema.

    Funciona tanto en entorno normal como empaquetado con PyInstaller.
    """
    if os.name != "nt":
        return

    roots: list[str] = []

    # Empaquetado (PyInstaller): las DLLs van junto al .exe o en _MEIPASS.
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", None) or os.path.dirname(sys.executable)
        roots.append(os.path.join(base, "nvidia"))
        roots.append(base)

    # Entorno normal (pip): site-packages/nvidia.
    try:
        roots.append(os.path.join(sys.prefix, "Lib", "site-packages", "nvidia"))
    except Exception:
        pass

    dirs: list[str] = []
    seen: set[str] = set()
    for root in roots:
        if not os.path.isdir(root):
            continue
        # Subcarpetas */bin (estructura de los wheels nvidia-*).
        try:
            for sub in os.listdir(root):
                bin_dir = os.path.join(root, sub, "bin")
                if os.path.isdir(bin_dir) and any(
                    f.endswith(".dll") for f in os.listdir(bin_dir)
                ):
                    dirs.append(bin_dir)
        except OSError:
            pass
        # También el propio directorio si contiene DLLs sueltas.
        try:
            if any(f.endswith(".dll") for f in os.listdir(root)):
                dirs.append(root)
        except OSError:
            pass

    dirs = [d for d in dirs if d not in seen and not seen.add(d)]
    if not dirs:
        return

    path = os.environ.get("PATH", "")
    new_path = os.pathsep.join(dirs) + (os.pathsep + path if path else "")
    os.environ["PATH"] = new_path
    for d in dirs:
        try:
            os.add_dll_directory(d)
        except (OSError, AttributeError):
            pass


_register_nvidia_dll_paths()


def _hf_cache_model_path(model_size: str) -> Path | None:
    """Busca el modelo en la caché de Hugging Face (si ya se descargó antes)."""
    try:
        cache_base = Path(
            os.environ.get("HF_HOME")
            or (Path.home() / ".cache" / "huggingface")
        )
    except Exception:
        return None
    hub = cache_base / "hub"
    # faster-whisper resuelve "large-v3" -> "Systran/faster-whisper-large-v3".
    repo_names = {
        f"Systran--faster-whisper-{model_size}",
        f"faster-whisper-{model_size}",
    }
    for repo in repo_names:
        snapshots = hub / f"models--{repo}" / "snapshots"
        if not snapshots.is_dir():
            continue
        for snap in snapshots.iterdir():
            if snap.is_dir() and (snap / "model.bin").exists():
                return snap
    return None


def _resolve_model_path(model_size: str) -> str:
    """Si el modelo viene incluido con la app, devuelve su ruta local.

    Así el instalador puede incluir el modelo de IA (~3 GB) y la app lo usa
    sin descargar nada ni necesitar internet. Si no se encuentra, devuelve el
    nombre original (faster-whisper lo descargará de Hugging Face como antes).
    """
    # Si ya es una ruta a un directorio con el modelo, úsala tal cual.
    try:
        p = Path(model_size)
        if p.is_dir() and (p / "model.bin").exists():
            return str(p)
    except Exception:
        pass

    names = [model_size, f"faster-whisper-{model_size}"]
    candidates: list[Path] = []

    # Empaquetado (PyInstaller): junto al .exe y en _MEIPASS/_internal.
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        meipass = Path(getattr(sys, "_MEIPASS", exe_dir))
        for base in (exe_dir, meipass):
            for name in names:
                candidates.append(base / "models" / name)
                candidates.append(base / name)

    # Desarrollo: carpeta models/ del proyecto.
    project_root = Path(__file__).resolve().parent.parent
    for name in names:
        candidates.append(project_root / "models" / name)

    for c in candidates:
        try:
            if c.is_dir() and (c / "model.bin").exists():
                return str(c)
        except Exception:
            continue

    # Caché de Hugging Face (para no volver a descargar si ya estaba).
    cached = _hf_cache_model_path(model_size)
    if cached is not None:
        return str(cached)

    return model_size


@dataclass
class Word:
    """Palabra individual con marcas de tiempo (en segundos)."""

    start: float
    end: float
    text: str
    probability: float = 1.0


@dataclass
class Segment:
    """Segmento (frase) transcrito con marcas de tiempo (en segundos)."""

    start: float
    end: float
    text: str
    words: list[Word]
    avg_logprob: float = 0.0


class Transcriber:
    """Envuelve faster-whisper para transcribir un archivo de audio."""

    def __init__(
        self,
        model_size: str = "large-v3",
        device: str = "auto",
        compute_type: str = "auto",
    ):
        # Import diferido para que el resto del módulo sea ligero y para
        # dar un mensaje de error claro si no está instalado faster-whisper.
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "faster-whisper no está instalado. Ejecuta: pip install -r requirements.txt"
            ) from exc

        if device == "auto":
            device = "cuda" if self._cuda_available() else "cpu"
        if compute_type == "auto":
            compute_type = "float16" if device == "cuda" else "int8"

        resolved = _resolve_model_path(model_size)

        # En la app empaquetada, el modelo viene incluido. Si no está (por
        # instalación corrupta o borrado manual), avisar claro en vez de
        # intentar descargarlo o fallar con un error confuso.
        if getattr(sys, "frozen", False):
            resolved_path = Path(resolved)
            if not (resolved_path.is_dir() and (resolved_path / "model.bin").exists()):
                raise RuntimeError(
                    "No se encontró el modelo de IA de Whisper.\n\n"
                    "Reinstala la app para restaurar el modelo, o revisa que la "
                    "carpeta 'models' esté junto al programa."
                )

        self.model_size = model_size
        self.model_path = resolved
        self.device = device
        self.compute_type = compute_type

        self._model = WhisperModel(
            resolved,
            device=device,
            compute_type=compute_type,
        )

    @staticmethod
    def _cuda_available() -> bool:
        try:
            import ctranslate2
            return ctranslate2.get_cuda_device_count() > 0
        except Exception:
            return False

    @property
    def model(self):
        return self._model

    def transcribe(
        self,
        audio_path: str | Path,
        language: str | None = "es",
        word_timestamps: bool = True,
        vad_filter: bool = True,
        task: str = "transcribe",
        beam_size: int = 8,
        best_of: int = 8,
        temperature: float | list[float] = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0),
        progress_cb=None,
        condition_on_previous_text: bool = True,
        initial_prompt: str | None = None,
        cancel_check=None,
    ) -> tuple[list[Segment], dict]:
        """Transcribe `audio_path` y devuelve (segmentos, info).

        `task`: "transcribe" (idioma original) o "translate" (traducir a inglés).
        `progress_cb`: callback opcional (current_seconds, total_seconds) por segmento.
        `initial_prompt`: texto opcional que orienta el estilo/vocabulario.
        `cancel_check`: callable que devuelve True para detener.
        `info` contiene language, language_probability, duration, etc.
        """
        segments_iter, info = self._model.transcribe(
            str(audio_path),
            language=language,
            task=task,
            word_timestamps=word_timestamps,
            vad_filter=vad_filter,
            beam_size=beam_size,
            best_of=best_of,
            temperature=list(temperature) if isinstance(temperature, (list, tuple)) else temperature,
            condition_on_previous_text=condition_on_previous_text,
            initial_prompt=initial_prompt or None,
        )

        total = float(getattr(info, "duration", 0) or 0)

        segments: list[Segment] = []
        for seg in segments_iter:
            if _cancel_requested(cancel_check):
                break
            words = [
                Word(
                    start=w.start,
                    end=w.end,
                    text=w.word.strip(),
                    probability=float(getattr(w, "probability", 1.0) or 0.0),
                )
                for w in (seg.words or [])
                if w.word.strip()
            ]
            segments.append(
                Segment(
                    start=float(seg.start),
                    end=float(seg.end),
                    text=seg.text.strip(),
                    words=words,
                    avg_logprob=float(getattr(seg, "avg_logprob", 0.0) or 0.0),
                )
            )
            if progress_cb:
                try:
                    progress_cb(float(seg.end), total)
                except Exception:
                    pass

        return segments, {
            "language": info.language,
            "language_probability": info.language_probability,
            "duration": info.duration,
            "duration_after_vad": info.duration_after_vad,
        }

    def transcribe_multi_pass(
        self,
        audio_path: str | Path,
        language: str | None = None,
        word_timestamps: bool = True,
        task: str = "transcribe",
        beam_size: int = 8,
        best_of: int = 8,
        temperature: float | list[float] = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0),
        progress_cb=None,
        initial_prompt: str | None = None,
        cancel_check=None,
    ) -> tuple[list[Segment], dict]:
        """Transcribe con varias pasadas y elige el mejor resultado por confianza.

        Pasadas:
          1. 1.0x, VAD on,  contexto previo on
          2. 1.0x, VAD off, contexto previo on
          3. 1.0x, VAD on,  contexto previo off
          4. 0.85x ralentizado (tono intacto)
          5. 0.75x ralentizado (tono intacto)

        Devuelve (segmentos del mejor pase, info del pase normal).
        """
        import shutil
        import tempfile

        from .audio import slow_audio

        specs = [
            ("normal", 1.0, True, True),
            ("normal_novad", 1.0, False, True),
            ("normal_nocond", 1.0, True, False),
            ("slow85", 0.85, True, True),
            ("slow75", 0.75, True, True),
        ]

        temp_dir = Path(tempfile.mkdtemp(prefix="subtitulos-passes-"))
        total_passes = len(specs)
        best_segments: list[Segment] | None = None
        best_score = float("-inf")
        base_info: dict | None = None

        try:
            if _cancel_requested(cancel_check):
                return [], {}

            for i, (_name, factor, vad, cond) in enumerate(specs):
                if _cancel_requested(cancel_check):
                    break
                audio = audio_path
                if factor != 1.0:
                    audio = slow_audio(audio_path, factor, work_dir=temp_dir)

                def make_pb(i: int):
                    def pb(cur: float, tot: float) -> None:
                        if not progress_cb:
                            return
                        frac = (cur / tot) if tot > 0 else 0.0
                        try:
                            progress_cb(i + frac, total_passes)
                        except Exception:
                            pass
                    return pb

                segs, info = self.transcribe(
                    audio,
                    language=language,
                    word_timestamps=word_timestamps,
                    vad_filter=vad,
                    task=task,
                    beam_size=beam_size,
                    best_of=best_of,
                    temperature=temperature,
                    condition_on_previous_text=cond,
                    progress_cb=make_pb(i),
                    initial_prompt=initial_prompt,
                    cancel_check=cancel_check,
                )

                if _cancel_requested(cancel_check):
                    break

                if factor != 1.0:
                    segs = [_rescale_segment(s, factor) for s in segs]

                if base_info is None:
                    base_info = info

                score = _score_pass(segs)
                if segs and score > best_score:
                    best_score = score
                    best_segments = segs

            if _cancel_requested(cancel_check):
                return [], base_info or {}

            if progress_cb:
                try:
                    progress_cb(total_passes, total_passes)
                except Exception:
                    pass

            if best_segments is None:
                best_segments = []

            return best_segments, base_info or {}
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)


def _cancel_requested(cancel_check=None) -> bool:
    if not cancel_check:
        return False
    try:
        return bool(cancel_check())
    except Exception:
        return False


def _rescale_segment(seg: Segment, factor: float) -> Segment:
    return Segment(
        start=seg.start * factor,
        end=seg.end * factor,
        text=seg.text,
        words=[
            Word(start=w.start * factor, end=w.end * factor, text=w.text, probability=w.probability)
            for w in seg.words
        ],
        avg_logprob=seg.avg_logprob,
    )


def _score_pass(segments: list[Segment]) -> float:
    """Confianza media ponderada por número de palabras del pase."""
    total_words = 0
    conf_sum = 0.0
    for s in segments:
        n = len(s.words) or 1
        total_words += n
        conf_sum += s.avg_logprob * n
    if total_words == 0:
        return float("-inf")
    return conf_sum / total_words
