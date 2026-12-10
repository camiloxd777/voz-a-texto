"""Diálogo de revisión antes de exportar (sin audio)."""

from __future__ import annotations

import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from core.subtitles import SubtitleCue

from .timeutil import fmt_time, parse_time


# Puntuación básica (puntos, comas, punto y coma, dos puntos, etc.)
_PUNCT_BASIC_RE = re.compile(r"[.,;:…]")
# Exclamaciones e interrogaciones (incluye apertura en español)
_PUNCT_EXCL_QUEST_RE = re.compile(r"[!¡?¿]")


def _strip_punct_basic(text: str) -> str:
    cleaned = _PUNCT_BASIC_RE.sub("", text)
    cleaned = "\n".join(re.sub(r"[ \t]+", " ", ln).strip() for ln in cleaned.split("\n"))
    return cleaned.strip()


def _strip_punct_excl_quest(text: str) -> str:
    cleaned = _PUNCT_EXCL_QUEST_RE.sub("", text)
    cleaned = "\n".join(re.sub(r"[ \t]+", " ", ln).strip() for ln in cleaned.split("\n"))
    return cleaned.strip()


def _title_case(text: str) -> str:
    # Capitaliza la primera letra de cada palabra, sin romper apóstrofes.
    def cap_word(w: str) -> str:
        for i, ch in enumerate(w):
            if ch.isalpha():
                return w[:i] + ch.upper() + w[i + 1 :].lower()
        return w

    return "\n".join(
        " ".join(cap_word(w) for w in ln.split(" ")) for ln in text.split("\n")
    )


def _apply_case(text: str, mode: str) -> str:
    if mode == "upper":
        return text.upper()
    if mode == "lower":
        return text.lower()
    if mode == "title":
        return _title_case(text)
    return text  # normal


