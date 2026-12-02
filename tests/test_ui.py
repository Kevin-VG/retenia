"""Pruebas de humo de la interfaz (plataforma Qt 'offscreen', sin pantalla)."""
import pandas as pd
import pytest

from app import rutas
from app.services import preferencias
from app.services.reporte import exportar_pdf, ficha_html
from tests.conftest import LOTE_COMPLETO


@pytest.fixture
def ventana(qapp, servicio, historial):
    from app.ui.ventana import VentanaPrincipal

    from app.ui.tema import aplicar_tema
    aplicar_tema(qapp)
    v = VentanaPrincipal(servicio, historial)
    v.show()
    yield v
    v.close()


@pytest.fixture
def responder_si(monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))


def test_pdf_de_la_ficha(qapp, servicio, tmp_path):
    r = servicio.evaluar(servicio.perfiles["riesgo"])
    html = ficha_html(r, servicio.medianas, estudiante_id="A-001", nombre="Ana <b>",
                      notas="Llamar el lunes", institucion="Universidad Demo", responsable="Equipo de tutoría")
    assert "Ana &lt;b&gt;" in html  # el texto del usuario se escapa
    assert "Universidad Demo" in html and "Seguimiento" in html and "Equipo de tutoría" in html
    for termino in ("mediano", "entrenamiento", "Gradient", "umbral"):
        assert termino not in html
    ruta = exportar_pdf(html, tmp_path / "ficha.pdf")
    datos = ruta.read_bytes()
    assert datos.startswith(b"%PDF") and len(datos) > 5_000


def test_evaluar_formulario(ventana, servicio, historial):
    ev = ventana.vistas["evaluar"]

    # El formulario empieza vacío y no deja evaluar sin datos
    ev.evaluar()
    assert ev.resultado is None and not ev.errores.isHidden() and "Faltan 10 datos" in ev.errores.text()
    assert ev.campos["Course"].property("invalido") and ev.campos["Debtor"].botones[1].property("invalido")

    ev._aplicar(servicio.perfiles["riesgo"])
    ev.id_estudiante.setText("A-001")
    ev.evaluar()
    assert ev.resultado.semaforo == "Rojo" and "%" in ev.lbl_prob.text()
    assert "Riesgo alto" in ev.lbl_estado.text()
    ev.notas.setPlainText("nota de prueba")
    ev.guardar()
    assert historial.contar() == 1 and not ev.btn_guardar.isEnabled()

    # Cambiar un dato marca el resultado como desactualizado
    ev.campos["Debtor"].setValue(0)
    assert not ev.aviso_cambios.isHidden() and not ev.btn_pdf.isEnabled()

    # Validación cruzada visible
    ev.campos["Curricular units 1st sem (enrolled)"].setValue(2)
    ev.campos["Curricular units 1st sem (approved)"].setValue(5)
    ev.evaluar()
    assert not ev.errores.isHidden() and "aprobadas" in ev.errores.text()

    ev.limpiar()
    assert ev.resultado is None and ev.panel.isHidden()
    assert all(w.value() is None for w in ev.campos.values())


def test_campos_del_formulario(qapp):
    from PySide6.QtCore import Qt

    from app.core.variables import CARRERAS
    from app.ui.widgets import CampoNumero, OpcionSiNo, SelectorBusqueda

    n = CampoNumero(0, 26)
    assert n.value() is None
    n.paso(+1)                      # desde vacío empieza en el mínimo
    assert n.value() == 0
    n.setValue(26); n.paso(+1)      # no pasa del máximo
    assert n.value() == 26
    from PySide6.QtTest import QTest
    n.vaciar()
    QTest.keyClicks(n.edit, "a1b2")  # al teclear, el validador descarta lo que no son cifras
    assert n.value() == 12
    QTest.keyClick(n.edit, Qt.Key.Key_Up)
    assert n.value() == 13

    s = OpcionSiNo()
    cambios = []
    s.valueChanged.connect(lambda: cambios.append(s.value()))
    s.botones[0].click()
    assert s.value() == 0 and cambios == [0]
    s.vaciar()
    assert s.value() is None

    c = SelectorBusqueda(CARRERAS, "Carrera")
    assert c.count() == len(CARRERAS) and c.value() is None
    c.setEditText("enfermería")     # escrito a mano, sin mayúscula
    assert c.value() == 9500
    c.setEditText("enfer")          # texto incompleto: aún no es una carrera
    assert c.value() is None
    c.setValue(9238)
    assert c.currentText() == "Servicio Social"
    c.vaciar()
    assert c.value() is None and c.count() == len(CARRERAS)


def test_tema_claro_aunque_windows_este_en_modo_oscuro(qapp):
    from PySide6.QtGui import QColor, QPalette

    from app.ui.tema import aplicar_tema
    oscura = QPalette(QColor("#202020"))
    qapp.setPalette(oscura)
    aplicar_tema(qapp)
    # (el esquema de color pedido a Windows no se puede comprobar en la plataforma «offscreen»)
    assert qapp.palette().color(QPalette.ColorRole.Window).lightness() > 200
    assert qapp.palette().color(QPalette.ColorRole.WindowText).lightness() < 80


