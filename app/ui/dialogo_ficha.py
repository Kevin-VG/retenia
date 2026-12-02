"""Vista previa de la ficha del estudiante y exportación a PDF (individual y masiva)."""
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel, QMessageBox,
    QPlainTextEdit, QProgressDialog, QPushButton, QTextBrowser, QVBoxLayout,
)

from app.services import preferencias
from app.services.reporte import exportar_fichas_carpeta, exportar_pdf, ficha_html, nombre_archivo_ficha


def guardar_pdf_interactivo(parent, html: str, estudiante_id: str, fecha: str | None = None) -> Path | None:
    """Pide la ruta, exporta y ofrece abrir el PDF. Devuelve la ruta o None si se cancela."""
    sugerido = str(Path.home() / "Documents" / nombre_archivo_ficha(estudiante_id, fecha))
    ruta, _ = QFileDialog.getSaveFileName(parent, "Exportar ficha PDF", sugerido, "PDF (*.pdf)")
    if not ruta:
        return None
    if not ruta.lower().endswith(".pdf"):
        ruta += ".pdf"
    try:
        exportar_pdf(html, Path(ruta))
    except OSError as e:
        QMessageBox.critical(parent, "No se pudo exportar", f"No se pudo escribir el PDF:\n{e}")
        return None
    respuesta = QMessageBox.information(
        parent, "Ficha exportada", f"Ficha guardada en:\n{ruta}\n\n¿Abrir el PDF ahora?",
        QMessageBox.StandardButton.Open | QMessageBox.StandardButton.Close,
    )
    if respuesta == QMessageBox.StandardButton.Open:
        QDesktopServices.openUrl(QUrl.fromLocalFile(ruta))
    return Path(ruta)


def exportar_fichas_interactivo(parent, servicio, elementos: list[dict],
                                titulo: str = "Descargar fichas PDF") -> list[Path]:
    """Exporta 1 o varias fichas PDF.

    - Con 1 estudiante: abre el diálogo de guardado directo para un PDF.
    - Con 2 o más: pide una carpeta destino y genera un PDF por estudiante con barra de progreso.
    """
    if not elementos:
        QMessageBox.information(parent, "Sin estudiantes", "No hay fichas para descargar.")
        return []

    prefs = preferencias.cargar()
    if len(elementos) == 1:
        elem = elementos[0]
        resultado = elem.get("resultado")
        if resultado is None:
            umbral = elem.get("umbral")
            if elem.get("origen") == "individual" and elem.get("entradas"):
                resultado = servicio.evaluar(elem["entradas"], umbral=umbral)
            else:
                resultado = servicio.explicar(elem["perfil"], umbral=umbral)
        html = ficha_html(
            resultado, servicio.medianas,
            estudiante_id=str(elem.get("estudiante_id") or ""),
            nombre=str(elem.get("nombre") or ""),
            fecha=elem.get("fecha"),
            notas=str(elem.get("notas") or ""),
            **prefs,
        )
        ruta = guardar_pdf_interactivo(parent, html, str(elem.get("estudiante_id") or ""), elem.get("fecha"))
        return [ruta] if ruta else []

    carpeta = QFileDialog.getExistingDirectory(
        parent, f"{titulo} — elegir carpeta ({len(elementos):,} fichas)", str(Path.home() / "Documents"),
    )
    if not carpeta:
        return []

    progreso = QProgressDialog("Generando fichas PDF…", "Cancelar", 0, len(elementos), parent)
    progreso.setWindowTitle(titulo)
    progreso.setWindowModality(Qt.WindowModality.WindowModal)
    progreso.setMinimumDuration(0)
    progreso.setValue(0)

    def _progresar(hechas: int, total: int, est_id: str) -> bool:
        if progreso.wasCanceled():
            return False
        progreso.setValue(hechas)
        if hechas < total:
            etiqueta = f" ({est_id})" if est_id else ""
            progreso.setLabelText(f"Generando ficha {hechas + 1:,} de {total:,}{etiqueta}…")
        QApplication.processEvents()
        return not progreso.wasCanceled()

    try:
        rutas_generadas = exportar_fichas_carpeta(
            elementos, Path(carpeta), servicio, prefs, al_progresar=_progresar,
        )
    except OSError as e:
        progreso.close()
        QMessageBox.critical(parent, "No se pudieron exportar las fichas",
                             f"Error al escribir los archivos PDF:\n{e}")
        return []
    finally:
        progreso.close()

    if not rutas_generadas:
        return []

    cancelado = len(rutas_generadas) < len(elementos)
    resumen = (
        f"Se canceló la descarga. Se guardaron {len(rutas_generadas):,} de {len(elementos):,} fichas PDF en:\n{carpeta}"
        if cancelado else
        f"Se guardaron {len(rutas_generadas):,} fichas PDF en:\n{carpeta}"
    )
    respuesta = QMessageBox.information(
        parent, "Fichas descargadas", f"{resumen}\n\n¿Abrir la carpeta ahora?",
        QMessageBox.StandardButton.Open | QMessageBox.StandardButton.Close,
    )
    if respuesta == QMessageBox.StandardButton.Open:
        QDesktopServices.openUrl(QUrl.fromLocalFile(carpeta))
    return rutas_generadas