class ReviewDialog(QDialog):
    """Permite revisar/editar subtítulos antes de generar el archivo final."""

    def __init__(self, cues: list[SubtitleCue], info: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Revisar subtítulos antes de generar")
        self.resize(920, 620)

        self._cues: list[SubtitleCue] = [
            SubtitleCue(
                index=c.index, start=c.start, end=c.end, text=c.text,
                confidence=getattr(c, "confidence", 1.0),
                cps=getattr(c, "cps", 0.0),
            ) for c in cues
        ]
        self._info = info
        self._loading = False
        self._undo_stack: list = []
        self._redo_stack: list = []

        self._build_ui()
        self._populate_table()

    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(8)

        title = QLabel("Revisa los subtítulos antes de generar el archivo")
        title.setFont(QFont("Segoe UI", 14, QFont.Bold))
        root.addWidget(title)

        hint = QLabel("Edita el texto si hace falta antes de generar el archivo.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #aaa;")
        root.addWidget(hint)

        # Tabla editable
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["#", "Inicio", "Fin", "Texto", "⚠ Duda", "CPS"])
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 45)
        self.table.setColumnWidth(1, 110)
        self.table.setColumnWidth(2, 110)
        self.table.setColumnWidth(4, 55)
        self.table.setColumnWidth(5, 55)
        self.table.itemChanged.connect(self._on_item_changed)
        root.addWidget(self.table, 1)

        # Opciones de formato de texto
        fmt_row = QHBoxLayout()
        fmt_row.addWidget(QLabel("Texto:"))
        self.case_combo = QComboBox()
        self.case_combo.addItems(["Texto normal", "todo minúsculas", "TODO MAYÚSCULAS", "Tipo Título"])
        fmt_row.addWidget(self.case_combo)

        self.punct_basic_check = QCheckBox("Quitar puntuación (.,;:)")
        fmt_row.addWidget(self.punct_basic_check)

        self.punct_excl_check = QCheckBox("Quitar exclamaciones e interrogaciones (¡!¿?)")
        fmt_row.addWidget(self.punct_excl_check)

        fmt_row.addStretch(1)
        root.addLayout(fmt_row)

        # Buscar / reemplazar + saltar a duda
        fr_row = QHBoxLayout()
        self.find_edit = QLineEdit(); self.find_edit.setPlaceholderText("Buscar..."); self.find_edit.setMaximumWidth(140)
        self.replace_edit = QLineEdit(); self.replace_edit.setPlaceholderText("Reemplazar por..."); self.replace_edit.setMaximumWidth(140)
        self.replace_btn = QPushButton("Reemplazar todo"); self.replace_btn.clicked.connect(self._find_replace)
        self.jump_doubt_btn = QPushButton("⚠ Siguiente duda"); self.jump_doubt_btn.clicked.connect(self._jump_next_doubt)
        fr_row.addWidget(self.find_edit); fr_row.addWidget(self.replace_edit); fr_row.addWidget(self.replace_btn); fr_row.addWidget(self.jump_doubt_btn); fr_row.addStretch(1)
        root.addLayout(fr_row)

        # Botones finales
        btn_row = QHBoxLayout()
        self.undo_btn = QPushButton("↶ Deshacer")
        self.undo_btn.setShortcut("Ctrl+Z")
        self.undo_btn.clicked.connect(self._undo)
        btn_row.addWidget(self.undo_btn)
        self.redo_btn = QPushButton("↷ Rehacer")
        self.redo_btn.setShortcut("Ctrl+Y")
        self.redo_btn.clicked.connect(self._redo)
        btn_row.addWidget(self.redo_btn)
        btn_row.addStretch(1)

        self.cancel_btn = QPushButton("Cancelar")
        self.cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(self.cancel_btn)

        self.generate_btn = QPushButton("Generar archivo")
        self.generate_btn.setDefault(True)
        self.generate_btn.setMinimumHeight(36)
        self.generate_btn.clicked.connect(self._on_generate)
        btn_row.addWidget(self.generate_btn)

        root.addLayout(btn_row)

    # ------------------------------------------------------------------
    def _populate_table(self) -> None:
        self._loading = True
        self.table.setRowCount(0)
        for i, cue in enumerate(self._cues):
            self.table.insertRow(i)
            idx_item = QTableWidgetItem(str(i + 1))
            idx_item.setFlags(idx_item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(i, 0, idx_item)
            self.table.setItem(i, 1, QTableWidgetItem(fmt_time(cue.start)))
            self.table.setItem(i, 2, QTableWidgetItem(fmt_time(cue.end)))
            self.table.setItem(i, 3, QTableWidgetItem(cue.text))
            # "duda": confianza baja -> marca; CPS: velocidad de lectura alta -> aviso
            dubious = cue.confidence < 0.5
            fast = cue.cps > 21.0
            flag = QTableWidgetItem("⚠" if dubious else "")
            flag.setFlags(flag.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(i, 4, flag)
            cps_item = QTableWidgetItem(f"{cue.cps:.0f}" + ("!" if fast else ""))
            cps_item.setFlags(cps_item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(i, 5, cps_item)
        self._loading = False

    def _snapshot(self) -> list:
        return [(c.index, c.start, c.end, c.text, c.confidence, c.cps) for c in self._cues]

    def _restore(self, snap: list) -> None:
        self._loading = True
        self.table.blockSignals(True)
        self._cues = [
            SubtitleCue(index=i, start=s, end=e, text=t, confidence=conf, cps=cps)
            for (i, s, e, t, conf, cps) in snap
        ]
        self._populate_table()
        self.table.blockSignals(False)
        self._loading = False

    def _undo(self) -> None:
        if not self._undo_stack:
            return
        self._redo_stack.append(self._snapshot())
        snap = self._undo_stack.pop()
        self._restore(snap)

    def _redo(self) -> None:
        if not self._redo_stack:
            return
        self._undo_stack.append(self._snapshot())
        snap = self._redo_stack.pop()
        self._restore(snap)

    def _find_replace(self) -> None:
        find = self.find_edit.text()
        rep = self.replace_edit.text()
        if not find:
            return
        self._undo_stack.append(self._snapshot())
        self._redo_stack.clear()
        for c in self._cues:
            if find in c.text:
                c.text = c.text.replace(find, rep)
        self._populate_table()

    def _jump_next_doubt(self) -> None:
        n = len(self._cues)
        if n == 0:
            return
        cur = self.table.currentRow()
        start = (cur + 1) % n
        for k in range(n):
            i = (start + k) % n
            if self._cues[i].confidence < 0.5:
                item = self.table.item(i, 3)
                self.table.setCurrentCell(i, 3)
                if item:
                    self.table.scrollToItem(item)
                return

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._loading:
            return
        row = item.row()
        col = item.column()
        if row < 0 or row >= len(self._cues):
            return
        cue = self._cues[row]

        self._undo_stack.append(self._snapshot())
        self._redo_stack.clear()

        if col == 1:
            try:
                cue.start = parse_time(item.text())
            except ValueError:
                self._undo_stack.pop()
                self._revert(item, fmt_time(cue.start))
        elif col == 2:
            try:
                cue.end = parse_time(item.text())
            except ValueError:
                self._undo_stack.pop()
                self._revert(item, fmt_time(cue.end))
        elif col == 3:
            cue.text = item.text().strip()

    def _revert(self, item: QTableWidgetItem, text: str) -> None:
        self._loading = True
        item.setText(text)
        self._loading = False

    # ------------------------------------------------------------------
    def _apply_text_formatting(self) -> None:
        self._undo_stack.append(self._snapshot())
        self._redo_stack.clear()
        case_mode = {
            "Texto normal": "normal",
            "todo minúsculas": "lower",
            "TODO MAYÚSCULAS": "upper",
            "Tipo Título": "title",
        }.get(self.case_combo.currentText(), "normal")

        strip_basic = self.punct_basic_check.isChecked()
        strip_excl = self.punct_excl_check.isChecked()

        for cue in self._cues:
            text = cue.text
            if strip_basic:
                text = _strip_punct_basic(text)
            if strip_excl:
                text = _strip_punct_excl_quest(text)
            text = _apply_case(text, case_mode)
            cue.text = text

    def _on_generate(self) -> None:
        self._apply_text_formatting()
        # Reindexar
        for i, cue in enumerate(self._cues, 1):
            cue.index = i
        self.accept()

    def result_cues(self) -> list[SubtitleCue]:
        return self._cues
