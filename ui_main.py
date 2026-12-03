"""
ui_main.py - Interfaz gráfica principal de la aplicación de gestión de equipos biométricos.

Utiliza PyQt6 con un tema oscuro moderno, consultas asíncronas mediante QThread,
y exportación a CSV/Excel mediante pandas.
"""

from __future__ import annotations

import csv
import os
import sys
from datetime import datetime
from typing import Optional

import pandas as pd
from PyQt6.QtCore import (
    QObject,
    QThread,
    QTimer,
    pyqtSignal as Signal,
    pyqtSlot as Slot,
    Qt,
)
from PyQt6.QtGui import QClipboard, QKeySequence, QShortcut, QAction
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from database import BiometricDatabase, DatabaseError


# --------------------------------------------------------------------------- #
# Constantes de UI
# --------------------------------------------------------------------------- #
APP_TITLE = "Gestión de Equipos Biométricos"
COLUMN_HEADERS = [
    "ID Equipo",
    "Serial Etiqueta",
    "IMEI",
    "Marca",
    "Modelo",
    "Código Lote",
    "Descripción Lote",
    "Fecha Ingreso",
    "Fecha Registro",
]

DARK_STYLESHEET = """
QMainWindow {
    background-color: #1e1e2e;
    color: #cdd6f4;
}
QWidget {
    background-color: #1e1e2e;
    color: #cdd6f4;
    font-family: 'Segoe UI', 'Roboto', sans-serif;
    font-size: 10pt;
}
QGroupBox {
    border: 1px solid #45475a;
    border-radius: 8px;
    margin-top: 12px;
    padding-top: 8px;
    font-weight: bold;
    color: #89b4fa;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
}
QLineEdit, QPlainTextEdit, QComboBox {
    background-color: #313244;
    border: 1px solid #45475a;
    border-radius: 6px;
    padding: 6px 8px;
    color: #cdd6f4;
    selection-background-color: #89b4fa;
    selection-color: #1e1e2e;
}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {
    border: 1px solid #89b4fa;
}
QPushButton {
    background-color: #89b4fa;
    color: #1e1e2e;
    border: none;
    border-radius: 6px;
    padding: 8px 16px;
    font-weight: bold;
    min-width: 100px;
}
QPushButton:hover {
    background-color: #b4befe;
}
QPushButton:pressed {
    background-color: #74c7ec;
}
QPushButton:disabled {
    background-color: #45475a;
    color: #6c7086;
}
QTableWidget {
    background-color: #313244;
    border: 1px solid #45475a;
    border-radius: 6px;
    gridline-color: #45475a;
    color: #cdd6f4;
    selection-background-color: #89b4fa;
    selection-color: #1e1e2e;
}
QTableWidget::item {
    padding: 6px 8px;
    border-bottom: 1px solid #45475a;
}
QTableWidget::item:selected {
    background-color: #89b4fa;
    color: #1e1e2e;
}
QHeaderView::section {
    background-color: #45475a;
    color: #cdd6f4;
    padding: 6px 8px;
    border: none;
    border-right: 1px solid #313244;
    font-weight: bold;
}
QStatusBar {
    background-color: #1e1e2e;
    color: #a6adc8;
    border-top: 1px solid #45475a;
}
QFrame#connectionIndicator {
    border-radius: 10px;
    min-width: 20px;
    max-width: 20px;
    min-height: 20px;
    max-height: 20px;
}
QFrame#connectionIndicator.connected {
    background-color: #a6e3a1;
    border: 1px solid #a6e3a1;
}
QFrame#connectionIndicator.disconnected {
    background-color: #f38ba8;
    border: 1px solid #f38ba8;
}
"""