def test_evaluar_desde_archivo(ventana, historial, tmp_path, responder_si):
    lote = ventana.vistas["lote"]
    lote.cargar(LOTE_COMPLETO)
    assert lote.modelo.rowCount() == 4
    assert "sin problemas" in lote.lbl_resumen.text()

    # Las tarjetas de resumen filtran la tabla
    lote.k_rojo.pulsada.emit()
    assert lote.filtro_semaforo.currentData() == "Rojo" and lote.k_rojo.property("activa")
    assert 1 <= lote.proxy.rowCount() < 4
    lote.k_total.pulsada.emit()
    assert lote.proxy.rowCount() == 4

    exportable = lote.tabla_exportable()
    assert {"Riesgo (%)", "Nivel de riesgo", "Carrera", "Tiene beca"} <= set(exportable.columns)
    assert set(exportable["Nivel de riesgo"]) <= {"Riesgo alto", "Riesgo moderado", "Riesgo bajo"}

    # Archivo con errores: la pestaña «Problemas» los lista y esas filas no se evalúan
    df = pd.read_csv(LOTE_COMPLETO).astype(object)
    df.loc[0, "GDP"] = "abc"
    df.loc[1, "Course"] = 1234
    con_errores = tmp_path / "con_errores.csv"
    df.to_csv(con_errores, index=False)
    lote.cargar(con_errores)
    assert lote.modelo.rowCount() == 3 and lote.modelo_problemas.rowCount() == 2
    assert lote.k_error.valor.text() == "1" and lote.pestanas.tabText(1) == "Problemas (2)"
    lote.k_error.pulsada.emit()
    assert lote.pestanas.currentIndex() == 1 and lote.proxy_problemas.rowCount() == 1

    # Guardar en historial; un segundo guardado del mismo archivo avisa antes
    lote.cargar(LOTE_COMPLETO)
    lote.guardar_historial()
    assert historial.contar() == 4
    assert historial.fecha_archivo_guardado(LOTE_COMPLETO.name)

    hist = ventana.vistas["historial"]
    ventana.ir_a("historial")
    assert hist.modelo.rowCount() == 4
    hist.buscar.setText("EJ-RIESGO")
    hist.refrescar()
    assert hist.modelo.rowCount() == 1
    assert hist.tabla_exportable()["Tipo"].tolist() == ["Archivo"]
    hist.f_periodo.setCurrentIndex(1)  # hoy
    assert hist.modelo.rowCount() == 1


def test_acerca_y_preferencias(ventana, qapp):
    ventana.ir_a("acerca")
    assert ventana.pila.currentWidget() is ventana.vistas["acerca"] and ventana.btn_acerca.isChecked()
    acerca = ventana.vistas["acerca"]
    acerca.campos["institucion"].setText("Universidad Demo")
    acerca.guardar_preferencias()
    assert preferencias.cargar()["institucion"] == "Universidad Demo"

    from PySide6.QtWidgets import QLabel
    textos = " ".join(lbl.text() for lbl in acerca.findChildren(QLabel))
    for termino in ("UPN", "Proyecto", "Python 3", "Gradient", "F1"):
        assert termino not in textos

    ventana.ir_a("evaluar")
    assert not ventana.btn_acerca.isChecked() and ventana.menu.currentRow() == 0
    qapp.processEvents()


def test_descarga_fichas_masivo_y_seleccion(ventana, servicio, historial, tmp_path, monkeypatch, responder_si):
    from PySide6.QtCore import QItemSelectionModel
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    carpeta_sel = tmp_path / "seleccionadas"
    carpeta_todas = tmp_path / "todas"
    carpeta_hist = tmp_path / "historial_pdfs"
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Close))

    lote = ventana.vistas["lote"]
    lote.cargar(LOTE_COMPLETO)
    assert lote.proxy.rowCount() == 4

    # Seleccionar 2 filas en VistaLote y descargar solo las seleccionadas
    sel_model = lote.tabla.selectionModel()
    sel_model.clearSelection()
    for fila in (0, 2):
        idx = lote.proxy.index(fila, 0)
        sel_model.select(idx, QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
    assert len(lote._filas_seleccionadas()) == 2

    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: str(carpeta_sel)))
    generadas_sel = lote.descargar_fichas_seleccionadas()
    assert len(generadas_sel) == 2
    assert all(p.exists() and p.read_bytes().startswith(b"%PDF") for p in generadas_sel)

    # Descargar todas las mostradas en VistaLote
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: str(carpeta_todas)))
    generadas_todas = lote.descargar_fichas_todas()
    assert len(generadas_todas) == 4
    assert len({p.name for p in generadas_todas}) == 4

    # Guardar dos escaneos distintos en el historial y verificar separación en VistaHistorial
    lote.guardar_historial()
    copia_csv = tmp_path / "segundo_escaneo.csv"
    copia_csv.write_bytes(LOTE_COMPLETO.read_bytes())
    lote.cargar(copia_csv)
    lote.guardar_historial()

    hist = ventana.vistas["historial"]
    ventana.ir_a("historial")
    escaneos = historial.listar_escaneos()
    assert len(escaneos) == 2
    # Lista de partes: "Todas" + 2 escaneos = 3 elementos
    assert hist.lista_partes.count() == 3
    assert hist.modelo.rowCount() == 8

    # Seleccionar solo el segundo escaneo
    esc_segundo = next(e for e in escaneos if e.archivo == "segundo_escaneo.csv")
    hist.seleccionar_escaneo(esc_segundo.id)
    assert hist.modelo.rowCount() == 4
    assert "segundo_escaneo.csv" in hist.lbl_parte.text()

    # Descargar todas las fichas de ese escaneo desde el historial
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: str(carpeta_hist)))
    generadas_hist = hist.descargar_fichas_todas()
    assert len(generadas_hist) == 4
    assert all(p.exists() and p.read_bytes().startswith(b"%PDF") for p in generadas_hist)

    # Eliminar el escaneo completo desde el historial
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    hist.eliminar_escaneo()
    assert len(historial.listar_escaneos()) == 1
    assert historial.contar() == 4