class DialogoFicha(QDialog):
    """Muestra la ficha; permite editar notas (si viene del historial) y exportar a PDF."""

    def __init__(self, parent, servicio, resultado, *, estudiante_id="", nombre="", fecha=None,
                 notas="", historial=None, registro_id=None):
        super().__init__(parent)
        self.setWindowTitle(f"Ficha del estudiante {estudiante_id or ''}".strip())
        self.preferencias = preferencias.cargar()
        self.resize(820, 900)
        self.servicio = servicio
        self.resultado = resultado
        self.meta = {"estudiante_id": estudiante_id, "nombre": nombre, "fecha": fecha}
        self.historial = historial
        self.registro_id = registro_id

        self.vista = QTextBrowser()
        self.vista.setOpenExternalLinks(False)

        self.notas = QPlainTextEdit(notas)
        self.notas.setPlaceholderText("Notas de seguimiento (se incluyen en la ficha)")
        self.notas.setMaximumHeight(80)
        # Redibujar la vista previa al dejar de escribir, no en cada tecla
        self._temporizador = QTimer(self, singleShot=True, interval=300)
        self._temporizador.timeout.connect(self._refrescar)
        self.notas.textChanged.connect(self._temporizador.start)

        btn_pdf = QPushButton("Exportar PDF…")
        btn_pdf.setObjectName("primario")
        btn_pdf.clicked.connect(self._exportar)
        botones = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        botones.rejected.connect(self.reject)
        if historial is not None and registro_id is not None:
            btn_notas = QPushButton("Guardar notas")
            btn_notas.clicked.connect(self._guardar_notas)
            botones.addButton(btn_notas, QDialogButtonBox.ButtonRole.ActionRole)

        pie = QHBoxLayout()
        pie.addWidget(btn_pdf)
        pie.addStretch()
        pie.addWidget(botones)

        lay = QVBoxLayout(self)
        lay.addWidget(self.vista, 1)
        lay.addWidget(QLabel("Notas:"))
        lay.addWidget(self.notas)
        lay.addLayout(pie)
        self._refrescar()

    def _html(self) -> str:
        return ficha_html(
            self.resultado, self.servicio.medianas, notas=self.notas.toPlainText(),
            **self.meta, **self.preferencias,
        )

    def _refrescar(self) -> None:
        barra = self.vista.verticalScrollBar().value()
        self.vista.setHtml(self._html())
        self.vista.verticalScrollBar().setValue(barra)

    def _exportar(self) -> None:
        self._refrescar()
        guardar_pdf_interactivo(self, self._html(), self.meta["estudiante_id"], self.meta["fecha"])

    def _guardar_notas(self) -> None:
        self.historial.actualizar_notas(self.registro_id, self.notas.toPlainText())
        QMessageBox.information(self, "Notas guardadas", "Las notas se guardaron en el historial.")