# --------------------------------------------------------------------------- #
# Worker thread para consultas asíncronas
# --------------------------------------------------------------------------- #
class SearchWorker(QObject):
    """
    Worker que ejecuta la consulta de búsqueda en un hilo secundario.

    Emite señales para reportar progreso, resultados y errores sin bloquear la UI.
    """

    # Señales
    started = Signal()
    finished = Signal()
    progress = Signal(int, int)  # actual, total
    results_ready = Signal(list)  # lista de diccionarios
    not_found_ready = Signal(dict)  # {'seriales': [...], 'imeis': [...]}
    error_occurred = Signal(str)

    def __init__(
        self,
        database: BiometricDatabase,
        seriales: list[str],
        imeis: list[str],
        search_mode: str,
    ) -> None:
        super().__init__()
        self._database = database
        self._seriales = seriales
        self._imeis = imeis
        self._search_mode = search_mode
        self._is_cancelled = False

    def cancel(self) -> None:
        self._is_cancelled = True

    @Slot()
    def run(self) -> None:
        """Ejecuta la búsqueda en segundo plano."""
        self.started.emit()

        try:
            total = len(self._seriales) + len(self._imeis)
            self.progress.emit(0, total)

            # Ejecutar consulta principal
            results = self._database.search_equipos(
                self._seriales, self._imeis, self._search_mode
            )
            self.progress.emit(total, total)
            self.results_ready.emit(results)

            # Calcular no encontrados
            not_found = self._database.get_not_found(
                self._seriales, self._imeis, self._search_mode
            )
            self.not_found_ready.emit(not_found)

        except DatabaseError as exc:
            self.error_occurred.emit(str(exc))
        except Exception as exc:  # pragma: no cover - safety net
            self.error_occurred.emit(f"Error inesperado: {exc}")
        finally:
            self.finished.emit()


