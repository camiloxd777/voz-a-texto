"""Hilo de trabajo para la transcripción (no bloquea la interfaz)."""

from __future__ import annotations

import os
import traceback
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from core.audio import extract_audio_for_transcription
from core.logging_setup import get_logger
from core.subtitles import build_cues, words_from_segments
from core.transcriber import Transcriber
from core.translator import translate_texts


class TranscribeWorker(QThread):
    """Ejecuta extracción + transcripción + agrupado en un hilo aparte."""

    progress = Signal(str)
    progress_pct = Signal(int)  # 0..100 durante la transcripción
    finished_ok = Signal(list, str, dict)   # (cues, audio_path, info)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(
        self,
        input_path: str,
        *,
        model: str,
        language: str,
        device: str,
        max_words: int,
        max_chars: int,
        max_gap: float,
        min_duration: float,
        max_duration: float,
        max_lines: int = 1,
        target_language: str = "original",
        beam_size: int = 8,
        best_of: int = 8,
        temperature=None,
        multi_pass: bool = False,
        initial_prompt: str | None = None,
        backend: str = "faster-whisper",
        forced_alignment: bool = False,
        scene_sync: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self.input_path = input_path
        self.model = model
        self.language = language
        self.device = device
        self.max_words = max_words
        self.max_chars = max_chars
        self.max_gap = max_gap
        self.min_duration = min_duration
        self.max_duration = max_duration
        self.max_lines = max_lines
        self.target_language = target_language
        self.beam_size = beam_size
        self.best_of = best_of
        self.temperature = [0.0, 0.2, 0.4, 0.6, 0.8, 1.0] if temperature is None else temperature
        self.multi_pass = multi_pass
        self.initial_prompt = initial_prompt
        self.backend = backend or "faster-whisper"
        self.forced_alignment = forced_alignment
        self.scene_sync = scene_sync
        self.log = get_logger("worker")
        self._cancelled = False
        self._transcriber = None
        self._build_variant = os.environ.get("SUBTITULOS_BUILD", "original").lower()
        if self._build_variant == "amd":
            self.backend = "vulkan"
        elif self._build_variant == "cuda":
            self.backend = "faster-whisper"

    def cancel(self) -> None:
        self._cancelled = True
        transcriber = self._transcriber
        cancel_fn = getattr(transcriber, "cancel", None)
        if callable(cancel_fn):
            try:
                cancel_fn()
            except Exception:
                pass

    def _emit_cancelled(self, audio_path=None) -> None:
        if audio_path:
            try:
                Path(audio_path).unlink(missing_ok=True)
            except Exception:
                pass
        self.cancelled.emit()

    def run(self) -> None:
        audio_path = None
        try:
            if self._cancelled:
                self._emit_cancelled()
                return
            self.log.info("Inicio: %s (modelo=%s, device=%s, target=%s)",
                          self.input_path, self.model, self.device, self.target_language)
            self.progress.emit("Extrayendo audio...")
            audio_path = extract_audio_for_transcription(self.input_path)
            self.log.info("Audio extraído: %s", audio_path)
            if self._cancelled:
                self._emit_cancelled(audio_path)
                return

            self.progress.emit(f"Cargando modelo '{self.model}'...")
            transcriber = None
            use_vulkan = self.backend == "vulkan"
            strict_vulkan = self._build_variant == "amd" or os.environ.get("SUBTITULOS_STRICT_VULKAN", "").lower() in ("1", "true", "yes")
            strict_cuda = self._build_variant == "cuda" or os.environ.get("SUBTITULOS_REQUIRE_CUDA", "").lower() in ("1", "true", "yes")
            if use_vulkan:
                try:
                    from core.transcriber_vulkan import TranscriberVulkan
                    transcriber = TranscriberVulkan(model_size=self.model, device=self.device)
                    self.log.info("Backend Vulkan (whisper.cpp + GPU AMD/Intel)")
                except Exception as exc:
                    if self._cancelled:
                        self._emit_cancelled(audio_path)
                        return
                    if strict_vulkan:
                        self.log.error("Vulkan requerido pero no disponible: %s", exc)
                        raise RuntimeError(f"Vulkan requerido pero no disponible:\n{exc}") from exc
                    self.log.warning("Vulkan no disponible (%s); usando motor normal.", exc)
                    transcriber = None
            if transcriber is None:
                if self._cancelled:
                    self._emit_cancelled(audio_path)
                    return
                if strict_vulkan:
                    raise RuntimeError("Vulkan requerido; no se permite fallback CPU/CUDA.")
                transcriber = Transcriber(model_size=self.model, device=self.device)
            if strict_cuda and getattr(transcriber, "device", "") != "cuda":
                raise RuntimeError("CUDA requerido; no se permite fallback CPU.")
            self._transcriber = transcriber
            if self._cancelled:
                self._emit_cancelled(audio_path)
                return
            using_vulkan = transcriber.__class__.__name__ == "TranscriberVulkan"
            if using_vulkan:
                dev_label = "GPU (Vulkan)"
            elif getattr(transcriber, "device", "") == "cuda":
                dev_label = "GPU (CUDA)"
            else:
                dev_label = "CPU"
            self.log.info("Modelo listo · usando %s", dev_label)
            self.progress.emit(f"Modelo listo · usando {dev_label}")

            self.progress.emit("Transcribiendo...")
            language = None if self.language in ("", "auto") else self.language
            target = self.target_language or "original"
            task = "transcribe" if target == "original" else "translate"

            def on_seg(current: float, total: float) -> None:
                if self._cancelled:
                    return
                if total > 0:
                    self.progress_pct.emit(int(min(100.0, current * 100.0 / total)))

            cancel_check = lambda: self._cancelled
            if self.multi_pass and hasattr(transcriber, "transcribe_multi_pass"):
                self.log.info("Transcripción multi-pass (máxima calidad)")
                segments, info = transcriber.transcribe_multi_pass(
                    audio_path,
                    language=language,
                    word_timestamps=True,
                    task=task,
                    beam_size=self.beam_size,
                    best_of=self.best_of,
                    temperature=self.temperature,
                    progress_cb=on_seg,
                    initial_prompt=self.initial_prompt,
                    cancel_check=cancel_check,
                )
            else:
                if self.multi_pass:
                    self.log.info("Backend Vulkan: multi-pass no disponible; una pasada.")
                segments, info = transcriber.transcribe(
                    audio_path,
                    language=language,
                    word_timestamps=True,
                    vad_filter=True,
                    task=task,
                    beam_size=self.beam_size,
                    best_of=self.best_of,
                    temperature=self.temperature,
                    progress_cb=on_seg,
                    initial_prompt=self.initial_prompt,
                    cancel_check=cancel_check,
                )
            if self._cancelled:
                self._emit_cancelled(audio_path)
                return
            self.log.info("Transcripción lista: %d segmentos, idioma=%s", len(segments), info.get("language"))

            if self.forced_alignment:
                self.progress.emit("Afinando duración...")
                try:
                    from core.aligner import refine_word_timing

                    if task == "translate":
                        alignment_language = "en"  # Whisper --translate sale en inglés
                    else:
                        alignment_language = info.get("language") or language or "es"
                    segments = refine_word_timing(
                        transcriber,
                        audio_path,
                        segments,
                        language=alignment_language,
                        cancel_check=cancel_check,
                        device="cuda" if getattr(transcriber, "device", "") == "cuda" else "cpu",
                    )
                except Exception as exc:
                    self.log.warning("Forced alignment no disponible (%s); se conserva timing original.", exc)
                if self._cancelled:
                    self._emit_cancelled(audio_path)
                    return

            words = [w for seg in segments for w in seg.words]
            if not words:
                words = words_from_segments(segments)

            cues = build_cues(
                words,
                max_words=self.max_words,
                max_chars=self.max_chars,
                max_gap=self.max_gap,
                min_duration=self.min_duration,
                max_duration=self.max_duration,
                max_lines=self.max_lines,
            )
            if self._cancelled:
                self._emit_cancelled(audio_path)
                return

            if self.scene_sync and cues:
                try:
                    from core.timing import detect_scene_changes, snap_cues_to_scene_changes

                    scene_changes = detect_scene_changes(self.input_path, cancel_check=cancel_check)
                    if scene_changes:
                        cues = snap_cues_to_scene_changes(
                            cues,
                            scene_changes,
                            min_duration=self.min_duration,
                            max_duration=self.max_duration,
                        )
                except Exception as exc:
                    self.log.warning("Scene sync no disponible (%s); se conserva timing actual.", exc)
                if self._cancelled:
                    self._emit_cancelled(audio_path)
                    return

            # Traducir post-procesado si el destino no es original ni inglés.
            if target not in ("original", "en") and cues:
                self.progress.emit("Traduciendo...")
                texts = [c.text for c in cues]
                translated = translate_texts(texts, target)
                for c, t in zip(cues, translated):
                    c.text = t
                self.log.info("Traducción aplicada a %s", target)
            if self._cancelled:
                self._emit_cancelled(audio_path)
                return

            # Incluir palabras para permitir ajustes en la revisión.
            info["words"] = words
            info["max_words"] = self.max_words
            info["max_lines"] = self.max_lines
            info["target_language"] = target
            info["device"] = getattr(transcriber, "device", transcriber.__class__.__name__)

            # Se conserva el WAV para el waveform; lo limpia la ventana al cerrar.
            if self._cancelled:
                self._emit_cancelled(audio_path)
                return
            self.finished_ok.emit(cues, str(audio_path), info)
        except Exception as exc:  # noqa: BLE001
            if self._cancelled:
                self._emit_cancelled(audio_path)
                return
            self.log.exception("Error en la transcripción")
            if audio_path:
                try:
                    Path(audio_path).unlink(missing_ok=True)
                except Exception:
                    pass
            self.failed.emit(str(exc))
