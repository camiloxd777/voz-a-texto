"""Backend alternativo: whisper.cpp + Vulkan (GPU AMD Radeon / Intel / NVIDIA).

Motor separado de faster-whisper. Devuelve el mismo `Segment`/`Word`.
Opcional; requiere `whisper-cli` (build Vulkan) + modelo GGML `ggml-large-v3*`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .transcriber import Segment, Word


def _no_window_kwargs() -> dict:
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def find_whisper_cli() -> str | None:
    env = os.environ.get("WHISPER_CLI")
    if env and os.path.isfile(env):
        return env
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        for p in (exe_dir / "whisper" / "whisper-cli.exe",
                  exe_dir / "whisper-cli.exe",
                  exe_dir / "_internal" / "whisper" / "whisper-cli.exe",
                  exe_dir / "_internal" / "whisper-cli.exe"):
            if p.exists():
                return str(p)
    project = Path(__file__).resolve().parent.parent
    for p in (project / "whisper" / "whisper-cli.exe",
              project / "bin" / "whisper-cli.exe"):
        if p.exists():
            return str(p)
    return shutil.which("whisper-cli")


def find_ggml_model(model_size: str = "large-v3") -> str | None:
    env = os.environ.get("WHISPER_GGML_MODEL")
    if env and os.path.isfile(env):
        return env
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        for base in (exe_dir, exe_dir / "_internal", exe_dir / "whisper",
                     exe_dir / "_internal" / "whisper"):
            for name in ("ggml-large-v3-q5_0.bin", "ggml-large-v3.bin", "ggml-large-v3-q8_0.bin"):
                p = base / "models" / name
                if p.exists():
                    return str(p)
                p2 = base / name
                if p2.exists():
                    return str(p2)
    project = Path(__file__).resolve().parent.parent
    for name in ("ggml-large-v3-q5_0.bin", "ggml-large-v3.bin", "ggml-large-v3-q8_0.bin"):
        p = project / "models" / name
        if p.exists():
            return str(p)
        p2 = project / "whisper" / "models" / name
        if p2.exists():
            return str(p2)
        p3 = project / "whisper" / name
        if p3.exists():
            return str(p3)
    return None


_SPECIAL = ("[_BEG_]", "[_END_]", "[_EOT_]", "[_SOT_]", "[_NOT_]", "[_TT_", "[_SOT_")


def _is_special(tok: str) -> bool:
    s = tok.strip()
    if s.startswith("[_") and s.endswith("]"):
        return True
    if s.startswith("[") and s.endswith("]") and s[1:-1].isupper():
        return True
    return False


def _temperature_value(temperature) -> float:
    if isinstance(temperature, (list, tuple)):
        temp = temperature[0] if temperature else 0.0
    else:
        temp = temperature
    try:
        return max(0.0, min(1.0, float(temp)))
    except Exception:
        return 0.0


def _kill_process(proc: subprocess.Popen | None) -> None:
    """Mata de verdad un proceso colgado; no deja hijos de whisper-cli atrás."""
    if proc is None:
        return
    try:
        if proc.poll() is not None:
            return
    except Exception:
        pass
    try:
        proc.kill()
    except OSError:
        try:
            proc.terminate()
        except Exception:
            pass
    except Exception:
        pass
    # Windows: también intenta matar el árbol, sin depender de Ctrl+C ni de una consola.
    if os.name == "nt" and getattr(proc, "pid", None):
        try:
            kwargs = {}
            if hasattr(subprocess, "CREATE_NO_WINDOW"):
                kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
                **kwargs,
            )
        except Exception:
            pass


def _reconstruct_words(tokens: list[dict], seg_start_ms: int = 0) -> list[Word]:
    words: list[Word] = []
    cur: dict | None = None
    for tok in tokens:
        txt = tok.get("text", "")
        if not txt or _is_special(txt):
            continue
        off = tok.get("offsets", {}) or {}
        start = float(off.get("from", 0)) / 1000.0
        end = float(off.get("to", 0)) / 1000.0
        p = float(tok.get("p", 1.0) or 0.0)

        if txt.startswith(" ") or cur is None:
            if cur:
                words.append(Word(cur["start"], cur["end"], cur["text"].strip(), cur["probability"]))
            cur = {"text": txt, "start": start, "end": end, "probability": p}
        else:
            cur["text"] += txt
            cur["end"] = end
            cur["probability"] = min(cur["probability"], p)
    if cur:
        words.append(Word(cur["start"], cur["end"], cur["text"].strip(), cur["probability"]))
    return [w for w in words if w.text]


class TranscriberVulkan:
    """Transcribe con whisper.cpp + Vulkan (DirectX/DirectML-agnóstico, usa Vulkan)."""

    def __init__(self, model_size: str = "large-v3", device: str = "auto", compute_type: str = "auto"):
        self.cli = find_whisper_cli()
        self.model = find_ggml_model(model_size)
        self.device = "vulkan"
        self.compute_type = compute_type
        self._cancelled = False
        self._proc: subprocess.Popen | None = None
        if not self.cli:
            raise RuntimeError(
                "No se encontró 'whisper-cli' (whisper.cpp con backend Vulkan).\n\n"
                "Compila whisper.cpp con GGML_VULKAN=ON o usa el paquete Radeon/CPU."
            )
        if not self.model:
            raise RuntimeError(
                "No se encontró el modelo GGML 'ggml-large-v3*'.\n\n"
                "Descárgalo (ej. ggml-large-v3-q5_0.bin) junto al programa o en models/."
            )

    def cancel(self) -> None:
        """Cancela la transcripción: mata whisper-cli si está corriendo."""
        self._cancelled = True
        _kill_process(self._proc)

    def _is_cancelled(self, cancel_check=None) -> bool:
        if self._cancelled:
            return True
        if cancel_check:
            try:
                return bool(cancel_check())
            except Exception:
                return False
        return False

    def transcribe(
        self,
        audio_path: str | Path,
        language: str | None = None,
        word_timestamps: bool = True,
        vad_filter: bool = True,
        task: str = "transcribe",
        beam_size: int = 5,
        best_of: int = 5,
        temperature: float | list[float] = 0.0,
        progress_cb=None,
        condition_on_previous_text: bool = True,
        initial_prompt: str | None = None,
        cancel_check=None,
    ) -> tuple[list[Segment], dict]:
        def cancelled_result() -> tuple[list[Segment], dict]:
            return [], {"language": language or "es", "cancelled": True}

        temp_dir = tempfile.mkdtemp(prefix="wcpp-")
        out_stem = Path(temp_dir) / "out"
        json_path = str(out_stem) + ".json"
        proc: subprocess.Popen | None = None
        try:
            if self._is_cancelled(cancel_check):
                return cancelled_result()

            cmd = [
                self.cli or "whisper-cli",
                "-m", self.model or "",
                "-f", str(audio_path),
                "-ojf",
                "-of", str(out_stem),
                "-np",
                "-l", language or "auto",
                "-t", str(max(1, (os.cpu_count() or 4) // 2)),
                "-bs", str(max(1, int(beam_size or 1))),
                "-bo", str(max(1, int(best_of or 1))),
                "-tp", f"{_temperature_value(temperature):.3f}",
            ]
            if not condition_on_previous_text:
                cmd += ["-mc", "0"]
            if task == "translate":
                cmd += ["-tr"]  # whisper.cpp --translate (a inglés)
            if initial_prompt:
                cmd += ["--prompt", initial_prompt[:500]]

            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    **_no_window_kwargs(),
                )
            except OSError as exc:
                if self._is_cancelled(cancel_check):
                    return cancelled_result()
                raise RuntimeError(f"whisper-cli falló:\n{exc}") from exc
            self._proc = proc

            stderr_data = ""
            while True:
                if self._is_cancelled(cancel_check):
                    _kill_process(proc)
                    try:
                        proc.communicate(timeout=1)
                    except Exception:
                        _kill_process(proc)
                    return cancelled_result()
                try:
                    _stdout, stderr_data = proc.communicate(timeout=0.1)
                    break
                except subprocess.TimeoutExpired:
                    continue
                except OSError:
                    if self._is_cancelled(cancel_check):
                        return cancelled_result()
                    raise

            if self._is_cancelled(cancel_check):
                return cancelled_result()

            if proc.returncode != 0 or not os.path.exists(json_path):
                if self._is_cancelled(cancel_check):
                    return cancelled_result()
                err = (stderr_data or "").strip()[-2000:]
                details = err if err else f"código de salida {proc.returncode}; sin mensaje en stderr."
                raise RuntimeError(f"whisper-cli falló:\n{details}")

            data = json.loads(Path(json_path).read_text(encoding="utf-8"))
            segments_out = data.get("transcription", []) or []

            segments: list[Segment] = []
            for seg in segments_out:
                if self._is_cancelled(cancel_check):
                    return cancelled_result()
                offs = seg.get("offsets", {}) or {}
                start = float(offs.get("from", 0)) / 1000.0
                end = float(offs.get("to", 0)) / 1000.0
                words = _reconstruct_words(seg.get("tokens", []) or [])
                text = (seg.get("text", "") or "").strip()
                segments.append(Segment(start=start, end=end, text=text, words=words, avg_logprob=0.0))
                if progress_cb:
                    try:
                        progress_cb(end, 0)
                    except Exception:
                        pass

            info = {"language": (data.get("result", {}) or {}).get("language", language or "es")}
            if self._is_cancelled(cancel_check):
                return cancelled_result()
            return segments, info
        finally:
            self._proc = None
            try:
                shutil.rmtree(temp_dir, ignore_errors=True)
            except Exception:
                pass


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
        """Optional 5-pass Vulkan `Máxima calidad`, sharing `_rebalance` later."""
        from .audio import slow_audio
        from .transcriber import _rescale_segment

        specs = [
            ("normal", 1.0, True, True),
            ("normal_novad", 1.0, False, True),
            ("normal_nocond", 1.0, True, False),
            ("slow85", 0.85, True, True),
            ("slow75", 0.75, True, True),
        ]
        total_passes = len(specs)
        base_info: dict | None = None
        results: list[list[Segment]] = []
        token_lists: list[list[str]] = []
        temp_dir = tempfile.mkdtemp(prefix="subtitulos-vulkan-passes-")

        def cancelled() -> bool:
            return self._is_cancelled(cancel_check)

        def cancelled_result() -> tuple[list[Segment], dict]:
            return [], (base_info or {"language": language or "es", "cancelled": True})

        try:
            if cancelled():
                return cancelled_result()

            for i, (_name, factor, _vad, cond) in enumerate(specs):
                if cancelled():
                    break

                audio = audio_path
                if factor != 1.0:
                    audio = slow_audio(audio_path, factor, work_dir=temp_dir)
                    if cancelled():
                        break

                if progress_cb:
                    try:
                        progress_cb(i, total_passes)
                    except Exception:
                        pass

                segs, info = self.transcribe(
                    audio,
                    language=language,
                    word_timestamps=word_timestamps,
                    vad_filter=_vad,
                    task=task,
                    beam_size=beam_size,
                    best_of=best_of,
                    temperature=temperature,
                    condition_on_previous_text=cond,
                    initial_prompt=initial_prompt,
                    cancel_check=cancel_check,
                )
                if base_info is None:
                    base_info = info
                if cancelled():
                    break

                if factor != 1.0:
                    segs = [_rescale_segment(s, factor) for s in segs]

                results.append(segs)
                token_lists.append(_tokens_for_pass(segs))

                if progress_cb:
                    try:
                        progress_cb(i + 1, total_passes)
                    except Exception:
                        pass

            if cancelled():
                return cancelled_result()

            best_segments: list[Segment] = []
            best_score = float("-inf")
            for i, segs in enumerate(results):
                others = token_lists[:i] + token_lists[i + 1:]
                score = _score_vulkan_pass(segs, others)
                if segs and score > best_score:
                    best_score = score
                    best_segments = segs

            if cancelled():
                return cancelled_result()

            if progress_cb:
                try:
                    progress_cb(total_passes, total_passes)
                except Exception:
                    pass

            return best_segments, base_info or {}
        except Exception:
            if cancelled():
                return cancelled_result()
            raise
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)


def _tokens_for_pass(segments: list[Segment]) -> list[str]:
    tokens = [
        w.text.strip().lower()
        for s in segments
        for w in s.words
        if w.text.strip()
    ]
    if tokens:
        return tokens
    for s in segments:
        tokens.extend(w.strip().lower() for w in s.text.split() if w.strip())
    return tokens


def _score_vulkan_pass(segments: list[Segment], other_passes: list[list[str]]) -> float:
    """Confidence + cross-pass agreement; not human-ground-truth timing score."""
    if not segments:
        return float("-inf")
    words = [w for s in segments for w in s.words if w.text.strip()]
    if not words:
        return float("-inf")
    confidence = sum(max(0.0, min(1.0, float(w.probability or 0.0))) for w in words) / len(words)
    tokens = _tokens_for_pass(segments)
    agreement = 1.0
    if other_passes:
        from difflib import SequenceMatcher

        agreement = sum(SequenceMatcher(None, tokens, other).ratio() for other in other_passes) / len(other_passes)
    return 0.65 * confidence + 0.35 * agreement