# --------------------------------------------------------------------------- #
# Ventana principal
# --------------------------------------------------------------------------- #
class BiometricEquipmentApp(QMainWindow):
    """Ventana principal de la aplicación."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.resize(1400, 900)

        # Instancia de base de datos
        self.db = BiometricDatabase()

        # Referencias al hilo de búsqueda
        self._search_thread: Optional[QThread] = None
        self._search_worker: Optional[SearchWorker] = None

        # Datos de búsqueda
        self._last_search_seriales: list[str] = []
        self._last_search_imeis: list[str] = []
        self._last_search_mode: str = "automatico"

        self._setup_ui()
        self._apply_styles()
        self._load_saved_config()
        self._setup_shortcuts()

    # ------------------------------------------------------------------ #
    # Construcción de la interfaz
    # ------------------------------------------------------------------ #
    def _setup_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)

        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(12)

        # --- Panel de conexión (colapsable) ---
        self._conn_group = QGroupBox("Configuración de Conexión PostgreSQL")
        self._conn_group.setCheckable(True)
        self._conn_group.setChecked(False)
        self._conn_group.toggled.connect(self._on_connection_toggled)

        conn_layout = QGridLayout()
        conn_layout.setContentsMargins(12, 20, 12, 12)
        conn_layout.setSpacing(8)

        self.lbl_host = QLabel("Host:")
        self.txt_host = QLineEdit("localhost")
        self.txt_host.setPlaceholderText("localhost")

        self.lbl_port = QLabel("Puerto:")
        self.txt_port = QLineEdit("5432")
        self.txt_port.setPlaceholderText("5432")
        self.txt_port.setFixedWidth(80)

        self.lbl_db = QLabel("Base de Datos:")
        self.txt_database = QLineEdit()
        self.txt_database.setPlaceholderText("gestion_taller")

        self.lbl_user = QLabel("Usuario:")
        self.txt_user = QLineEdit("postgres")
        self.txt_user.setPlaceholderText("postgres")

        self.lbl_pass = QLabel("Contraseña:")
        self.txt_password = QLineEdit()
        self.txt_password.setEchoMode(QLineEdit.EchoMode.Password)
        self.txt_password.setPlaceholderText("••••••••")

        self.btn_test_conn = QPushButton("Probar / Guardar Conexión")
        self.btn_test_conn.clicked.connect(self._on_test_connection)

        self.lbl_conn_status = QLabel("Desconectado")
        self.lbl_conn_status.setStyleSheet("color: #f38ba8; font-weight: bold;")

        self.indicator = QFrame()
        self.indicator.setObjectName("connectionIndicator")
        self.indicator.setProperty("class", "disconnected")

        # Fila 0: Host, Puerto
        conn_layout.addWidget(self.lbl_host, 0, 0)
        conn_layout.addWidget(self.txt_host, 0, 1)
        conn_layout.addWidget(self.lbl_port, 0, 2)
        conn_layout.addWidget(self.txt_port, 0, 3)

        # Fila 1: Base de datos, Usuario
        conn_layout.addWidget(self.lbl_db, 1, 0)
        conn_layout.addWidget(self.txt_database, 1, 1)
        conn_layout.addWidget(self.lbl_user, 1, 2)
        conn_layout.addWidget(self.txt_user, 1, 3)

        # Fila 2: Contraseña, botón, indicador
        conn_layout.addWidget(self.lbl_pass, 2, 0)
        conn_layout.addWidget(self.txt_password, 2, 1)
        conn_layout.addWidget(self.btn_test_conn, 2, 2)

        status_h = QHBoxLayout()
        status_h.addWidget(self.indicator)
        status_h.addWidget(self.lbl_conn_status)
        status_h.addStretch()
        conn_layout.addLayout(status_h, 2, 3)

        self._conn_group.setLayout(conn_layout)
        main_layout.addWidget(self._conn_group)

        # --- Área de búsqueda ---
        search_group = QGroupBox("Búsqueda de Equipos")
        search_group.setFlat(False)
        search_layout = QVBoxLayout()
        search_layout.setContentsMargins(12, 20, 12, 12)
        search_layout.setSpacing(10)

        # Texto de entrada multilínea (visible y editable)
        self.txt_search = QPlainTextEdit()
        self.txt_search.setPlaceholderText(
            "Pegue aquí uno o más Seriales y/o IMEIs...\n"
            "Separados por saltos de línea, comas, espacios o punto y coma.\n"
            "Ejemplo:\nSN123456\nIMEI987654321\nSN123457, IMEI987654322"
        )
        self.txt_search.setMinimumHeight(220)
        self.txt_search.setMaximumHeight(320)
        self.txt_search.setReadOnly(False)
        self.txt_search.setEnabled(True)
        self.txt_search.setUndoRedoEnabled(True)
        search_layout.addWidget(self.txt_search, stretch=1)

        # Establecer foco inicial en el campo de búsqueda
        QTimer.singleShot(100, self.txt_search.setFocus)

        # Fila de controles: modo de búsqueda, carga archivo, botones
        controls_row = QHBoxLayout()
        controls_row.setSpacing(10)

        self.lbl_mode = QLabel("Modo de búsqueda:")
        self.cmb_mode = QComboBox()
        self.cmb_mode.addItems(["Automático (Serial o IMEI)", "Solo por Serial", "Solo por IMEI"])
        self.cmb_mode.setFixedWidth(220)

        self.btn_load_file = QPushButton("Cargar archivo (.txt/.csv)")
        self.btn_load_file.clicked.connect(self._on_load_file)

        self.btn_paste_search = QPushButton("Pegar y Buscar")
        self.btn_paste_search.setToolTip("Pegar desde el portapapeles y buscar (Ctrl+V)")
        self.btn_paste_search.clicked.connect(self._on_paste_and_search)

        self.btn_search = QPushButton("Buscar Equipos")
        self.btn_search.setProperty("primary", True)
        self.btn_search.clicked.connect(self._on_search)

        self.btn_clear = QPushButton("Limpiar")
        self.btn_clear.clicked.connect(self._on_clear)

        controls_row.addWidget(self.lbl_mode)
        controls_row.addWidget(self.cmb_mode)
        controls_row.addStretch()
        controls_row.addWidget(self.btn_load_file)
        controls_row.addWidget(self.btn_paste_search)
        controls_row.addWidget(self.btn_search)
        controls_row.addWidget(self.btn_clear)

        search_layout.addLayout(controls_row)
        main_layout.addWidget(search_group)

        # --- Splitter: Tabla y panel inferior ---
        splitter = QSplitter(Qt.Orientation.Vertical)

        # Tabla de resultados
        self.table = QTableWidget()
        self.table.setColumnCount(len(COLUMN_HEADERS))
        self.table.setHorizontalHeaderLabels(COLUMN_HEADERS)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._on_table_context_menu)

        splitter.addWidget(self.table)

        # Panel de métricas / resumen
        metrics_group = QGroupBox("Resumen de Búsqueda")
        metrics_layout = QHBoxLayout()
        metrics_layout.setContentsMargins(12, 20, 12, 12)

        self.lbl_total_searched = QLabel("Total buscados: 0")
        self.lbl_total_found = QLabel("Total encontrados: 0")
        self.lbl_not_found = QLabel("No encontrados: 0")

        for lbl in (self.lbl_total_searched, self.lbl_total_found, self.lbl_not_found):
            lbl.setStyleSheet("font-size: 11pt; font-weight: bold; padding: 4px 12px;")
            metrics_layout.addWidget(lbl)

        metrics_layout.addStretch()

        self.btn_view_not_found = QPushButton("Ver No Encontrados")
        self.btn_view_not_found.clicked.connect(self._on_view_not_found)
        self.btn_view_not_found.setEnabled(False)

        self.btn_export = QPushButton("Exportar a CSV/Excel")
        self.btn_export.clicked.connect(self._on_export)
        self.btn_export.setEnabled(False)

        metrics_layout.addWidget(self.btn_view_not_found)
        metrics_layout.addWidget(self.btn_export)

        metrics_group.setLayout(metrics_layout)
        splitter.addWidget(metrics_group)

        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 1)

        main_layout.addWidget(splitter, stretch=1)

        # Barra de estado
        self.statusBar().showMessage("Listo. Configure la conexión y busque equipos.")

    def _apply_styles(self) -> None:
        self.setStyleSheet(DARK_STYLESHEET)

    def _load_saved_config(self) -> None:
        """Carga la configuración guardada en los campos de conexión."""
        cfg = self.db.config
        self.txt_host.setText(str(cfg.get("host", "localhost")))
        self.txt_port.setText(str(cfg.get("port", 5432)))
        self.txt_database.setText(str(cfg.get("database", "")))
        self.txt_user.setText(str(cfg.get("user", "postgres")))
        self.txt_password.setText(str(cfg.get("password", "")))

        if cfg.get("saved"):
            self._conn_group.setChecked(True)
            self._update_connection_indicator(True, "Conectado (configuración guardada)")

    def _setup_shortcuts(self) -> None:
        """Configura atajos de teclado."""
        # Ctrl+Enter para buscar
        search_shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        search_shortcut.activated.connect(self._on_search)

        # Ctrl+V para pegar desde el portapapeles y buscar
        paste_shortcut = QShortcut(QKeySequence("Ctrl+V"), self)
        paste_shortcut.activated.connect(self._on_paste_and_search)

        # Ctrl+C para copiar celda seleccionada
        copy_shortcut = QShortcut(QKeySequence("Ctrl+C"), self)
        copy_shortcut.activated.connect(self._copy_selected_cell)

        # Escape para limpiar
        clear_shortcut = QShortcut(QKeySequence("Escape"), self)
        clear_shortcut.activated.connect(self._on_clear)

    # ------------------------------------------------------------------ #
    # Manejo de cierre de ventana
    # ------------------------------------------------------------------ #
    def closeEvent(self, event) -> None:
        """Maneja el cierre de la ventana asegurando que los hilos terminen."""
        if self._search_thread is not None and self._search_thread.isRunning():
            # Detener el worker y esperar a que el hilo termine
            if self._search_worker is not None:
                self._search_worker.cancel()
            self._search_thread.quit()
            if not self._search_thread.wait(3000):  # Esperar hasta 3 segundos
                self._search_thread.terminate()
                self._search_thread.wait(1000)

        # Desconectar base de datos si está conectada
        if self.db.is_connected:
            self.db.disconnect()

        event.accept()

    # ------------------------------------------------------------------ #
    # Manejo de conexión
    # ------------------------------------------------------------------ #
    def _on_connection_toggled(self, checked: bool) -> None:
        """Expande/colapsa el panel de conexión."""
        pass

    def _on_test_connection(self) -> None:
        """Prueba y guarda la conexión a PostgreSQL."""
        host = self.txt_host.text().strip() or "localhost"
        port_text = self.txt_port.text().strip() or "5432"
        database = self.txt_database.text().strip()
        user = self.txt_user.text().strip() or "postgres"
        password = self.txt_password.text()

        try:
            port = int(port_text)
        except ValueError:
            QMessageBox.warning(self, "Puerto inválido", "El puerto debe ser un número entero.")
            return

        if not database:
            QMessageBox.warning(self, "Base de datos requerida", "Ingrese el nombre de la base de datos.")
            return

        # Guardar configuración
        self.db.save_config(host, port, database, user, password)

        # Probar conexión
        self.btn_test_conn.setEnabled(False)
        self.btn_test_conn.setText("Probando...")

        ok, msg = self.db.test_connection()

        self.btn_test_conn.setEnabled(True)
        self.btn_test_conn.setText("Probar / Guardar Conexión")

        if ok:
            self._update_connection_indicator(True, msg)
            QMessageBox.information(self, "Conexión exitosa", msg)
        else:
            self._update_connection_indicator(False, msg)
            QMessageBox.critical(self, "Error de conexión", msg)

    def _update_connection_indicator(self, connected: bool, message: str) -> None:
        """Actualiza el indicador visual de estado de conexión."""
        self.lbl_conn_status.setText(message)
        if connected:
            self.lbl_conn_status.setStyleSheet("color: #a6e3a1; font-weight: bold;")
            self.indicator.setProperty("class", "connected")
        else:
            self.lbl_conn_status.setStyleSheet("color: #f38ba8; font-weight: bold;")
            self.indicator.setProperty("class", "disconnected")
        self.indicator.style().unpolish(self.indicator)
        self.indicator.style().polish(self.indicator)
        self.indicator.update()

    # ------------------------------------------------------------------ #
    # Acciones de búsqueda
    # ------------------------------------------------------------------ #
    def _on_load_file(self) -> None:
        """Carga una lista de seriales/IMEIs desde un archivo .txt o .csv."""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Cargar lista de Seriales/IMEIs",
            "",
            "Archivos de texto (*.txt *.csv);;Todos los archivos (*)",
        )
        if not file_path:
            return

        try:
            with open(file_path, "r", encoding="utf-8") as f:
                content = f.read()
            self.txt_search.setPlainText(content)
            self.statusBar().showMessage(f"Archivo cargado: {os.path.basename(file_path)}", 5000)
        except Exception as exc:
            QMessageBox.critical(self, "Error al leer archivo", f"No se pudo leer el archivo:\n{exc}")

    def _parse_search_input(self) -> tuple[list[str], list[str], str]:
        """Parsea el texto de búsqueda y devuelve (seriales, imeis, modo)."""
        raw = self.txt_search.toPlainText()
        all_values = BiometricDatabase._parse_input_list(raw)

        mode_text = self.cmb_mode.currentText()
        if mode_text == "Solo por Serial":
            search_mode = "solo_serial"
        elif mode_text == "Solo por IMEI":
            search_mode = "solo_imei"
        else:
            search_mode = "automatico"

        if search_mode == "automatico":
            seriales = all_values
            imeis = all_values
        elif search_mode == "solo_serial":
            seriales = all_values
            imeis = []
        else:
            seriales = []
            imeis = all_values

        return seriales, imeis, search_mode

    def _on_search(self) -> None:
        """Inicia la búsqueda de equipos."""
        if not self.db.is_connected:
            QMessageBox.warning(
                self,
                "Sin conexión",
                "Primero debe configurar y probar la conexión a la base de datos.",
            )
            return

        seriales, imeis, search_mode = self._parse_search_input()

        if not seriales and not imeis:
            QMessageBox.warning(self, "Sin datos", "Ingrese al menos un Serial o IMEI para buscar.")
            return

        self._last_search_seriales = seriales
        self._last_search_imeis = imeis
        self._last_search_mode = search_mode

        self.btn_search.setEnabled(False)
        self.btn_search.setText("Buscando...")
        self.btn_export.setEnabled(False)
        self.btn_view_not_found.setEnabled(False)
        self.table.setRowCount(0)

        self.lbl_total_searched.setText("Total buscados: 0")
        self.lbl_total_found.setText("Total encontrados: 0")
        self.lbl_not_found.setText("No encontrados: 0")

        self._search_thread = QThread()
        self._search_worker = SearchWorker(self.db, seriales, imeis, search_mode)
        self._search_worker.moveToThread(self._search_thread)

        self._search_thread.started.connect(self._search_worker.run)
        self._search_worker.results_ready.connect(self._on_results_ready)
        self._search_worker.not_found_ready.connect(self._on_not_found_ready)
        self._search_worker.error_occurred.connect(self._on_search_error)
        self._search_worker.finished.connect(self._on_search_finished)
        self._search_worker.finished.connect(self._search_thread.quit)
        self._search_worker.finished.connect(self._search_worker.deleteLater)
        self._search_thread.finished.connect(self._search_thread.deleteLater)
        # Esperar a que el hilo termine antes de destruirlo
        self._search_thread.finished.connect(self._search_thread.wait)

        self._search_thread.start()

    def _on_results_ready(self, results: list[dict]) -> None:
        """Muestra los resultados en la tabla."""
        self.table.setRowCount(len(results))

        for row_idx, row_data in enumerate(results):
            for col_idx, col_name in enumerate(BiometricDatabase.RESULT_COLUMNS):
                value = row_data.get(col_name, "")
                item = QTableWidgetItem(str(value))
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(row_idx, col_idx, item)

        total_found = len(results)
        total_searched = len(self._last_search_seriales) + len(self._last_search_imeis)

        self.lbl_total_searched.setText(f"Total buscados: {total_searched}")
        self.lbl_total_found.setText(f"Total encontrados: {total_found}")
        self.lbl_not_found.setText(f"No encontrados: {total_searched - total_found}")

        self.btn_export.setEnabled(total_found > 0)
        self.statusBar().showMessage(
            f"Búsqueda completada: {total_found} de {total_searched} encontrados.", 5000
        )

    def _on_not_found_ready(self, not_found: dict) -> None:
        """Guarda la información de no encontrados y activa el botón correspondiente."""
        self._last_not_found = not_found
        total_not_found = len(not_found.get("seriales", [])) + len(not_found.get("imeis", []))
        self.btn_view_not_found.setEnabled(total_not_found > 0)

    def _on_search_error(self, error_msg: str) -> None:
        """Maneja errores durante la búsqueda."""
        QMessageBox.critical(self, "Error en la búsqueda", error_msg)
        self.statusBar().showMessage("Error en la búsqueda.", 5000)

    def _on_search_finished(self) -> None:
        """Finaliza la búsqueda y re-habilita controles."""
        self.btn_search.setEnabled(True)
        self.btn_search.setText("Buscar Equipos")
        self._search_thread = None
        self._search_worker = None

    def _on_clear(self) -> None:
        """Limpia la búsqueda y la tabla."""
        self.txt_search.clear()
        self.table.setRowCount(0)
        self.lbl_total_searched.setText("Total buscados: 0")
        self.lbl_total_found.setText("Total encontrados: 0")
        self.lbl_not_found.setText("No encontrados: 0")
        self.btn_export.setEnabled(False)
        self.btn_view_not_found.setEnabled(False)
        self.statusBar().showMessage("Listo.", 3000)

    def _on_paste_and_search(self) -> None:
        """Pega el contenido del portapapeles en el campo de búsqueda y ejecuta la consulta."""
        clipboard = QApplication.clipboard()
        text = clipboard.text()

        if not text or not text.strip():
            QMessageBox.information(
                self,
                "Portapapeles vacío",
                "No hay texto en el portapapeles para pegar.",
            )
            return

        # Pegar el texto en el campo de búsqueda
        self.txt_search.setPlainText(text)
        self.statusBar().showMessage(
            f"Texto pegado desde el portapapeles ({len(text.splitlines())} línea(s)).", 3000
        )

        # Ejecutar búsqueda automáticamente
        self._on_search()

    def _copy_selected_cell(self) -> None:
        """Copia el contenido de la celda seleccionada al portapapeles."""
        selection = self.table.selectedItems()
        if not selection:
            return
        clipboard = QApplication.clipboard()
        texts = [item.text() for item in selection]
        clipboard.setText("\n".join(texts))
        self.statusBar().showMessage(f"{len(texts)} celda(s) copiada(s) al portapapeles.", 3000)

    def _on_table_context_menu(self, position) -> None:
        """Menú contextual de la tabla con opciones Copiar y Pegar."""
        from PyQt6.QtWidgets import QMenu

        menu = QMenu(self)

        # Ver si hay selección en la tabla
        has_selection = bool(self.table.selectedItems())

        # Opción Pegar (siempre disponible para cargar desde portapapeles)
        paste_action = menu.addAction("Pegar desde portapapeles y Buscar")
        paste_action.setToolTip("Pega el contenido del portapapeles y ejecuta la búsqueda")

        if has_selection:
            # Si hay selección, agregar separador y opción Copiar
            menu.addSeparator()
            copy_action = menu.addAction("Copiar celda(s) seleccionada(s)")
            copy_action.setToolTip("Copia el contenido de las celdas seleccionadas al portapapeles")

        action = menu.exec(self.table.viewport().mapToGlobal(position))

        if action == paste_action:
            self._on_paste_and_search()
        elif has_selection and action == copy_action:
            self._copy_selected_cell()

    def _on_view_not_found(self) -> None:
        """Muestra un diálogo con los seriales/IMEIs no encontrados."""
        not_found = getattr(self, "_last_not_found", {"seriales": [], "imeis": []})
        seriales = not_found.get("seriales", [])
        imeis = not_found.get("imeis", [])

        if not seriales and not imeis:
            QMessageBox.information(self, "No encontrados", "No hay elementos no encontrados.")
            return

        lines = []
        if seriales:
            lines.append("=== Seriales no encontrados ===")
            lines.extend(seriales)
        if imeis:
            lines.append("=== IMEIs no encontrados ===")
            lines.extend(imeis)

        text = "\n".join(lines)

        dialog = QMessageBox(self)
        dialog.setWindowTitle("Elementos No Encontrados")
        dialog.setText(
            f"Se encontraron {len(seriales) + len(imeis)} elemento(s) no registrado(s) en la base de datos."
        )
        dialog.setDetailedText(text)
        dialog.setStandardButtons(QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Save)
        dialog.button(QMessageBox.StandardButton.Save).setText("Copiar al portapapeles")

        if dialog.exec() == QMessageBox.StandardButton.Save:
            QApplication.clipboard().setText(text)
            self.statusBar().showMessage("No encontrados copiados al portapapeles.", 3000)

    def _on_export(self) -> None:
        """Exporta los resultados de la tabla a CSV o Excel."""
        if self.table.rowCount() == 0:
            QMessageBox.warning(self, "Sin datos", "No hay resultados para exportar.")
            return

        file_path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Exportar resultados",
            "",
            "Excel (*.xlsx);;CSV (*.csv);;Todos los archivos (*)",
        )
        if not file_path:
            return

        data = []
        for row in range(self.table.rowCount()):
            row_data = {}
            for col, header in enumerate(COLUMN_HEADERS):
                item = self.table.item(row, col)
                row_data[header] = item.text() if item else ""
            data.append(row_data)

        df = pd.DataFrame(data)

        try:
            if selected_filter == "CSV (*.csv)" or file_path.lower().endswith(".csv"):
                df.to_csv(file_path, index=False, encoding="utf-8-sig")
            else:
                if not file_path.lower().endswith(".xlsx"):
                    file_path += ".xlsx"
                df.to_excel(file_path, index=False, engine="openpyxl")
            QMessageBox.information(self, "Exportación exitosa", f"Datos exportados a:\n{file_path}")
            self.statusBar().showMessage(f"Exportado a {os.path.basename(file_path)}", 5000)
        except Exception as exc:
            QMessageBox.critical(self, "Error al exportar", f"No se pudo exportar:\n{exc}")


def main() -> None:
    """Punto de entrada de la aplicación."""
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    window = BiometricEquipmentApp()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
