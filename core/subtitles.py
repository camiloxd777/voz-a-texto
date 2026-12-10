"""Modelo de datos de subtítulos y post-procesado.

Convierte las palabras con marcas de tiempo (de la transcripción) en "cues"
(líneas de subtítulo) aplicando reglas tipo Premiere:

- máximo de caracteres por línea,
- pausa máxima dentro de una línea (para cortar en silencios),
- duración mínima y máxima por línea.

Agrupado inteligente (sin romper nada de lo anterior):
- no parte números entre subtítulos,
- corta tras fin de frase (. ! ?),
- evita terminar un subtítulo con palabra "colgante"
  (conjunción, preposición o artículo).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .transcriber import Word


@dataclass
class SubtitleCue:
    """Una línea de subtítulo lista para exportar."""

    index: int
    start: float
    end: float
    text: str
    confidence: float = 1.0   # confianza mínima de palabra (0..1)
    cps: float = 0.0          # velocidad de lectura (caracteres/seg)


@dataclass
class SubtitleTrack:
    """Colección de cues con utilidades de edición."""

    cues: list[SubtitleCue] = field(default_factory=list)

    def reindex(self) -> None:
        for i, cue in enumerate(self.cues, start=1):
            cue.index = i

    def to_words(self) -> list[Word]:
        """Reconstruye una lista plana de palabras (para re-procesar con
        otros parámetros si el usuario cambia el ajuste)."""
        words: list[Word] = []
        for cue in self.cues:
            parts = cue.text.split()
            if not parts:
                continue
            n = len(parts)
            duration = max(cue.end - cue.start, 0.0)
            per = duration / n
            for j, p in enumerate(parts):
                words.append(
                    Word(
                        start=cue.start + j * per,
                        end=cue.start + (j + 1) * per,
                        text=p,
                        probability=cue.confidence,
                    )
                )
        return words


def _format_cue_text(words: list[Word], max_lines: int = 1) -> str:
    texts = [w.text.strip() for w in words if w.text.strip()]
    if max_lines == 2 and len(texts) >= 2:
        # Reparte las palabras en 2 líneas (la primera con la mitad inferior,
        # p.ej. 3 palabras -> 1 y 2: "hola" / "cómo estás").
        split = len(texts) // 2
        return " ".join(texts[:split]) + "\n" + " ".join(texts[split:])
    return " ".join(texts)


def words_from_segments(segments) -> list[Word]:
    """Fallback si no hay timestamps de palabra: reparte cada segmento en palabras.

    Útil cuando Whisper no devuelve `word_timestamps`.
    """
    words: list[Word] = []
    for seg in segments:
        parts = seg.text.split()
        if not parts:
            continue
        per = max(seg.end - seg.start, 0.0) / len(parts)
        for i, p in enumerate(parts):
            words.append(
                Word(start=seg.start + i * per, end=seg.start + (i + 1) * per, text=p)
            )
    return words


# --- Agrupado inteligente -------------------------------------------------

# Conjunciones coordinantes: no deben quedar al final; se corta antes de ellas.
_COORD = {"y", "e", "o", "u", "ni", "pero", "sino", "mas", "aunque", "pues"}
# Conjunciones (incl. subordinantes).
_CONJUNCTIONS = _COORD | {
    "que", "si", "cuando", "como", "donde", "quien", "cual",
    "porque", "mientras", "asi", "así",
}
# Preposiciones.
_PREPOSITIONS = {
    "a", "ante", "bajo", "cabe", "con", "contra", "de", "desde", "en",
    "entre", "hacia", "hasta", "para", "por", "segun", "según", "sin",
    "so", "sobre", "tras", "al", "del",
}
# Artículos y determinantes.
_ARTICLES = {
    "el", "la", "los", "las", "un", "una", "unos", "unas", "lo",
    "mi", "tu", "su", "mis", "tus", "sus", "este", "esta", "estos", "estas",
    "ese", "esa", "esos", "esas", "aquel", "aquella",
}
# Pronombres/clíticos que no deben quedar colgados al final (van con su verbo).
_CLITICS = {"te", "me", "se", "nos", "le", "les", "lo", "la", "los", "las", "le", "os"}
# Palabras que no deben quedar colgadas al final de un subtítulo.
_DANGLING = _CONJUNCTIONS | _PREPOSITIONS | _ARTICLES | _CLITICS

_SENT_END = (".", "!", "?", "…", "。", "！", "？")
_NUM_RE = re.compile(r"^\d+$")
_NUM_CONT_RE = re.compile(r"^[.,]\d+")       # .437 / ,437
_NUM_TRAIL_RE = re.compile(r"^\d+\.$")       # 3.
_TRAIL_PUNCT_RE = re.compile(r"[.,;:!?…\"'\)\]]+$")


def _norm(text: str) -> str:
    """Minúsculas sin puntuación al final para comparar palabras."""
    return _TRAIL_PUNCT_RE.sub("", text.strip()).lower()


def _ends_sentence(token: str) -> bool:
    s = token.strip()
    if not s:
        return False
    if not s.endswith(_SENT_END):
        return False
    # No tratar punto de número decimal interno como fin de frase.
    if re.search(r"\d\.\d", s):
        return False
    return True


def _rejoin_numbers(words: list[Word]) -> list[Word]:
    """Une piezas de un número que Whisper haya separado (3 + .437 -> 3.437)."""
    out: list[Word] = []
    i = 0
    n = len(words)
    while i < n:
        w = words[i]
        t = w.text.strip()
        if _NUM_RE.match(t) and i + 1 < n:
            nxt = words[i + 1].text.strip()
            if _NUM_CONT_RE.match(nxt):
                merged = Word(start=w.start, end=words[i + 1].end, text=t + nxt,
                              probability=min(w.probability, words[i + 1].probability))
                out.append(merged)
                i += 2
                continue
        if _NUM_TRAIL_RE.match(t) and i + 1 < n and _NUM_RE.match(words[i + 1].text.strip()):
            merged = Word(start=w.start, end=words[i + 1].end,
                          text=t + words[i + 1].text.strip(),
                          probability=min(w.probability, words[i + 1].probability))
            out.append(merged)
            i += 2
            continue
        out.append(Word(start=w.start, end=w.end, text=t, probability=w.probability))
        i += 1
    return out


def _cue_chars(word_list: list[Word]) -> int:
    if not word_list:
        return 0
    return sum(len(w.text) for w in word_list) + max(0, len(word_list) - 1)


def _rebalance_boundaries(
    word_cues: list[list[Word]], max_words: int, max_chars: int
) -> list[list[Word]]:
    """Evita terminar un subtítulo con palabra colgante (additive, conservador)."""
    out = [list(c) for c in word_cues if c]
    i = 1
    while i < len(out):
        prev = out[i - 1]
        cur = out[i]
        # mover último de prev al inicio de cur si prev termina con colgante
        if (
            len(prev) >= 2
            and len(cur) + 1 <= max_words
            and _norm(prev[-1].text) in _DANGLING
        ):
            word = prev.pop()
            cur.insert(0, word)
            if _cue_chars(cur) > max_chars:
                # deshacer si se pasa de caracteres
                cur.pop(0)
                prev.append(word)
                i += 1
            # si se movió, re-verificar el mismo índice (por si queda otra colgante)
        else:
            i += 1
        # limpiar vacíos
        out = [c for c in out if c]
    return [c for c in out if c]


def build_cues(
    words: list[Word],
    max_words: int = 3,
    max_chars: int = 18,
    max_gap: float = 0.4,
    min_duration: float = 0.3,
    max_duration: float = 4.0,
    max_lines: int = 1,
    end_padding: float = 0.03,
) -> list[SubtitleCue]:
    """Agrupa palabras en cues (frases cortas, estilo guion).

    Parámetros
    ----------
    max_words     : máximo de palabras por cue (estilo guion).
    max_chars     : tope de seguridad por si una sola palabra es muy larga.
    max_gap       : pausa (s) entre palabras que fuerza un corte de cue.
    min_duration  : duración mínima de una cue (se extiende el final).
    max_duration  : duración máxima de una cue (se corta en silencio).
    max_lines     : número de líneas en las que se reparte el texto (1 o 2).
    end_padding   : margen extra al final de cada cue (s) para evitar cortes tempranos.
    """
    if not words:
        return []

    # Números intactos + palabras limpias.
    atomic = _rejoin_numbers([w for w in words if w.text.strip()])

    word_cues: list[list[Word]] = []
    current: list[Word] = []

    def flush() -> None:
        nonlocal current
        if not current:
            return
        word_cues.append(current)
        current = []

    for w in atomic:
        text = w.text.strip()

        # 1) Máximo de palabras por cue (estilo guion).
        if current and len(current) >= max_words:
            flush()

        # 2) Pausa antes de esta palabra -> cortar el cue.
        if current and (w.start - current[-1].end) > max_gap:
            flush()

        # 3) Duración máxima del cue.
        if current and (w.end - current[0].start) > max_duration and len(current) >= 2:
            flush()

        # 4) Tope de caracteres (seguridad ante palabras muy largas).
        if current:
            char_count = sum(len(x.text) for x in current) + len(text) + len(current)
            if char_count > max_chars:
                flush()

        # 5) No dejar una conjunción coordinante "colgando": cortar ANTES de
        #    ella (queda al inicio del siguiente subtítulo, no al final de este).
        if current and _norm(text) in _COORD:
            flush()

        # 5b) No separar clítico + verbo: cortar ANTES del clítico
        #     (porque te ayuda -> porque | te ayuda).
        if current and _norm(text) in _CLITICS:
            flush()

        current.append(w)

        # 6) Fin de frase -> cortar el cue (límite natural, no rompe límites previos).
        if _ends_sentence(text):
            flush()

    flush()

    # Agrupado inteligente: no terminar con palabra colgante.
    word_cues = _rebalance_boundaries(word_cues, max_words, max_chars)

    cues: list[SubtitleCue] = [
        _make_cue(wc, min_duration, max_lines, end_padding=end_padding)
        for wc in word_cues
        if wc
    ]

    # Rellenar huecos: que cada subtítulo termine donde empieza el siguiente,
    # para que no queden espacios vacíos en pantalla entre frases.
    for i in range(len(cues) - 1):
        cues[i].end = cues[i + 1].start

    track = SubtitleTrack(cues)
    track.reindex()
    return track.cues


def _make_cue(
    words: list[Word], min_duration: float, max_lines: int = 1, end_padding: float = 0.25
) -> SubtitleCue:
    start = min(w.start for w in words)
    end = max(w.end for w in words) + max(0.0, end_padding)

    # Garantizar duración mínima extendiendo el final.
    if end - start < min_duration:
        end = start + min_duration

    text = _format_cue_text(words, max_lines)
    confidence = min((w.probability for w in words), default=1.0)
    n_chars = len(text.replace("\n", " "))
    duration = max(end - start, 1e-6)
    cps = n_chars / duration

    return SubtitleCue(
        index=0, start=start, end=end, text=text, confidence=confidence, cps=cps
    )
