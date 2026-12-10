"""Optional high-precision word timing refinement.

Uses stable-ts `align_words`, reusing faster-whisper when it is already loaded.
If anything is unavailable or invalid, original words are returned unchanged.
Cancellation is checked before/after; stable-ts itself isn't hard-killable.
"""

from __future__ import annotations

import math
from pathlib import Path
from types import MethodType
from typing import Any

from .transcriber import Segment, Word


def _cancelled(cancel_check=None) -> bool:
    if not cancel_check:
        return False
    try:
        return bool(cancel_check())
    except Exception:
        return False


class _AlignmentCancelled(Exception):
    pass


def _float(value, default=0.0) -> float:
    try:
        out = float(value)
        if math.isnan(out) or math.isinf(out):
            return default
        return out
    except Exception:
        return default


def _prob(value, default=1.0) -> float:
    p = _float(value, default)
    return max(0.0, min(1.0, p))


def _clean_text(value: str) -> str:
    return (value or "").strip()


def _result_words(aligned_result) -> list[Word]:
    words_out: list[Word] = []
    segments = getattr(aligned_result, "segments", None) or []
    for seg in segments:
        for w in (getattr(seg, "words", None) or []):
            text = _clean_text(getattr(w, "word", "") or getattr(w, "text", ""))
            if not text:
                continue
            start = max(0.0, _float(getattr(w, "start", 0.0), 0.0))
            end = _float(getattr(w, "end", start + 0.01), start + 0.01)
            if end <= start:
                end = start + 0.001
            words_out.append(
                Word(
                    start=start,
                    end=end,
                    text=text,
                    probability=_prob(getattr(w, "probability", 1.0), 1.0),
                )
            )
    return words_out


def _flatten(segments: list[Segment]) -> list[Word]:
    return [w for s in segments for w in s.words if _clean_text(w.text)]


def _attach_align_words(model) -> None:
    if hasattr(model, "align_words"):
        return
    from stable_whisper.alignment import align_words

    model.align_words = MethodType(align_words, model)


def _make_model(*, device="cpu"):
    """Create stable-ts faster-whisper model only when no loaded model exists."""
    import stable_whisper

    try:
        from core.transcriber import _resolve_model_path

        resolved = _resolve_model_path("large-v3")
    except Exception:
        resolved = "large-v3"

    model = stable_whisper.load_faster_whisper(
        resolved or "large-v3",
        device=device,
        compute_type="int8" if device == "cpu" else "float16",
    )
    return model


def refine_word_timing(
    transcriber,
    audio_path: str | Path,
    segments: list[Segment],
    language: str | None = None,
    cancel_check=None,
    *,
    device="cpu",
) -> list[Segment]:
    """Return segments with refined word start/end; never invent empty output.

    `stable-ts` `align_words` re-transcribes each original segment with alignment
    and rebuilds word timing. Output words are checked; failure returns original.
    Segment boundaries are rebuilt later by `build_cues`.
    """
    if not segments:
        return segments
    original_segments = segments
    original_words = _flatten(segments)
    if not original_words:
        return segments
    if _cancelled(cancel_check):
        return segments

    try:
        transcript = [
            {
                "start": max(0.0, _float(s.start, 0.0)),
                "end": max(_float(s.end, s.start + 0.1), _float(s.start, 0.0) + 0.01),
                "text": _clean_text(s.text),
            }
            for s in segments
            if _clean_text(s.text)
        ]
        if not transcript:
            return original_segments

        model = getattr(transcriber, "_model", None)
        owns_model = model is None
        if model is None:
            model = _make_model(device=device)
        _attach_align_words(model)

        language_code = (language or "es").strip().lower() or "es"
        if language_code in ("auto", ""):
            language_code = "es"

        def on_align_progress(_current, _total):
            if _cancelled(cancel_check):
                raise _AlignmentCancelled

        aligned = model.align_words(
            str(audio_path),
            transcript,
            language=language_code,
            verbose=False,
            regroup=False,
            inplace=False,
            progress_callback=on_align_progress,
        )
        if _cancelled(cancel_check):
            return original_segments

        aligned_words = _result_words(aligned)
        if not aligned_words:
            return original_segments

        # Stable-ts must not create an empty transcript. Keep original if output
        # is clearly invalid; `build_cues` still applies global no-overlap/gap rules.
        if any(not _clean_text(w.text) for w in aligned_words):
            return original_segments

        # Rebuild one Segment per original segment where possible; simplest safe
        # route: return a single synthetic segment containing refined words.
        aligned_words.sort(key=lambda w: (w.start, w.end))
        return [
            Segment(
                start=aligned_words[0].start,
                end=aligned_words[-1].end,
                text=" ".join(w.text for w in aligned_words),
                words=aligned_words,
                avg_logprob=0.0,
            )
        ]
    except _AlignmentCancelled:
        return original_segments
    except Exception:
        return original_segments
