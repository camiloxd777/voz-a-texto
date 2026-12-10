"""Safe timing post-polish without weakening subtitle invariants."""

from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path

from .subtitles import SubtitleCue


def _no_window_kwargs() -> dict:
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _contiguous(cues: list[SubtitleCue]) -> bool:
    if not cues:
        return False
    if cues[0].start < 0 or cues[0].end <= cues[0].start:
        return False
    for i, cue in enumerate(cues):
        if not cue.text.strip() or cue.end <= cue.start:
            return False
        if i + 1 < len(cues):
            if cue.end > cues[i + 1].start + 1e-9:
                return False
            if abs(cue.end - cues[i + 1].start) > 1e-6:
                return False
            if cues[i + 1].start < cue.start:
                return False
    return True


def _valid_durations(cues: list[SubtitleCue], min_duration: float, max_duration: float) -> bool:
    for cue in cues:
        duration = cue.end - cue.start
        if duration + 1e-9 < min_duration:
            return False
        if duration - 1e-9 > max_duration:
            return False
    return True


def snap_cues_to_scene_changes(
    cues: list[SubtitleCue],
    scene_changes: list[float],
    *,
    tolerance: float = 0.25,
    min_duration: float = 0.3,
    max_duration: float = 4.0,
) -> list[SubtitleCue]:
    """Snap contiguous boundaries to scene cuts only when safe; else unchanged."""
    if len(cues) < 2 or not scene_changes:
        return cues
    if not _contiguous(cues):
        return cues
    if not _valid_durations(cues, min_duration, max_duration):
        return cues

    original_cues = [
        SubtitleCue(
            index=c.index,
            start=c.start,
            end=c.end,
            text=c.text,
            confidence=getattr(c, "confidence", 1.0),
            cps=getattr(c, "cps", 0.0),
        )
        for c in cues
    ]
    scene_changes = sorted(s for s in scene_changes if s >= 0)
    if not scene_changes:
        return cues

    n = len(cues)
    bounds = [cues[0].start] + [cues[i].start for i in range(1, n)] + [cues[-1].end]
    eps = 1e-4

    for i in range(1, n):
        original_boundary = bounds[i]
        target = min(scene_changes, key=lambda s: abs(s - original_boundary))
        if abs(target - original_boundary) > tolerance:
            continue

        lo = bounds[i - 1] + min_duration
        hi = bounds[i + 1] - min_duration
        lo = max(lo, bounds[i - 1] + eps, bounds[i + 1] - max_duration)
        hi = min(hi, bounds[i + 1] - eps, bounds[i - 1] + max_duration)
        if lo > hi:
            continue

        new_boundary = max(lo, min(hi, target))
        if abs(new_boundary - original_boundary) < 1e-6:
            continue
        bounds[i] = new_boundary

    refined: list[SubtitleCue] = []
    for i, cue in enumerate(cues):
        refined.append(
            SubtitleCue(
                index=i + 1,
                start=bounds[i],
                end=bounds[i + 1],
                text=cue.text,
                confidence=getattr(cue, "confidence", 1.0),
                cps=getattr(cue, "cps", 0.0),
            )
        )

    # Recompute CPS after boundary moves; preserve all original checks + scene safety.
    for cue in refined:
        n_chars = len(cue.text.replace("\n", " "))
        cue.cps = n_chars / max(cue.end - cue.start, 1e-6)

    if not _contiguous(refined) or not _valid_durations(refined, min_duration, max_duration):
        return original_cues
    return refined


def _kill_tree(proc) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.kill()
    except Exception:
        pass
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


def detect_scene_changes(
    video_path: str | Path,
    *,
    threshold: float = 0.35,
    timeout: int = 120,
    cancel_check=None,
) -> list[float]:
    """Use FFmpeg scene detection; no CMD windows; empty list for audio/failure."""
    path = Path(video_path)
    if not path.is_file():
        return []
    if path.suffix.lower() in {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".wma", ".opus"}:
        return []

    try:
        from .audio import get_ffmpeg_exe

        cmd = [
            get_ffmpeg_exe(),
            "-hide_banner",
            "-i", str(path),
            "-vf", f"select='gt(scene,{threshold})',showinfo",
            "-an",
            "-f", "null",
            "-",
        ]
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            **_no_window_kwargs(),
        )
        started = time.monotonic()
        stderr_data = ""
        while True:
            cancelled = False
            if cancel_check:
                try:
                    cancelled = bool(cancel_check())
                except Exception:
                    cancelled = False
            timed_out = time.monotonic() - started > timeout
            if cancelled or timed_out:
                if proc.poll() is None:
                    try:
                        proc.kill()
                    except OSError:
                        try:
                            proc.terminate()
                        except Exception:
                            pass
                    except Exception:
                        pass
                try:
                    _out, err = proc.communicate(timeout=1)
                    _ = err
                except Exception:
                    _kill_tree(proc)
                if cancelled:
                    return []
                return []
            try:
                _stdout, stderr_data = proc.communicate(timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                continue
        text = stderr_data or ""
    except Exception:
        return []

    cuts: list[float] = []
    for match in re.finditer(r"pts_time:([0-9.]+)", text):
        try:
            cuts.append(float(match.group(1)))
        except ValueError:
            continue
    return sorted(set(round(c, 3) for c in cuts if c > 0.05))
