"""Ventana simple: selecciona audio, elige formato, transcribe y te da el archivo."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMenuBar,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.changelog import CHANGELOG
from core.exporters import to_ass, to_sbv, to_srt, to_ttml, to_vegas_csv
from core.hardware import detect_all, is_low_end, recommendation, vulkan_backend_ready
from core.logging_setup import get_logger, log_file
from core.translator import TARGET_LANGUAGES, download_language, is_language_installed
from core.updater import apply_update, check_for_update, download_update
from core.version import APP_VERSION

from .review_dialog import ReviewDialog
from .worker import TranscribeWorker

# Ajustes fijos del flujo simple.
BUILD_VARIANT = os.environ.get("SUBTITULOS_BUILD", "original").lower()
CUDA_ONLY = BUILD_VARIANT == "cuda"
AMD_VULKAN = BUILD_VARIANT == "amd"
FORCED_ALIGNMENT = (
    os.environ.get("SUBTITULOS_FORCED_ALIGNMENT", "").lower() in ("1", "true", "yes")
    or CUDA_ONLY
    or AMD_VULKAN
)

FPS = 60.0          # frame rate de tu proyecto de Vegas
LANGUAGE = "auto"   # detecta el idioma solo (español, inglés, etc.)
MODEL = "large-v3"  # el modelo más preciso de Whisper open-source
if CUDA_ONLY:
    DEVICE = "cuda"     # build NVIDIA: CUDA requerido, sin CPU/CUDA-fallback
elif AMD_VULKAN:
    DEVICE = "vulkan"   # build AMD: Vulkan requerido, sin CPU/CUDA-fallback
else:
    DEVICE = "auto"     # app original: usa GPU si hay, si no CPU
MAX_CHARS = 45      # tope de seguridad (el selector de palabras manda)
MAX_GAP = 0.4
MIN_DURATION = 0.3
MAX_DURATION = 4.0

# Opciones de palabras por subtítulo: (max_words, max_lines, etiqueta).
# max_words == 0 indica "Personalizar" (usa el valor del spinbox).
WORD_OPTIONS = [
    (1, 1, "1 palabra"),
    (2, 1, "2 palabras"),
    (3, 1, "3 palabras"),
    (4, 1, "4 palabras"),
    (5, 1, "5 palabras"),
    (0, 1, "Personalizar..."),
]

# Opciones de traducción (key, etiqueta).
TRANSLATE_OPTIONS = [
    ("original", "Mantener original"),
    ("en", "Inglés"),
    ("es", "Español"),
    ("ja", "Japonés"),
    ("zh", "Chino"),
    ("fr", "Francés"),
    ("pt", "Portugués"),
    ("ko", "Coreano"),
]

# Opciones de calidad/velocidad (key, etiqueta, beam, best_of, temperature, desc)
QUALITY_OPTIONS = [
    (
        "fast",
        "Rápido",
        1,
        1,
        [0.0],
        "Más veloz; puede fallar un poco en audio difícil.",
    ),
    (
        "balanced",
        "Equilibrado",
        5,
        5,
        [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
        "Buen balance entre velocidad y precisión.",
    ),
    (
        "max",
        "Calidad",
        8,
        8,
        [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
        "Alta precisión en una sola pasada.",
    ),
    (
        "ultra",
        "Máxima calidad",
        8,
        8,
        [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
        "Varias pasadas y audio ralentizado para el mejor resultado (mucho más lento).",
    ),
]

# Formatos disponibles (key, extensión, etiqueta, descripción).
FORMATS = [
    {
        "key": "csv",
        "ext": ".vegas.csv",
        "label": "CSV — Vegas",
        "desc": "Para Sony Vegas: Insert > Insert Subtitles from File.",
    },
    {
        "key": "srt",
        "ext": ".srt",
        "label": "SRT — Premiere / CapCut / DaVinci",
        "desc": "El formato universal: funciona en casi todo (Premiere, CapCut, DaVinci, YouTube...).",
    },
    {
        "key": "sbv",
        "ext": ".sbv",
        "label": "SBV — YouTube",
        "desc": "Formato de subtítulos de YouTube (SubViewer).",
    },
    {
        "key": "ass",
        "ext": ".ass",
        "label": "ASS — Anime / diseño",
        "desc": "Subtítulos con estilo avanzado: fuentes, colores y posiciones (anime, fansubs).",
    },
    {
        "key": "ttml",
        "ext": ".ttml",
        "label": "TTML — Broadcast / streaming",
        "desc": "XML profesional para TV y plataformas de streaming (Netflix, DASH).",
    },
]


def _config_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    d = base / "SubtitulosAutomaticos"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _load_config() -> dict:
    p = _config_dir() / "config.json"
    try:
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _save_config(cfg: dict) -> None:
    p = _config_dir() / "config.json"
    try:
        p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


THEMES = {
    "dark": {
        "name": "Oscuro",
        "bg": "#1e1e1e",
        "fg": "#ddd",
        "muted": "#888",
        "muted2": "#999",
        "accent": "#5bd3ff",
        "panel": "#2a2a2a",
        "border": "#3a3a3a",
        "btn_bg": "#333",
        "btn_fg": "#ddd",
        "input_bg": "#2b2b2b",
        "input_fg": "#eee",
    },
    "light": {
        "name": "Claro",
        "bg": "#f5f5f5",
        "fg": "#222",
        "muted": "#555",
        "muted2": "#666",
        "accent": "#0078d4",
        "panel": "#ffffff",
        "border": "#ccc",
        "btn_bg": "#e8e8e8",
        "btn_fg": "#222",
        "input_bg": "#ffffff",
        "input_fg": "#222",
    },
}


def _build_qss(theme: dict) -> str:
    return f"""
    QWidget {{ background: {theme['bg']}; color: {theme['fg']}; }}
    QLabel {{ background: transparent; }}
    QLineEdit, QComboBox, QSpinBox {{
        background: {theme['input_bg']}; color: {theme['input_fg']};
        border: 1px solid {theme['border']}; border-radius: 4px; padding: 4px 6px;
    }}
    QComboBox::drop-down {{ border: none; }}
    QPushButton {{
        background: {theme['btn_bg']}; color: {theme['btn_fg']};
        border: 1px solid {theme['border']}; border-radius: 4px; padding: 6px 10px;
    }}
    QPushButton:hover {{ border-color: {theme['accent']}; }}
    QPushButton:disabled {{ color: {theme['muted2']}; }}
    QProgressBar {{
        border: none; border-radius: 3px;
        background: {theme['panel']}; text-align: center; min-height: 12px;
    }}
    QProgressBar::chunk {{ background: {theme['accent']}; border-radius: 3px; }}
    QFrame {{ background: transparent; }}
    QGroupBox {{
        border: 1px solid {theme['border']}; border-radius: 6px;
        margin-top: 10px; padding-top: 6px;
        font-weight: bold;
    }}
    QGroupBox::title {{
        subcontrol-origin: margin; subcontrol-position: top left;
        left: 10px; padding: 0 4px; color: {theme['muted']};
    }}
    QMenuBar {{ background: transparent; color: {theme['fg']}; }}
    QMenuBar::item {{ background: transparent; padding: 4px 8px; }}
    QMenuBar::item:selected {{ background: {theme['btn_bg']}; }}
    QMenu {{
        background: {theme['panel']}; color: {theme['fg']};
        border: 1px solid {theme['border']}; min-width: 220px;
    }}
    QMenu::item {{ padding: 8px 22px; }}
    QMenu::item:selected {{ background: {theme['btn_bg']}; }}
    """


class UpdateCheckWorker(QThread):
    update_available = Signal(dict)
    up_to_date = Signal()
    failed = Signal(str)

    def run(self) -> None:
        try:
            info = check_for_update(timeout=10)
            if info:
                self.update_available.emit(info)
            else:
                self.up_to_date.emit()
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class UpdateDownloadWorker(QThread):
    progress = Signal(str)
    progress_bytes = Signal(int, int)  # downloaded, total
    finished_ok = Signal(str)
    failed = Signal(str)

    def __init__(self, update_info: dict, parent=None):
        super().__init__(parent)
        self.update_info = update_info

    def run(self) -> None:
        try:
            import tempfile
            from pathlib import Path

            self.progress.emit("Descargando actualización...")
            dest = Path(tempfile.gettempdir()) / "subtitulos-app-update.zip"
            download_update(
                self.update_info,
                dest,
                timeout=300,
                progress_cb=lambda d, t: self.progress_bytes.emit(d, t),
            )
            self.progress.emit("Aplicando actualización...")
            self.progress_bytes.emit(0, 0)  # indeterminado
            apply_update(dest)
            self.finished_ok.emit(str(dest))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class LanguageDownloadWorker(QThread):
    progress = Signal(int, int)  # downloaded, total
    finished_ok = Signal(str)    # lang code
    failed = Signal(str)

    def __init__(self, lang_code: str, parent=None):
        super().__init__(parent)
        self.lang_code = lang_code

    def run(self) -> None:
        try:
            download_language(
                self.lang_code,
                progress_cb=lambda d, t: self.progress.emit(d, t),
            )
            self.finished_ok.emit(self.lang_code)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class SimpleWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Subtítulos automáticos")
        self.resize(600, 560)
        self.setAcceptDrops(True)

        self._input_path: str | None = None
        self._worker: TranscribeWorker | None = None
        self._update_info: dict | None = None
        self._update_check_worker: UpdateCheckWorker | None = None
        self._update_dl_worker: UpdateDownloadWorker | None = None
        self._manual_update_check = False
        self._lang_dl_worker: LanguageDownloadWorker | None = None
        self._pending_transcribe: dict | None = None
        self._last_export_cues: list | None = None
        self._loading_prefs = False
        self._config = _load_config()
        self._theme_name = self._config.get("theme", "dark")
        if self._theme_name not in THEMES:
            self._theme_name = "dark"
        self.log = get_logger("gui")
        self.hw = detect_all()
        self.hw_rec = recommendation(self.hw)

        self._build_ui()
        self._apply_theme()
        self._load_prefs()
        self._start_update_check()

        # Diálogo de hardware: obligatorio la primera vez.
        if not self._config.get("hardware_seen"):
            self._config["hardware_seen"] = True
            _save_config(self._config)
            self._show_hardware_dialog(first_run=True)

    # ------------------------------------------------------------------
    # Drag & drop
    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path:
                self._load_file(path)
                break

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 12, 20, 12)
        root.setSpacing(10)

        # --- Menú ---
        self._build_menu(root)

        # --- Título ---
        title = QLabel("Subtítulos automáticos")
        title.setFont(QFont("Segoe UI", 20, QFont.Bold))
        title.setAlignment(Qt.AlignCenter)
        root.addWidget(title)

        self.subtitle_label = QLabel("Sube tu audio y genera subtítulos en el formato que elijas")
        self.subtitle_label.setAlignment(Qt.AlignCenter)
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setStyleSheet("color: #888;")
        root.addWidget(self.subtitle_label)

        # --- Banner de actualización ---
        self.update_frame = QFrame()
        self.update_frame.setVisible(False)
        uf_outer = QVBoxLayout(self.update_frame)
        uf_outer.setContentsMargins(12, 8, 12, 8)
        uf_outer.setSpacing(6)
        uf = QHBoxLayout()
        uf.setContentsMargins(0, 0, 0, 0)
        self.update_label = QLabel("Hay una actualización disponible.")
        self.update_label.setWordWrap(True)
        uf.addWidget(self.update_label, 1)
        self.changelog_btn = QPushButton("Ver cambios")
        self.changelog_btn.setFlat(True)
        self.changelog_btn.clicked.connect(self._show_changelog)
        uf.addWidget(self.changelog_btn)
        self.update_btn = QPushButton("Actualizar")
        self.update_btn.clicked.connect(self._download_and_apply_update)
        uf.addWidget(self.update_btn)
        uf_outer.addLayout(uf)
        self.update_progress = QProgressBar()
        self.update_progress.setVisible(False)
        self.update_progress.setTextVisible(True)
        self.update_progress.setFixedHeight(12)
        uf_outer.addWidget(self.update_progress)
        root.addWidget(self.update_frame)

        # --- Sección: Archivo ---
        file_group = QGroupBox("Archivo")
        fg = QVBoxLayout(file_group)
        fg.setSpacing(8)
        self.open_btn = QPushButton("Seleccionar audio / video")
        self.open_btn.setMinimumHeight(40)
        self.open_btn.setToolTip("Elige un audio/video o arrástralo a la ventana (Ctrl+O)")
        self.open_btn.clicked.connect(self._open_file)
        fg.addWidget(self.open_btn)
        self.file_label = QLabel("Arrastra un archivo aquí o usa el botón")
        self.file_label.setAlignment(Qt.AlignCenter)
        self.file_label.setWordWrap(True)
        self.file_label.setStyleSheet("color: #888;")
        fg.addWidget(self.file_label)
        root.addWidget(file_group)

        # --- Sección: Subtítulos ---
        sub_group = QGroupBox("Subtítulos")
        sg = QVBoxLayout(sub_group)
        sg.setSpacing(8)

        words_row = QHBoxLayout()
        self.words_label = QLabel("Palabras por línea:")
        words_row.addWidget(self.words_label)
        self.words_combo = QComboBox()
        self.words_combo.addItems([opt[2] for opt in WORD_OPTIONS])
        self.words_combo.setCurrentIndex(2)  # 3 palabras por defecto
        self.words_combo.currentIndexChanged.connect(self._save_prefs)
        self.words_combo.currentIndexChanged.connect(self._on_words_option_changed)
        words_row.addWidget(self.words_combo, 1)
        self.custom_words_spin = QSpinBox()
        self.custom_words_spin.setRange(1, 30)
        self.custom_words_spin.setValue(6)
        self.custom_words_spin.setVisible(False)
        self.custom_words_spin.valueChanged.connect(self._save_prefs)
        words_row.addWidget(self.custom_words_spin)
        sg.addLayout(words_row)

        tr_row = QHBoxLayout()
        self.tr_label = QLabel("Traducir:")
        tr_row.addWidget(self.tr_label)
        self.translate_combo = QComboBox()
        self._refresh_translate_combo()
        self.translate_combo.setCurrentIndex(0)  # Mantener original
        self.translate_combo.currentIndexChanged.connect(self._save_prefs)
        tr_row.addWidget(self.translate_combo, 1)
        sg.addLayout(tr_row)

        q_row = QHBoxLayout()
        self.q_label = QLabel("Calidad:")
        q_row.addWidget(self.q_label)
        self.quality_combo = QComboBox()
        self.quality_combo.addItems([opt[1] for opt in QUALITY_OPTIONS])
        self.quality_combo.setCurrentIndex(2)  # Calidad por defecto
        self.quality_combo.currentIndexChanged.connect(self._save_prefs)
        self.quality_combo.currentIndexChanged.connect(self._update_quality_desc)
        q_row.addWidget(self.quality_combo, 1)
        sg.addLayout(q_row)

        self.quality_desc = QLabel("")
        self.quality_desc.setWordWrap(True)
        self.quality_desc.setStyleSheet("color: #999; font-size: 11px;")
        sg.addWidget(self.quality_desc)
        self._update_quality_desc()

        fmt_row = QHBoxLayout()
        self.fmt_label = QLabel("Formato:")
        fmt_row.addWidget(self.fmt_label)
        self.format_combo = QComboBox()
        for fmt in FORMATS:
            self.format_combo.addItem(fmt["label"])
        self.format_combo.setCurrentIndex(1)  # SRT por defecto
        self.format_combo.currentIndexChanged.connect(self._save_prefs)
        self.format_combo.currentIndexChanged.connect(self._update_format_desc)
        fmt_row.addWidget(self.format_combo, 1)
        sg.addLayout(fmt_row)

        self.format_desc = QLabel("")
        self.format_desc.setWordWrap(True)
        self.format_desc.setStyleSheet("color: #999; font-size: 11px;")
        sg.addWidget(self.format_desc)
        self._update_format_desc()

        root.addWidget(sub_group)

        # --- Transcribir ---
        self.vulkan_check = QCheckBox("Acelerar con GPU AMD/Intel (Radeon) vía Vulkan")
        self.vulkan_check.setChecked(AMD_VULKAN)
        self.vulkan_check.toggled.connect(self._save_prefs)
        self.vulkan_check.setVisible(False if CUDA_ONLY or AMD_VULKAN else vulkan_backend_ready())
        root.addWidget(self.vulkan_check)

        self.transcribe_btn = QPushButton("📝  Transcribir")
        self.transcribe_btn.setMinimumHeight(44)
        self.transcribe_btn.setEnabled(False)
        self.transcribe_btn.setShortcut("Ctrl+Return")
        self.transcribe_btn.setToolTip("Transcribir el audio seleccionado (Ctrl+Enter)")
        self.transcribe_btn.clicked.connect(self._transcribe)
        root.addWidget(self.transcribe_btn)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        self.progress.setFormat("%p%")
        root.addWidget(self.progress)

        self.cancel_btn = QPushButton("Cancelar transcripción")
        self.cancel_btn.setVisible(False)
        self.cancel_btn.clicked.connect(self._cancel_transcription)
        root.addWidget(self.cancel_btn)

        self.stage_label = QLabel("")
        self.stage_label.setAlignment(Qt.AlignCenter)
        self.stage_label.setStyleSheet("color: #5bd3ff; font-weight: bold;")
        root.addWidget(self.stage_label)

        self.status_label = QLabel("")
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.setStyleSheet("color: #5bd3ff;")
        root.addWidget(self.status_label)

        # --- Resultado ---
        self.result_frame = QFrame()
        self.result_frame.setFrameShape(QFrame.StyledPanel)
        self.result_frame.setVisible(False)
        result_layout = QVBoxLayout(self.result_frame)
        self.done_label = QLabel("✅  ¡Listo! Tu archivo:")
        self.done_label.setFont(QFont("Segoe UI", 11, QFont.Bold))
        result_layout.addWidget(self.done_label)
        self.path_edit = QLineEdit()
        self.path_edit.setReadOnly(True)
        result_layout.addWidget(self.path_edit)
        buttons = QHBoxLayout()
        self.open_folder_btn = QPushButton("Abrir carpeta")
        self.open_folder_btn.clicked.connect(self._open_folder)
        buttons.addWidget(self.open_folder_btn)
        self.copy_btn = QPushButton("Copiar ruta")
        self.copy_btn.clicked.connect(self._copy_path)
        buttons.addWidget(self.copy_btn)
        self.save_as_btn = QPushButton("Guardar como...")
        self.save_as_btn.clicked.connect(self._save_as_again)
        buttons.addWidget(self.save_as_btn)
        self.open_editor_btn = QPushButton("Abrir en editor externo")
        self.open_editor_btn.clicked.connect(self._open_external_editor)
        buttons.addWidget(self.open_editor_btn)
        result_layout.addLayout(buttons)
        root.addWidget(self.result_frame)

        root.addStretch(1)

        # --- Barra inferior ---
        bottom = QHBoxLayout()
        self.version_label = QLabel(f"v{APP_VERSION}")
        self.version_label.setStyleSheet("color: #888; font-size: 11px;")
        bottom.addWidget(self.version_label)
        bottom.addStretch(1)
        self.credit_label = QLabel(
            '<a href="https://linktr.ee/maskuku" style="color:#888; text-decoration:none;">creado por masku</a>'
        )
        self.credit_label.setOpenExternalLinks(True)
        self.credit_label.setStyleSheet("font-size: 11px;")
        bottom.addWidget(self.credit_label)
        root.addLayout(bottom)

    def _build_menu(self, root) -> None:
        menubar = QMenuBar()
        menubar.setNativeMenuBar(False)

        file_menu = menubar.addMenu("Archivo")
        act_open = QAction("Seleccionar audio/video", self)
        act_open.setShortcut("Ctrl+O")
        act_open.triggered.connect(self._open_file)
        file_menu.addAction(act_open)
        act_quit = QAction("Salir", self)
        act_quit.triggered.connect(self.close)
        file_menu.addAction(act_quit)

        tools_menu = menubar.addMenu("Herramientas")
        act_check = QAction("Buscar actualizaciones", self)
        act_check.triggered.connect(self._manual_check_updates)
        tools_menu.addAction(act_check)
        act_notes = QAction("Notas del parche", self)
        act_notes.triggered.connect(self._show_patch_notes)
        tools_menu.addAction(act_notes)
        act_review = QAction("Revisar de nuevo", self)
        act_review.triggered.connect(self._re_review)
        tools_menu.addAction(act_review)
        act_prompt = QAction("Pista para la IA", self)
        act_prompt.triggered.connect(self._show_prompt_dialog)
        tools_menu.addAction(act_prompt)
        act_mgr = QAction("Gestor de descargas", self)
        act_mgr.triggered.connect(self._show_download_manager)
        tools_menu.addAction(act_mgr)
        act_log = QAction("Abrir log", self)
        act_log.triggered.connect(self._open_log)
        tools_menu.addAction(act_log)
        act_clear_log = QAction("Limpiar log", self)
        act_clear_log.triggered.connect(self._clear_log)
        tools_menu.addAction(act_clear_log)
        tools_menu.addSeparator()
        act_uninstall = QAction("Desinstalar", self)
        act_uninstall.triggered.connect(self._uninstall)
        tools_menu.addAction(act_uninstall)
        tools_menu.addSeparator()
        self.theme_action = QAction("Modo claro", self)
        self.theme_action.triggered.connect(self._toggle_theme)
        tools_menu.addAction(self.theme_action)

        help_menu = menubar.addMenu("Ayuda")
        act_how = QAction("Cómo funciona", self)
        act_how.triggered.connect(self._show_how_it_works)
        help_menu.addAction(act_how)
        act_info = QAction("Información del programa", self)
        act_info.triggered.connect(self._show_about)
        help_menu.addAction(act_info)
        act_hw = QAction("Mi equipo", self)
        act_hw.triggered.connect(self._show_hardware_dialog)
        help_menu.addAction(act_hw)

        root.addWidget(menubar)

    # ------------------------------------------------------------------
    # Tema
    def _toggle_theme(self) -> None:
        self._theme_name = "light" if self._theme_name == "dark" else "dark"
        self._config["theme"] = self._theme_name
        _save_config(self._config)
        self._apply_theme()

    def _apply_theme(self) -> None:
        theme = THEMES[self._theme_name]
        self.setStyleSheet(_build_qss(theme))
        if hasattr(self, "theme_action"):
            self.theme_action.setText("Modo claro" if self._theme_name == "dark" else "Modo oscuro")
        # Actualizar estilos inline para que respeten el tema
        muted = theme["muted"]
        muted2 = theme["muted2"]
        fg = theme["fg"]
        accent = theme["accent"]
        for lbl in [getattr(self, n, None) for n in ("subtitle_label", "file_label", "words_label", "tr_label", "q_label", "fmt_label")]:
            if lbl:
                lbl.setStyleSheet(f"color: {muted};")
        for lbl in [getattr(self, n, None) for n in ("quality_desc", "format_desc")]:
            if lbl:
                lbl.setStyleSheet(f"color: {muted2}; font-size: 11px;")
        if hasattr(self, "status_label"):
            self.status_label.setStyleSheet(f"color: {accent};")
        if hasattr(self, "version_label"):
            self.version_label.setStyleSheet(f"color: {muted2}; font-size: 11px;")
        if hasattr(self, "credit_label"):
            self.credit_label.setText(
                f'<a href="https://linktr.ee/maskuku" style="color:{muted}; text-decoration:none;">creado por masku</a>'
            )

    def _translate_option_label(self, key: str, label: str) -> str:
        if key in ("original", "en"):
            return label
        return label if is_language_installed(key) else f"{label} (descargar)"

    def _load_prefs(self) -> None:
        cfg = self._config
        self._loading_prefs = True
        try:
            def set_idx(combo, key, default):
                idx = cfg.get(key, default)
                if isinstance(idx, int) and 0 <= idx < combo.count():
                    combo.setCurrentIndex(idx)

            set_idx(self.words_combo, "words_index", 2)
            set_idx(self.translate_combo, "translate_index", 0)
            set_idx(self.quality_combo, "quality_index", 2)
            set_idx(self.format_combo, "format_index", 1)

            # palabras personalizadas
            try:
                self.custom_words_spin.setValue(int(cfg.get("custom_words", 6)))
            except Exception:
                self.custom_words_spin.setValue(6)
            self._on_words_option_changed()

            prompt = cfg.get("prompt_text", "")
            self._prompt_text = prompt if isinstance(prompt, str) else ""

            self._last_save_dir = cfg.get("last_save_dir", "")
            if hasattr(self, "vulkan_check"):
                if CUDA_ONLY:
                    self.vulkan_check.setChecked(False)
                elif AMD_VULKAN:
                    self.vulkan_check.setChecked(True)
                else:
                    self.vulkan_check.setChecked(bool(cfg.get("vulkan", False)) and vulkan_backend_ready())
        finally:
            self._loading_prefs = False

    def _save_prefs(self) -> None:
        if self._loading_prefs:
            return
        self._config["words_index"] = self.words_combo.currentIndex()
        self._config["translate_index"] = self.translate_combo.currentIndex()
        self._config["quality_index"] = self.quality_combo.currentIndex()
        self._config["format_index"] = self.format_combo.currentIndex()
        self._config["custom_words"] = self.custom_words_spin.value()
        self._config["prompt_text"] = getattr(self, "_prompt_text", "")
        self._config["vulkan"] = bool(hasattr(self, "vulkan_check") and self.vulkan_check.isChecked())
        self._config["theme"] = self._theme_name
        _save_config(self._config)

    def _refresh_translate_combo(self) -> None:
        current = self.translate_combo.currentIndex()
        self.translate_combo.blockSignals(True)
        self.translate_combo.clear()
        for key, label in TRANSLATE_OPTIONS:
            self.translate_combo.addItem(self._translate_option_label(key, label))
        if 0 <= current < len(TRANSLATE_OPTIONS):
            self.translate_combo.setCurrentIndex(current)
        self.translate_combo.blockSignals(False)

    def _update_format_desc(self) -> None:
        idx = self.format_combo.currentIndex()
        if 0 <= idx < len(FORMATS):
            self.format_desc.setText(FORMATS[idx]["desc"])

    def _update_quality_desc(self) -> None:
        idx = self.quality_combo.currentIndex()
        if 0 <= idx < len(QUALITY_OPTIONS):
            desc = QUALITY_OPTIONS[idx][5]
            key = QUALITY_OPTIONS[idx][0]
            if key == "ultra" and (self.hw_rec.get("mode") == "cpu" or self.hw_rec.get("warnings")):
                desc += "\n⚠️ AVISO: EN TU EQUIPO ESTA CALIDAD PUEDE TARDAR MUCHO."
            self.quality_desc.setText(desc)

    def _on_words_option_changed(self) -> None:
        idx = self.words_combo.currentIndex()
        is_custom = 0 <= idx < len(WORD_OPTIONS) and WORD_OPTIONS[idx][0] == 0
        self.custom_words_spin.setVisible(is_custom)

    def _open_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Selecciona un audio o video",
            "",
            "Medios (*.mp4 *.mkv *.mov *.avi *.mp3 *.wav *.m4a *.flac *.aac *.ogg);;Todos (*.*)",
        )
        if not path:
            return
        self._load_file(path)

    def _load_file(self, path: str) -> None:
        self._input_path = path
        self.file_label.setText(Path(path).name)
        self.transcribe_btn.setEnabled(True)
        self.result_frame.setVisible(False)
        self.status_label.setText("")
        self.log.info("Archivo seleccionado: %s", path)

    def _transcribe(self) -> None:
        if not self._input_path:
            return

        if CUDA_ONLY:
            try:
                import ctranslate2
                gpu_ok = ctranslate2.get_cuda_device_count() > 0
            except Exception:
                gpu_ok = False
            if not gpu_ok:
                self._show_error(
                    "GPU NVIDIA requerida",
                    "Esta build CUDA no incluye ni permite fallback CPU. "
                    "Necesitas NVIDIA + CUDA + driver compatible.",
                )
                return
        elif AMD_VULKAN:
            if not vulkan_backend_ready():
                self._show_error(
                    "GPU AMD Radeon + Vulkan requerida",
                    "Esta build AMD no incluye ni permite fallback CPU/CUDA. "
                    "Revisa componente Vulkan, whisper-cli, ggml-large-v3-q5_0, "
                    "runtime Vulkan y driver Radeon.",
                )
                return

        opt = WORD_OPTIONS[self.words_combo.currentIndex()]
        if opt[0] == 0:  # Personalizar
            max_words = self.custom_words_spin.value()
            max_lines = 1
        else:
            max_words, max_lines = opt[0], opt[1]
        target_language = TRANSLATE_OPTIONS[self.translate_combo.currentIndex()][0]
        q = QUALITY_OPTIONS[self.quality_combo.currentIndex()]
        quality_key, _, beam_size, best_of, temperature, _ = q

        params = dict(
            max_words=max_words,
            max_lines=max_lines,
            target_language=target_language,
            beam_size=beam_size,
            best_of=best_of,
            temperature=temperature,
            multi_pass=(quality_key == "ultra"),
            forced_alignment=FORCED_ALIGNMENT,
            scene_sync=FORCED_ALIGNMENT,
            initial_prompt=(getattr(self, "_prompt_text", "") or "").strip() or None,
            backend=(
                "faster-whisper"
                if CUDA_ONLY
                else "vulkan"
                if AMD_VULKAN
                else "vulkan"
                if (
                    hasattr(self, "vulkan_check")
                    and self.vulkan_check.isChecked()
                    and not self.vulkan_check.isHidden()
                    and vulkan_backend_ready()
                )
                else "faster-whisper"
            ),
        )

        if not is_language_installed(target_language):
            lang_label = dict(TRANSLATE_OPTIONS).get(target_language, target_language)
            from PySide6.QtWidgets import QMessageBox

            r = QMessageBox.question(
                self,
                "Descargar idioma",
                f"El idioma «{lang_label}» necesita descargarse antes de traducir.\n\n¿Descargarlo ahora?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
            if r != QMessageBox.Yes:
                return
            self._pending_transcribe = params
            self._start_language_download(target_language)
            return

        self._start_transcription(params)

    def _start_language_download(self, lang_code: str) -> None:
        self.transcribe_btn.setEnabled(False)
        self.open_btn.setEnabled(False)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        self.status_label.setText(f"Descargando idioma {lang_code}...")
        self.result_frame.setVisible(False)
        self._lang_dl_worker = LanguageDownloadWorker(lang_code, self)
        self._lang_dl_worker.progress.connect(self._on_lang_dl_progress)
        self._lang_dl_worker.finished_ok.connect(self._on_lang_dl_finished)
        self._lang_dl_worker.failed.connect(self._on_lang_dl_failed)
        self._lang_dl_worker.start()

    def _on_lang_dl_progress(self, downloaded: int, total: int) -> None:
        if total > 0:
            self.progress.setRange(0, total)
            self.progress.setValue(downloaded)
            pct = int(downloaded * 100 / total)
            self.status_label.setText(f"Descargando idioma... {pct}% ({downloaded/(1024*1024):.0f}/{total/(1024*1024):.0f} MB)")
        else:
            self.progress.setRange(0, 0)
            self.status_label.setText(f"Descargando idioma... {downloaded/(1024*1024):.0f} MB")

    def _on_lang_dl_finished(self, lang_code: str) -> None:
        self._refresh_translate_combo()
        params = self._pending_transcribe
        self._pending_transcribe = None
        if params:
            self.status_label.setText("Idioma descargado. Iniciando transcripción...")
            self._start_transcription(params)
        else:
            self.progress.setVisible(False)
            self.transcribe_btn.setEnabled(True)
            self.open_btn.setEnabled(True)
            self.status_label.setText("Idioma descargado.")

    def _on_lang_dl_failed(self, msg: str) -> None:
        self._pending_transcribe = None
        self.progress.setVisible(False)
        self.transcribe_btn.setEnabled(True)
        self.open_btn.setEnabled(True)
        self.status_label.setText("")
        self._show_error("Error descargando idioma", msg)

    def _start_transcription(self, params: dict) -> None:
        self._worker = TranscribeWorker(
            self._input_path,
            model=MODEL,
            language=LANGUAGE,
            device=DEVICE,
            max_words=params["max_words"],
            max_chars=MAX_CHARS,
            max_gap=MAX_GAP,
            min_duration=MIN_DURATION,
            max_duration=MAX_DURATION,
            max_lines=params["max_lines"],
            target_language=params["target_language"],
            beam_size=params["beam_size"],
            best_of=params["best_of"],
            temperature=params["temperature"],
            multi_pass=params.get("multi_pass", False),
            initial_prompt=params.get("initial_prompt"),
            backend=params.get("backend", "faster-whisper"),
            forced_alignment=params.get("forced_alignment", FORCED_ALIGNMENT),
            scene_sync=params.get("scene_sync", FORCED_ALIGNMENT),
        )
        self._worker.progress.connect(self._on_progress)
        self._worker.progress_pct.connect(self._on_transcribe_progress_pct)
        self._worker.finished_ok.connect(self._on_finished)
        self._worker.failed.connect(self._on_failed)
        self._worker.cancelled.connect(self._on_cancelled)

        self.transcribe_btn.setEnabled(False)
        self.open_btn.setEnabled(False)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        self.progress.setValue(0)
        self.stage_label.setText("Preparando...")
        self.status_label.setText("Preparando...")
        self.cancel_btn.setVisible(True)
        self.cancel_btn.setEnabled(True)
        self.result_frame.setVisible(False)
        self._worker.start()

    def _on_progress(self, msg: str) -> None:
        if self._worker and self._worker._cancelled:
            return
        self.stage_label.setText(msg)
        self.status_label.setText(msg)
        # Fuera de la fase de transcripción la barra queda indeterminada.
        if "Transcribiendo" not in msg:
            self.progress.setRange(0, 0)

    def _on_transcribe_progress_pct(self, pct: int) -> None:
        if self._worker and self._worker._cancelled:
            return
        if self.progress.maximum() == 0:
            self.progress.setRange(0, 100)
        self.progress.setValue(pct)
        self.stage_label.setText(f"Transcribiendo... {pct}%")
        self.status_label.setText(f"Transcribiendo... {pct}%")

    def _on_finished(self, cues: list, audio_path: str, info: dict) -> None:
        if self._worker and self._worker._cancelled:
            self._on_cancelled()
            self._cleanup_audio(audio_path)
            return
        self.progress.setVisible(False)
        self.progress.setRange(0, 0)
        self.progress.setValue(0)
        self.cancel_btn.setVisible(False)
        self.cancel_btn.setEnabled(False)
        self.stage_label.setText("")
        self.transcribe_btn.setEnabled(True)
        self.open_btn.setEnabled(True)

        if not cues:
            self.status_label.setText("No se detectó voz en el audio.")
            self._cleanup_audio(audio_path)
            return

        # Revisión antes de generar el archivo.
        self.status_label.setText(f"Transcripción lista: {len(cues)} subtítulos. Revisa antes de generar.")
        self._last_cues = [type(c)(index=c.index, start=c.start, end=c.end, text=c.text,
                                   confidence=getattr(c, "confidence", 1.0), cps=getattr(c, "cps", 0.0)) for c in cues]
        self._last_info = info
        dialog = ReviewDialog(cues, info, self)
        accepted = dialog.exec()
        self._cleanup_audio(audio_path)

        if not accepted:
            self.status_label.setText("Revisión cancelada. No se generó ningún archivo.")
            return

        final_cues = dialog.result_cues()
        if not final_cues:
            self.status_label.setText("No hay subtítulos para exportar.")
            return

        fmt = FORMATS[self.format_combo.currentIndex()]
        self._last_export_cues = final_cues
        out_path = self._ask_save_path(fmt)

        if not out_path:
            self.status_label.setText("Exportación cancelada.")
            return

        self._export_cues(final_cues, fmt, out_path)

        self.status_label.setText(f"Listo: {len(final_cues)} subtítulos.")
        self.done_label.setText(f"✅  ¡Listo! Tu archivo ({fmt['label']}):")
        self.path_edit.setText(str(out_path))
        self.result_frame.setVisible(True)
        self.log.info("Exportado a %s (%s)", out_path, fmt["key"])

    def _ask_save_path(self, fmt: dict) -> Path | None:
        if getattr(self, "_last_save_dir", "") and os.path.isdir(self._last_save_dir):
            default_dir = self._last_save_dir
        else:
            default_dir = str(Path(self._input_path).parent)
        default_name = Path(self._input_path).stem + fmt["ext"]
        filters = {
            "csv": "Vegas CSV (*.csv)",
            "srt": "SRT (*.srt)",
            "sbv": "SBV (*.sbv)",
            "ass": "ASS (*.ass)",
            "ttml": "TTML (*.ttml)",
        }
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Guardar subtítulos como",
            str(Path(default_dir) / default_name),
            filters.get(fmt["key"], "Todos (*.*)"),
        )
        if not path:
            return None
        p = Path(path)
        if not p.suffix:
            p = p.with_suffix(fmt["ext"].replace(".vegas", "") if fmt["key"] == "csv" else fmt["ext"])
        # recordar carpeta elegida
        try:
            self._last_save_dir = str(p.parent)
            self._config["last_save_dir"] = self._last_save_dir
            _save_config(self._config)
        except Exception:
            pass
        return p

    def _export_cues(self, cues: list, fmt: dict, out_path: Path) -> None:
        key = fmt["key"]
        if key == "csv":
            out_path.write_text(to_vegas_csv(cues, fps=FPS), encoding="utf-8")
        elif key == "srt":
            out_path.write_text(to_srt(cues), encoding="utf-8")
        elif key == "sbv":
            out_path.write_text(to_sbv(cues), encoding="utf-8")
        elif key == "ass":
            out_path.write_text(to_ass(cues), encoding="utf-8")
        elif key == "ttml":
            out_path.write_text(to_ttml(cues), encoding="utf-8")

    def _save_as_again(self) -> None:
        cues = getattr(self, "_last_export_cues", None)
        if not cues:
            return
        fmt = FORMATS[self.format_combo.currentIndex()]
        out_path = self._ask_save_path(fmt)
        if not out_path:
            return
        self._export_cues(cues, fmt, out_path)
        self.path_edit.setText(str(out_path))
        self.status_label.setText(f"Guardado en: {out_path.name}")
        self.log.info("Re-exportado a %s (%s)", out_path, fmt["key"])

    def _open_external_editor(self) -> None:
        path = self.path_edit.text().strip()
        if not path:
            return
        # abrir con la app predeterminada del sistema
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path))))

    def _re_review(self) -> None:
        cues = getattr(self, "_last_cues", None)
        info = getattr(self, "_last_info", {}) or {}
        if not cues:
            self.status_label.setText("No hay transcripción previa para revisar.")
            return
        fmt = FORMATS[self.format_combo.currentIndex()]
        dialog = ReviewDialog(cues, info, self)
        accepted = dialog.exec()
        if not accepted:
            return
        final_cues = dialog.result_cues()
        if not final_cues:
            return
        out_path = self._ask_save_path(fmt)
        if not out_path:
            return
        self._export_cues(final_cues, fmt, out_path)
        self._last_export_cues = final_cues
        self.path_edit.setText(str(out_path))
        self.result_frame.setVisible(True)
        self.status_label.setText(f"Re-guardado: {out_path.name}")
        self.log.info("Re-revisado y exportado a %s (%s)", out_path, fmt["key"])

    @staticmethod
    def _cleanup_audio(audio_path: str | None) -> None:
        if not audio_path:
            return
        try:
            Path(audio_path).unlink(missing_ok=True)
        except Exception:
            pass

    def _on_failed(self, msg: str) -> None:
        if self._worker and self._worker._cancelled:
            self._on_cancelled()
            return
        self.progress.setVisible(False)
        self.progress.setRange(0, 0)
        self.progress.setValue(0)
        self.cancel_btn.setVisible(False)
        self.cancel_btn.setEnabled(False)
        self.transcribe_btn.setEnabled(True)
        self.open_btn.setEnabled(True)
        self.stage_label.setText("")
        self.status_label.setText("")
        self.result_frame.setVisible(False)
        self._show_error("Error", msg)

    def _on_cancelled(self) -> None:
        self.progress.setVisible(False)
        self.progress.setRange(0, 0)
        self.progress.setValue(0)
        self.cancel_btn.setVisible(False)
        self.cancel_btn.setEnabled(False)
        self.transcribe_btn.setEnabled(True)
        self.open_btn.setEnabled(True)
        self.stage_label.setText("")
        self.status_label.setText("")
        self.result_frame.setVisible(False)

    def _cancel_transcription(self) -> None:
        if self._worker:
            self._worker.cancel()
        self.progress.setVisible(False)
        self.progress.setRange(0, 0)
        self.progress.setValue(0)
        self.cancel_btn.setVisible(False)
        self.cancel_btn.setEnabled(False)
        self.transcribe_btn.setEnabled(True)
        self.open_btn.setEnabled(True)
        self.stage_label.setText("")
        self.status_label.setText("")
        self.result_frame.setVisible(False)

    # ------------------------------------------------------------------
    # Actualizaciones
    def _start_update_check(self, manual: bool = False) -> None:
        self._manual_update_check = manual
        if manual and hasattr(self, "check_updates_btn"):
            self.check_updates_btn.setEnabled(False)
            self.check_updates_btn.setText("Buscando...")
        self._update_check_worker = UpdateCheckWorker(self)
        self._update_check_worker.update_available.connect(self._on_update_available)
        self._update_check_worker.up_to_date.connect(self._on_update_up_to_date)
        self._update_check_worker.failed.connect(self._on_update_check_failed)
        self._update_check_worker.start()

    def _manual_check_updates(self) -> None:
        self._start_update_check(manual=True)

    def _restore_check_updates_btn(self) -> None:
        if hasattr(self, "check_updates_btn"):
            self.check_updates_btn.setEnabled(True)
            self.check_updates_btn.setText("Buscar actualizaciones")

    def _show_changelog(self) -> None:
        # Mostrar las novedades de la versión en la que está el usuario.
        from PySide6.QtWidgets import QDialog, QTextBrowser, QVBoxLayout

        dlg = QDialog(self)
        dlg.setWindowTitle(f"Novedades v{APP_VERSION}")
        dlg.resize(520, 400)
        lay = QVBoxLayout(dlg)
        tb = QTextBrowser()
        items = CHANGELOG.get(APP_VERSION)
        if items:
            parts = [f"<h3>v{APP_VERSION}</h3><ul>"]
            for it in items:
                parts.append(f"<li>{it}</li>")
            parts.append("</ul>")
            tb.setHtml("".join(parts))
        else:
            tb.setHtml(f"<p>Sin notas de la versión v{APP_VERSION}.</p>")
        lay.addWidget(tb)
        dlg.exec()

    def _show_patch_notes(self) -> None:
        from PySide6.QtWidgets import QDialog, QTextBrowser, QVBoxLayout

        dlg = QDialog(self)
        dlg.setWindowTitle("Notas del parche")
        dlg.resize(520, 440)
        lay = QVBoxLayout(dlg)
        tb = QTextBrowser()

        def ver_key(item):
            v = item[0]
            try:
                return tuple(int(p) for p in v.split("."))
            except Exception:
                return (0,)

        parts = []
        for ver, items in sorted(CHANGELOG.items(), key=lambda x: ver_key(x), reverse=True):
            parts.append(f"<h3>v{ver}</h3><ul>")
            for it in items:
                parts.append(f"<li>{it}</li>")
            parts.append("</ul>")
        tb.setHtml("".join(parts))
        lay.addWidget(tb)
        dlg.exec()

    def _show_how_it_works(self) -> None:
        from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout

        dlg = QDialog(self)
        dlg.setWindowTitle("Cómo funciona")
        dlg.resize(480, 320)
        lay = QVBoxLayout(dlg)
        lbl = QLabel(
            "<h3>Cómo funciona</h3>"
            "<p><b>1. Elige tu archivo</b> — un audio o video (o arrástralo a la ventana).</p>"
            "<p><b>2. Configura</b> — cuántas palabras por línea, idioma, calidad y formato.</p>"
            "<p><b>3. Transcribe</b> — la IA escucha el audio <b>localmente</b> (sin internet) y genera subtítulos con tiempos.</p>"
            "<p><b>4. Revisa y guarda</b> — ajusta el texto si hace falta y guárdalo en el formato que necesite tu editor.</p>"
            "<p>Todo ocurre en tu PC: el modelo de IA y la traducción son locales.</p>"
        )
        lbl.setWordWrap(True)
        lbl.setTextFormat(Qt.RichText)
        lay.addWidget(lbl)
        dlg.exec()

    def _show_prompt_dialog(self) -> None:
        from PySide6.QtWidgets import QDialog, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

        dlg = QDialog(self)
        dlg.setWindowTitle("Pista para la IA (initial_prompt)")
        dlg.resize(460, 220)
        lay = QVBoxLayout(dlg)
        lbl = QLabel("Palabras sueltas o ejemplo corto (nombres/vocabulario/estilo). No son instrucciones.")
        lbl.setWordWrap(True); lay.addWidget(lbl)
        edit = QPlainTextEdit()
        edit.setPlainText(getattr(self, "_prompt_text", ""))
        edit.setPlaceholderText("Phoenix, healer, DPS, Nacho...")
        lay.addWidget(edit)
        btn = QPushButton("Guardar")
        def save():
            self._prompt_text = edit.toPlainText().strip()
            self._save_prefs(); dlg.accept()
        btn.clicked.connect(save); lay.addWidget(btn)
        dlg.exec()

    def _show_download_manager(self) -> None:
        from PySide6.QtWidgets import (
            QDialog, QLabel, QListWidget, QPushButton, QVBoxLayout, QMessageBox,
        )
        from core.translator import list_installed_languages, list_installed_packages, uninstall_language

        dlg = QDialog(self)
        dlg.setWindowTitle("Gestor de descargas")
        dlg.resize(480, 360)
        lay = QVBoxLayout(dlg)

        lay.addWidget(QLabel("Idiomas de traducción descargados:"))
        lang_list = QListWidget(); lay.addWidget(lang_list, 1)

        def refresh():
            lang_list.clear()
            langs = list_installed_languages()
            if not langs:
                lang_list.addItem("(ninguno descargado)")
            else:
                for c in langs:
                    lang_list.addItem(c)
        refresh()

        def remove_selected():
            item = lang_list.currentItem()
            if not item: return
            code = item.text().strip()
            if not code or code.startswith("("): return
            ok = uninstall_language(code)
            self._refresh_translate_combo()
            refresh()
            QMessageBox.information(dlg, "Gestor", f"«{code}» " + ("desinstalado." if ok else "no se pudo desinstalar."))
        btn_rm = QPushButton("Desinstalar seleccionado"); btn_rm.clicked.connect(remove_selected); lay.addWidget(btn_rm)

        pkgs = list_installed_packages()
        info = QLabel("Paquetes en disco: " + (str(len(pkgs)) if pkgs else "0")); lay.addWidget(info)

        dlg.exec()

    def _show_about(self) -> None:
        from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout
        from core.version import APP_VERSION

        dlg = QDialog(self)
        dlg.setWindowTitle("Información del programa")
        dlg.resize(520, 440)
        lay = QVBoxLayout(dlg)
        text = (
            f"<h3>Subtítulos automáticos v{APP_VERSION}</h3>"
            "<p>Transcribe audio/video en local y genera subtítulos con tiempos.</p>"
            "<p><b>Idioma</b>: interfaz en español; detecta el idioma del audio; traduce a idiomas bajo demanda.</p>"
            "<p><b>IA</b>: Whisper <b>large-v3</b> (faster-whisper, local/offline). "
            "No envía tu audio a internet. GPU NVIDIA (CUDA), AMD/Intel (Vulkan) o CPU. "
            "Calidad <b>Máxima calidad</b> = varias pasadas + audio ralentizado; en Vulkan, una pasada.</p>"
            "<p><b>¿Qué es CPS?</b> Caracteres por segundo. Si es muy alto (~&gt;21), el subtítulo puede ser rápido para leer.</p>"
            "<p><b>¿Qué son las 'dudas' (⚠)?</b> Whisper da confianza por palabra. Si un subtítulo tiene palabra poco segura, "
            "se marca ⚠ para que lo revises. No significa que esté mal, solo que conviene revisarlo.</p>"
            "<p><b>¿Por qué se abren/cierran CMDs?</b> Cuando ocurre, suele ser porque se usa <b>ffmpeg</b> "
            "(extraer/ralentizar audio) o un pequeño script de actualización que reemplaza archivos y reabre la app; "
            "es breve y se cierra sola. La app intenta evitar esas ventanas (<i>CREATE_NO_WINDOW</i>).</p>"
            "<p><b>Cómo funciona</b>: elegir archivo → configurar → transcribir → revisar → exportar.</p>"
        )
        lbl = QLabel(text); lbl.setWordWrap(True); lbl.setTextFormat(Qt.RichText); lay.addWidget(lbl)
        dlg.exec()

    def _show_hardware_dialog(self, first_run: bool = False) -> None:
        from html import escape

        from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout

        hw = self.hw
        rec = self.hw_rec
        vk = hw.get("vulkan") or {}
        vk_names = list(vk.get("vulkan_names") or [])
        vk_names_txt = escape(", ".join(map(str, vk_names[:3]))) if vk_names else "No detectada"
        vk_amd_intel = bool(vk.get("amd") or vk.get("intel") or vk.get("radeon") or vk.get("os_amd") or vk.get("os_intel"))
        try:
            from core.transcriber_vulkan import find_ggml_model, find_whisper_cli
            vk_engine = bool(find_whisper_cli() and find_ggml_model())
        except Exception:
            vk_engine = False
        vk_ready = vulkan_backend_ready()

        dlg = QDialog(self)
        dlg.setWindowTitle("Mi equipo")
        dlg.resize(500, 430)
        lay = QVBoxLayout(dlg)

        lines = ["<h3>Tu equipo</h3>", "<ul>"]
        lines.append(f"<li><b>Gráfica:</b> {rec['gpu_txt']}</li>")
        lines.append(f"<li><b>Procesador:</b> {rec['cpu_txt']} ({rec['threads']} hilos)</li>")
        lines.append(f"<li><b>RAM:</b> {rec['ram_gb']} GB</li>")
        lines.append(f"<li><b>GPU Vulkan:</b> {vk_names_txt}</li>")
        lines.append(f"<li><b>AMD Radeon / Intel:</b> {'Sí' if vk_amd_intel else 'No'}</li>")
        lines.append(f"<li><b>Runtime Vulkan:</b> {'Sí' if vk.get('runtime') else 'No'}</li>")
        lines.append(f"<li><b>Motor Vulkan + modelo incluidos:</b> {'Sí' if vk_engine else 'No'}</li>")
        lines.append(f"<li><b>Checkbox Vulkan visible:</b> {'Sí' if vk_ready else 'No'}</li>")
        lines.append("</ul>")
        lines.append(f"<p>{rec['summary']}</p>")
        if vk_ready:
            lines.append("<p><b>Vulkan está disponible.</b> Prueba el checkbox y mide velocidad/calidad en tu GPU.</p>")
        for w in rec["warnings"]:
            lines.append(f"<p style='color:#e05;'><b>{w}</b></p>")

        lbl = QLabel("".join(lines))
        lbl.setWordWrap(True)
        lbl.setTextFormat(Qt.RichText)
        lay.addWidget(lbl)

        btn = QPushButton("Entendido")
        btn.setMinimumHeight(32)
        btn.clicked.connect(dlg.accept)
        lay.addWidget(btn)

        dlg.exec()

    def _uninstall(self) -> None:
        import sys
        from PySide6.QtWidgets import QMessageBox

        exe_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else None
        unins = None
        if exe_dir:
            for name in ("unins000.exe", "uninstall.exe"):
                p = exe_dir / name
                if p.exists():
                    unins = p
                    break

        if not unins:
            QMessageBox.information(
                self, "Desinstalar",
                "No se encontró el desinstalador.\n\n"
                "Estás usando la versión portátil (no instalada), así que no hay nada que desinstalar.\n"
                "Para quitarla, borra la carpeta del programa.",
            )
            return

        r = QMessageBox.question(
            self, "Desinstalar",
            "¿Seguro que quieres desinstalar la aplicación?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if r != QMessageBox.Yes:
            return

        import subprocess
        subprocess.Popen([str(unins)])
        QApplication.quit()

    def _on_update_available(self, info: dict) -> None:
        self._update_info = info
        version = info.get("version", "?")
        self.update_label.setText(f"Actualización disponible: v{version} (actual: v{APP_VERSION})")
        self.update_btn.setVisible(True)
        self.update_btn.setText("Actualizar")
        self.update_btn.setEnabled(True)
        self.update_progress.setVisible(False)
        self.update_frame.setStyleSheet(
            "QFrame { background: #1f3a2b; border: 1px solid #2f6b45; border-radius: 6px; }"
            "QLabel { color: #dff5e6; }"
        )
        self.update_frame.setVisible(True)
        self._restore_check_updates_btn()
        self._manual_update_check = False

    def _on_update_up_to_date(self) -> None:
        if self._manual_update_check:
            self.update_label.setText(f"Ya estás en la última versión (v{APP_VERSION}).")
            self.update_btn.setVisible(False)
            self.update_progress.setVisible(False)
            self.update_frame.setStyleSheet(
                "QFrame { background: #1f2f3a; border: 1px solid #2f5570; border-radius: 6px; }"
                "QLabel { color: #dfeef5; }"
            )
            self.update_frame.setVisible(True)
        self._restore_check_updates_btn()
        self._manual_update_check = False

    def _on_update_check_failed(self, msg: str) -> None:
        if self._manual_update_check:
            self.update_label.setText(f"No se pudo buscar actualizaciones: {msg}")
            self.update_btn.setVisible(False)
            self.update_progress.setVisible(False)
            self.update_frame.setStyleSheet(
                "QFrame { background: #3a2a1f; border: 1px solid #70502f; border-radius: 6px; }"
                "QLabel { color: #f5eadf; }"
            )
            self.update_frame.setVisible(True)
        self._restore_check_updates_btn()
        self._manual_update_check = False

    def _download_and_apply_update(self) -> None:
        if not self._update_info:
            return
        self.update_btn.setVisible(True)
        self.update_btn.setEnabled(False)
        self.update_btn.setText("Descargando...")
        self.update_progress.setVisible(True)
        self.update_progress.setRange(0, 0)  # indeterminado hasta recibir bytes
        self._update_dl_worker = UpdateDownloadWorker(self._update_info, self)
        self._update_dl_worker.progress.connect(self._on_update_progress)
        self._update_dl_worker.progress_bytes.connect(self._on_update_progress_bytes)
        self._update_dl_worker.finished_ok.connect(self._on_update_applied)
        self._update_dl_worker.failed.connect(self._on_update_failed)
        self._update_dl_worker.start()

    def _on_update_progress(self, msg: str) -> None:
        self.update_label.setText(msg)

    def _on_update_progress_bytes(self, downloaded: int, total: int) -> None:
        if total > 0:
            self.update_progress.setRange(0, total)
            self.update_progress.setValue(downloaded)
            pct = int(downloaded * 100 / total)
            mb_d = downloaded / (1024 * 1024)
            mb_t = total / (1024 * 1024)
            self.update_progress.setFormat(f"{pct}%  ({mb_d:.0f}/{mb_t:.0f} MB)")
        else:
            # indeterminado (aplicando) o sin total
            if downloaded == 0 and total == 0:
                self.update_progress.setRange(0, 0)
                self.update_progress.setFormat("Aplicando actualización...")
            else:
                self.update_progress.setRange(0, 0)
                mb_d = downloaded / (1024 * 1024)
                self.update_progress.setFormat(f"{mb_d:.0f} MB descargados")

    def _on_update_applied(self, _path: str) -> None:
        import sys
        self.update_progress.setRange(0, 1)
        self.update_progress.setValue(1)
        self.update_progress.setFormat("Actualización aplicada")
        if getattr(sys, "frozen", False):
            self.update_label.setText("Reiniciando...")
            self._show_changelog()
            # El updater reemplazará archivos y relanzará la app.
            from PySide6.QtWidgets import QApplication
            QApplication.quit()
        else:
            self.update_btn.setText("Descargada")
            self.update_label.setText(
                self.update_label.text() + " (en desarrollo: extraída en _update_extracted/)"
            )

    def _on_update_failed(self, msg: str) -> None:
        self.update_progress.setVisible(False)
        self.update_btn.setVisible(True)
        self.update_btn.setEnabled(True)
        self.update_btn.setText("Reintentar")
        self.update_label.setText(f"Error al actualizar: {msg}")

    def _open_folder(self) -> None:
        path = self.path_edit.text().strip()
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))

    def _open_log(self) -> None:
        p = log_file()
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def _clear_log(self) -> None:
        p = log_file()
        try:
            p.write_text("", encoding="utf-8")
        except Exception as exc:
            self._show_error("No se pudo limpiar el log", str(exc))
            return
        self.log.info("Log limpiado por el usuario")
        self.status_label.setText("🧹 Log limpiado.")

    def _show_error(self, title: str, msg: str) -> None:
        self.log.error("%s: %s", title, msg)
        from PySide6.QtWidgets import QMessageBox

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Critical)
        box.setWindowTitle(title)
        box.setText(msg)
        box.setInformativeText(f"Puedes ver más detalles en el log:\n{log_file()}")
        box.addButton("Cerrar", QMessageBox.RejectRole)
        btn = box.addButton("Abrir log", QMessageBox.ActionRole)
        box.exec()
        if box.clickedButton() is btn:
            self._open_log()

    def _copy_path(self) -> None:
        QApplication.clipboard().setText(self.path_edit.text().strip())
        self.copy_btn.setText("¡Copiada!")
