"""Historial de evaluaciones guardadas en este equipo, agrupado por escaneos y partes."""
from datetime import date, timedelta
from html import escape
from pathlib import Path

import pandas as pd
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton, QSplitter, QTableView, QVBoxLayout,
    QWidget,
)

from app.core.variables import ALL_FEATURE_COLS, CARRERAS, COL_CARRERA, ETIQUETAS
from app.services.plantilla import valor_plantilla
from app.services.reporte import fecha_legible
from app.ui.dialogo_ficha import DialogoFicha, exportar_fichas_interactivo
from app.ui.widgets import NOMBRE_ESTADO, FiltroTabla, ModeloTabla, porcentaje, semaforo_texto, titulo_seccion

COLUMNAS = ["id", "Escaneo", "Archivo", "Fecha", "ID estudiante", "Nombre", "Carrera", "Origen",
            "Prob. Deserción", "Semáforo", "Notas"]
ORIGEN = {"individual": "Individual", "lote": "Archivo"}
PERIODOS = (("Cualquier fecha", None), ("Hoy", 0), ("Últimos 7 días", 7), ("Últimos 30 días", 30),
            ("Últimos 12 meses", 365))


class VistaHistorial(QWidget):
    def __init__(self, servicio, historial, parent=None):
        super().__init__(parent)
        self.servicio = servicio
        self.historial = historial
        self._parte_actual: tuple[str, int | None] = ("todo", None)
        self._escaneos = []

        raiz = QVBoxLayout(self)
        raiz.setContentsMargins(28, 24, 28, 24)
        raiz.setSpacing(12)
        raiz.addWidget(titulo_seccion(
            "Historial",
            "Organizado por escaneos de archivo y evaluaciones individuales. Selecciona una parte a la "
            "izquierda o elige varias filas (Ctrl / Shift) para descargar sus fichas PDF.",
        ))

        divisor = QSplitter(Qt.Orientation.Horizontal)
        divisor.setChildrenCollapsible(False)
        divisor.addWidget(self._crear_panel_partes())
        divisor.addWidget(self._crear_panel_detalle())
        divisor.setStretchFactor(0, 0)
        divisor.setStretchFactor(1, 1)
        divisor.setSizes([300, 760])
        raiz.addWidget(divisor, 1)

        self.registros = []
        self.refrescar()

    # ------------------------------------------------------------------ paneles
    def _crear_panel_partes(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("tarjeta")
        panel.setMinimumWidth(250)
        panel.setMaximumWidth(360)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(8)

        cab = QLabel("Escaneos y partes")
        cab.setObjectName("tituloTarjeta")
        lay.addWidget(cab)

        self.lista_partes = QListWidget()
        self.lista_partes.setObjectName("listaPartes")
        self.lista_partes.setWordWrap(True)
        self.lista_partes.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.lista_partes.currentItemChanged.connect(self._parte_cambiada)
        lay.addWidget(self.lista_partes, 1)

        self.btn_eliminar_escaneo = QPushButton("Eliminar escaneo")
        self.btn_eliminar_escaneo.setObjectName("peligro")
        self.btn_eliminar_escaneo.setToolTip("Elimina el escaneo seleccionado y todas sus evaluaciones")
        self.btn_eliminar_escaneo.clicked.connect(self.eliminar_escaneo)
        self.btn_eliminar_escaneo.setEnabled(False)
        lay.addWidget(self.btn_eliminar_escaneo)
        return panel

    def _crear_panel_detalle(self) -> QWidget:
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(12, 0, 0, 0)
        lay.setSpacing(10)

        self.lbl_parte = QLabel()
        self.lbl_parte.setObjectName("resumenRevision")
        self.lbl_parte.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_parte.setWordWrap(True)
        lay.addWidget(self.lbl_parte)

        filtros = QHBoxLayout()
        self.buscar = QLineEdit()
        self.buscar.setPlaceholderText("Buscar por ID, nombre, archivo o notas…")
        self.buscar.setClearButtonEnabled(True)
        self.f_semaforo = QComboBox()
        for texto, valor in (("Todos los niveles", None), ("Riesgo alto", "Rojo"),
                             ("Riesgo moderado", "Amarillo"), ("Riesgo bajo", "Verde")):
            self.f_semaforo.addItem(texto, valor)
        self.f_origen = QComboBox()
        for texto, valor in (("Individual y archivo", None), ("Solo individual", "individual"),
                             ("Solo desde archivo", "lote")):
            self.f_origen.addItem(texto, valor)
        self.f_periodo = QComboBox()
        for texto, dias in PERIODOS:
            self.f_periodo.addItem(texto, dias)
        filtros.addWidget(self.buscar, 3)
        filtros.addWidget(self.f_periodo, 1)
        filtros.addWidget(self.f_semaforo, 1)
        filtros.addWidget(self.f_origen, 1)
        lay.addLayout(filtros)

        # Búsqueda en la base con un pequeño retardo para no consultar en cada tecla
        self._temporizador = QTimer(self, singleShot=True, interval=250)
        self._temporizador.timeout.connect(self._cargar_tabla)
        self.buscar.textChanged.connect(self._temporizador.start)
        for combo in (self.f_semaforo, self.f_origen, self.f_periodo):
            combo.currentIndexChanged.connect(self._cargar_tabla)

        self.modelo = ModeloTabla(
            encabezados={"Prob. Deserción": "Riesgo", "Semáforo": "Nivel de riesgo", "Origen": "Tipo"},
            formatos={"Prob. Deserción": porcentaje, "Semáforo": semaforo_texto, "Fecha": fecha_legible},
        )
        self.proxy = FiltroTabla([])
        self.proxy.setSourceModel(self.modelo)
        self.tabla = QTableView()
        self.tabla.setModel(self.proxy)
        self.tabla.setSortingEnabled(True)
        self.tabla.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tabla.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tabla.setAlternatingRowColors(True)
        self.tabla.verticalHeader().hide()
        self.tabla.horizontalHeader().setStretchLastSection(True)
        self.tabla.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.tabla.doubleClicked.connect(self.ver_ficha)
        lay.addWidget(self.tabla, 1)

        acciones = QHBoxLayout()
        ver = QPushButton("Ver ficha")
        ver.setObjectName("primario")
        ver.clicked.connect(self.ver_ficha)
        self.btn_fichas = QPushButton("Descargar fichas PDF ▾")
        self.btn_fichas.setToolTip("Descarga las fichas seleccionadas o todas las mostradas en una carpeta")
        self.menu_fichas = QMenu(self)
        self.act_fichas_sel = self.menu_fichas.addAction("Seleccionadas…", self.descargar_fichas_seleccionadas)
        self.act_fichas_todas = self.menu_fichas.addAction("Todas las mostradas…", self.descargar_fichas_todas)
        self.menu_fichas.aboutToShow.connect(self._actualizar_menu_fichas)
        self.btn_fichas.setMenu(self.menu_fichas)
        eliminar = QPushButton("Eliminar seleccionadas")
        eliminar.setObjectName("peligro")
        eliminar.setToolTip("También con la tecla Supr")
        eliminar.clicked.connect(self.eliminar)
        exportar = QPushButton("Exportar a Excel…")
        exportar.setToolTip("Exporta las evaluaciones que se muestran con los filtros actuales")
        exportar.clicked.connect(self.exportar)
        self.lbl_total = QLabel()
        self.lbl_total.setObjectName("leyenda")
        acciones.addWidget(ver)
        acciones.addWidget(self.btn_fichas)
        acciones.addWidget(eliminar)
        acciones.addSpacing(8)
        acciones.addWidget(self.lbl_total, 1)
        acciones.addWidget(exportar)
        lay.addLayout(acciones)
        return panel

    # ------------------------------------------------------------------ partes y filtros
    def _desde(self) -> str | None:
        dias = self.f_periodo.currentData()
        if dias is None:
            return None
        return (date.today() - timedelta(days=dias)).isoformat()

    def _poblar_partes(self) -> None:
        total = self.historial.contar()
        n_ind = self.historial.contar_individuales()
        self._escaneos = self.historial.listar_escaneos()

        self.lista_partes.blockSignals(True)
        self.lista_partes.clear()

        def agregar(texto: str, clave: tuple[str, int | None], ayuda: str = "") -> None:
            item = QListWidgetItem(texto)
            item.setData(Qt.ItemDataRole.UserRole, clave)
            if ayuda:
                item.setToolTip(ayuda)
            self.lista_partes.addItem(item)

        agregar(f"Todas las evaluaciones\n{total:,} en total", ("todo", None))
        if n_ind:
            agregar(f"Evaluaciones individuales\n{n_ind:,} estudiante(s)", ("individual", None))
        for e in self._escaneos:
            nombre = e.archivo or "Lote sin nombre de archivo"
            titulo = f"Escaneo #{e.id} · {nombre}"
            subtitulo = f"{fecha_legible(e.fecha)} · {e.total:,} est. ({e.rojos} alto · {e.amarillos} mod. · {e.verdes} bajo)"
            agregar(f"{titulo}\n{subtitulo}", ("escaneo", e.id), ayuda=f"{titulo}\n{subtitulo}")

        # Restaurar selección previa si todavía existe
        fila_sel = 0
        for i in range(self.lista_partes.count()):
            if self.lista_partes.item(i).data(Qt.ItemDataRole.UserRole) == self._parte_actual:
                fila_sel = i
                break
        else:
            self._parte_actual = ("todo", None)
        self.lista_partes.setCurrentRow(fila_sel)
        self.lista_partes.blockSignals(False)

    def _parte_cambiada(self, actual: QListWidgetItem | None, _anterior=None) -> None:
        if actual is None:
            return
        self._parte_actual = actual.data(Qt.ItemDataRole.UserRole)
        self._cargar_tabla()

    def seleccionar_escaneo(self, escaneo_id: int | None) -> None:
        """Selecciona un escaneo específico (o None para ver todas las evaluaciones)."""
        objetivo = ("todo", None) if escaneo_id is None else ("escaneo", int(escaneo_id))
        for i in range(self.lista_partes.count()):
            if self.lista_partes.item(i).data(Qt.ItemDataRole.UserRole) == objetivo:
                self.lista_partes.setCurrentRow(i)
                return

    def refrescar(self) -> None:
        self._poblar_partes()
        self._cargar_tabla()

    def _cargar_tabla(self) -> None:
        tipo_parte, escaneo_id = self._parte_actual
        es_escaneo = tipo_parte == "escaneo" and escaneo_id is not None
        self.btn_eliminar_escaneo.setEnabled(es_escaneo)
        self.f_origen.setVisible(tipo_parte == "todo")

        origen_filtro = self.f_origen.currentData() if tipo_parte == "todo" else (
            "individual" if tipo_parte == "individual" else "lote"
        )
        self.registros = self.historial.buscar(
            self.buscar.text(),
            self.f_semaforo.currentData(),
            origen_filtro,
            self._desde(),
            escaneo_id=escaneo_id if es_escaneo else None,
        )
        filas = [
            {
                "id": r.id,
                "Escaneo": f"#{r.escaneo_id}" if r.escaneo_id else "Individual",
                "Archivo": r.archivo or "—",
                "Fecha": r.fecha,
                "ID estudiante": r.estudiante_id,
                "Nombre": r.nombre,
                "Carrera": CARRERAS.get(int(r.perfil.get(COL_CARRERA, 0)), ""),
                "Origen": ORIGEN.get(r.origen, r.origen),
                "Prob. Deserción": r.probabilidad,
                "Semáforo": r.semaforo,
                "Notas": r.notas,
            }
            for r in self.registros
        ]
        self.modelo.set_df(pd.DataFrame(filas, columns=COLUMNAS))
        self.tabla.hideColumn(0)
        # En un escaneo concreto, el encabezado ya muestra el número de escaneo y el archivo
        self.tabla.setColumnHidden(1, tipo_parte != "todo")
        self.tabla.setColumnHidden(2, tipo_parte != "todo")
        self.tabla.setColumnHidden(7, tipo_parte != "todo")
        self.tabla.resizeColumnsToContents()

        self._actualizar_encabezado_parte(len(filas))

    def _actualizar_encabezado_parte(self, mostradas: int) -> None:
        tipo_parte, escaneo_id = self._parte_actual
        total = self.historial.contar()
        if tipo_parte == "escaneo" and escaneo_id is not None:
            esc = next((e for e in self._escaneos if e.id == escaneo_id), None)
            if esc:
                nombre = escape(esc.archivo or "Lote sin nombre de archivo")
                self.lbl_parte.setText(
                    f"<b>Escaneo #{esc.id}</b> · Archivo: <b>{nombre}</b> · "
                    f"{escape(fecha_legible(esc.fecha))} · {esc.total:,} estudiante(s)"
                )
                self.lbl_total.setText(f"Mostrando {mostradas:,} de {esc.total:,} en este escaneo")
                return
        if tipo_parte == "individual":
            n_ind = self.historial.contar_individuales()
            self.lbl_parte.setText(f"<b>Evaluaciones individuales</b> · {n_ind:,} estudiante(s)")
            self.lbl_total.setText(f"Mostrando {mostradas:,} de {n_ind:,} individuales")
            return

        n_esc = len(self._escaneos)
        self.lbl_parte.setText(
            f"<b>Todas las evaluaciones</b> · {n_esc:,} escaneo(s) guardado(s) · {total:,} evaluaciones en total"
        )
        if total == 0:
            self.lbl_total.setText("Aún no hay evaluaciones guardadas. Usa «Guardar en historial» al "
                                   "evaluar un estudiante o un archivo.")
        else:
            self.lbl_total.setText(f"Mostrando {mostradas:,} de {total:,} evaluaciones")

    # ------------------------------------------------------------------ selección y fichas
    def _ids_seleccionados(self) -> list[int]:
        if not self.tabla.selectionModel():
            return []
        return [
            int(self.modelo.df["id"].iat[self.proxy.mapToSource(i).row()])
            for i in self.tabla.selectionModel().selectedRows()
        ]

    def _ids_visibles(self) -> list[int]:
        return [
            int(self.modelo.df["id"].iat[self.proxy.mapToSource(self.proxy.index(r, 0)).row()])
            for r in range(self.proxy.rowCount())
        ]

    def _actualizar_menu_fichas(self) -> None:
        n_sel = len(self._ids_seleccionados())
        n_vis = self.proxy.rowCount()
        self.act_fichas_sel.setText(f"Fichas seleccionadas ({n_sel:,})…")
        self.act_fichas_sel.setEnabled(n_sel > 0)
        self.act_fichas_todas.setText(f"Todas las mostradas ({n_vis:,})…")
        self.act_fichas_todas.setEnabled(n_vis > 0)

    def _elementos_ficha(self, ids: list[int]) -> list[dict]:
        por_id = {r.id: r for r in self.registros}
        elementos = []
        for rid in ids:
            r = por_id.get(rid) or self.historial.obtener(rid)
            if r is None:
                continue
            elementos.append({
                "estudiante_id": r.estudiante_id,
                "nombre": r.nombre,
                "fecha": r.fecha,
                "notas": r.notas,
                "perfil": r.perfil,
                "entradas": r.entradas,
                "umbral": r.umbral,
                "origen": r.origen,
            })
        return elementos

    def descargar_fichas_seleccionadas(self) -> list[Path]:
        ids = self._ids_seleccionados()
        if not ids:
            QMessageBox.information(self, "Selecciona evaluaciones",
                                    "Selecciona una o más filas del historial (usa Ctrl o Shift).")
            return []
        return exportar_fichas_interactivo(
            self, self.servicio, self._elementos_ficha(ids), "Descargar fichas seleccionadas",
        )

    def descargar_fichas_todas(self) -> list[Path]:
        ids = self._ids_visibles()
        if not ids:
            QMessageBox.information(self, "Sin evaluaciones", "No hay evaluaciones mostradas para descargar.")
            return []
        return exportar_fichas_interactivo(
            self, self.servicio, self._elementos_ficha(ids), "Descargar fichas en masivo",
        )

    def ver_ficha(self, *_):
        ids = self._ids_seleccionados()
        if not ids:
            QMessageBox.information(self, "Selecciona una evaluación", "Selecciona una fila del historial.")
            return
        r = self.historial.obtener(ids[0])
        if r is None:
            return
        if r.origen == "individual":
            resultado = self.servicio.evaluar(r.entradas, umbral=r.umbral)
        else:
            resultado = self.servicio.explicar(r.perfil, umbral=r.umbral)
        DialogoFicha(
            self, self.servicio, resultado, estudiante_id=r.estudiante_id, nombre=r.nombre,
            fecha=r.fecha, notas=r.notas, historial=self.historial, registro_id=r.id,
        ).exec()
        self.refrescar()

    def eliminar(self) -> None:
        ids = self._ids_seleccionados()
        if not ids:
            return
        r = QMessageBox.warning(
            self, "Eliminar evaluaciones",
            f"Se eliminarán {len(ids)} evaluación(es) del historial. Esta acción no se puede deshacer.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if r == QMessageBox.StandardButton.Yes:
            self.historial.eliminar(ids)
            self.refrescar()

    def eliminar_escaneo(self) -> None:
        tipo_parte, escaneo_id = self._parte_actual
        if tipo_parte != "escaneo" or escaneo_id is None:
            return
        esc = next((e for e in self._escaneos if e.id == escaneo_id), None)
        etiqueta = f"Escaneo #{escaneo_id}" + (f" ({esc.archivo})" if esc and esc.archivo else "")
        n = esc.total if esc else 0
        r = QMessageBox.warning(
            self, "Eliminar escaneo",
            f"Se eliminará el {etiqueta} con sus {n:,} evaluación(es). Esta acción no se puede deshacer.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if r == QMessageBox.StandardButton.Yes:
            self.historial.eliminar_escaneo(escaneo_id)
            self._parte_actual = ("todo", None)
            self.refrescar()

    def tabla_exportable(self) -> pd.DataFrame:
        return pd.DataFrame([
            {
                "Escaneo": f"#{r.escaneo_id}" if r.escaneo_id else "Individual",
                "Archivo": r.archivo,
                "Fecha": fecha_legible(r.fecha),
                "ID estudiante": r.estudiante_id,
                "Nombre": r.nombre,
                "Tipo": ORIGEN.get(r.origen, r.origen),
                "Riesgo (%)": round(r.probabilidad * 100, 1),
                "Nivel de riesgo": NOMBRE_ESTADO.get(r.semaforo, r.semaforo),
                "Notas": r.notas,
                **{ETIQUETAS[c]: valor_plantilla(c, r.perfil.get(c)) for c in ALL_FEATURE_COLS},
            }
            for r in self.registros
        ])

    def exportar(self) -> None:
        if not self.registros:
            QMessageBox.information(self, "Sin datos", "No hay evaluaciones para exportar.")
            return
        tipo_parte, escaneo_id = self._parte_actual
        nombre_sugerido = f"escaneo_{escaneo_id}_retenia.xlsx" if tipo_parte == "escaneo" else "historial_retenia.xlsx"
        sugerido = str(Path.home() / "Documents" / nombre_sugerido)
        ruta, _ = QFileDialog.getSaveFileName(self, "Exportar historial", sugerido,
                                              "Excel (*.xlsx);;CSV (*.csv)")
        if not ruta:
            return
        df = self.tabla_exportable()
        try:
            if ruta.lower().endswith(".csv"):
                df.to_csv(ruta, index=False, encoding="utf-8-sig")
            else:
                df.to_excel(ruta, index=False, sheet_name="Historial")
        except OSError as e:
            QMessageBox.critical(self, "No se pudo exportar", f"¿Está abierto en otro programa?\n{e}")
            return
        QMessageBox.information(self, "Exportado", f"Historial guardado en:\n{ruta}")

    def showEvent(self, evento):
        super().showEvent(evento)
        self.refrescar()

    def keyPressEvent(self, evento):
        if evento.key() == Qt.Key.Key_Delete:
            self.eliminar()
        else:
            super().keyPressEvent(evento)
