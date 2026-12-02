"""
dialogos.py - Calibracion (curva voltaje-altura y etapa de potencia) y
configuracion de hardware/seguridad.
"""
from __future__ import annotations

import os

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QProgressBar, QPushButton, QSpinBox, QTableWidget,
                               QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from levitador.calibracion import CurvaEtapa, PerfilBomba, buck_teorico
from levitador.nucleo import DIR_PERFILES, AutoCalEtapa


# ===========================================================================
#  Agregar punto de calibracion
# ===========================================================================
class DialogoPunto(QDialog):
    def __init__(self, parent, v: float, h: float | None, v_es_medido: bool, origen_h: str):
        super().__init__(parent)
        self.setWindowTitle("Agregar punto experimental")
        f = QFormLayout(self)
        self.spn_v = QDoubleSpinBox(); self.spn_v.setRange(0, 30); self.spn_v.setDecimals(2)
        self.spn_v.setSuffix(" V"); self.spn_v.setValue(v)
        self.spn_h = QDoubleSpinBox(); self.spn_h.setRange(0, 60); self.spn_h.setDecimals(1)
        self.spn_h.setSuffix(" cm"); self.spn_h.setValue(h or 0.0)
        self.chk_medido = QCheckBox("El voltaje fue MEDIDO (sensor o multimetro)")
        self.chk_medido.setChecked(v_es_medido)
        self.txt_nota = QLineEdit()
        f.addRow("Voltaje en la bomba:", self.spn_v)
        f.addRow("Altura de la pelota:", self.spn_h)
        f.addRow("", self.chk_medido)
        f.addRow("Nota:", self.txt_nota)
        f.addRow(QLabel(f"<i>Origen sugerido de la altura: {origen_h}. Verificala con regla si puedes.</i>"))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)


# ===========================================================================
#  Calibracion
# ===========================================================================
class DialogoCalibracion(QDialog):
    def __init__(self, parent, nucleo):
        super().__init__(parent)
        self.n = nucleo
        self.setWindowTitle("Calibracion")
        self.resize(980, 640)
        lay = QVBoxLayout(self)
        tabs = QTabWidget()
        tabs.addTab(self._tab_altura(), "Curva voltaje - altura (bomba)")
        tabs.addTab(self._tab_etapa(), "Etapa de potencia (PWM - voltaje)")
        lay.addWidget(tabs)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._refrescar_altura()
        self._refrescar_etapa()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick_autocal)
        self.timer.start(200)
        self.autocal = None

    # ------------------------------------------------------------ altura
    def _tab_altura(self):
        w = QWidget()
        h = QHBoxLayout(w)
        izq = QVBoxLayout()
        fp = QHBoxLayout()
        self.cmb_perfil = QComboBox()
        for ruta in self.n.perfiles_disponibles():
            self.cmb_perfil.addItem(os.path.basename(ruta), ruta)
        i = self.cmb_perfil.findText(os.path.basename(self.n.perfil.archivo))
        if i >= 0:
            self.cmb_perfil.setCurrentIndex(i)
        self.cmb_perfil.activated.connect(self._cambiar_perfil)
        btn_nuevo = QPushButton("Guardar como nuevo perfil...")
        btn_nuevo.clicked.connect(self._nuevo_perfil)
        fp.addWidget(QLabel("Perfil:")); fp.addWidget(self.cmb_perfil, 1); fp.addWidget(btn_nuevo)
        izq.addLayout(fp)

        fl = QFormLayout()
        self.spn_vnom = QDoubleSpinBox(); self.spn_vmax = QDoubleSpinBox(); self.spn_varr = QDoubleSpinBox()
        for s in (self.spn_vnom, self.spn_vmax, self.spn_varr):
            s.setRange(0, 30); s.setDecimals(2); s.setSuffix(" V"); s.setKeyboardTracking(False)
        p = self.n.perfil
        self.spn_vnom.setValue(p.v_nominal); self.spn_vmax.setValue(p.v_max); self.spn_varr.setValue(p.v_arranque)
        for s in (self.spn_vnom, self.spn_vmax, self.spn_varr):
            s.valueChanged.connect(self._limites_perfil)
        self.cmb_metodo = QComboBox()
        self.cmb_metodo.addItems(["auto", "modelo", "interpolacion"])
        self.cmb_metodo.setCurrentText(self.n.curva.metodo)
        self.cmb_metodo.currentTextChanged.connect(self._metodo)
        fl.addRow("Voltaje nominal:", self.spn_vnom)
        fl.addRow("Voltaje maximo permitido:", self.spn_vmax)
        fl.addRow("Voltaje de arranque:", self.spn_varr)
        fl.addRow("Metodo:", self.cmb_metodo)
        izq.addLayout(fl)

        self.tabla = QTableWidget(0, 5)
        self.tabla.setHorizontalHeaderLabels(["V", "h [cm]", "V medido", "nota", "fecha"])
        self.tabla.horizontalHeader().setStretchLastSection(True)
        izq.addWidget(self.tabla, 1)
        fb = QHBoxLayout()
        b1 = QPushButton("Agregar punto..."); b1.clicked.connect(self._agregar)
        b2 = QPushButton("Eliminar seleccionado"); b2.clicked.connect(self._eliminar)
        fb.addWidget(b1); fb.addWidget(b2)
        izq.addLayout(fb)
        self.lbl_modelo = QLabel()
        self.lbl_modelo.setWordWrap(True)
        izq.addWidget(self.lbl_modelo)
        h.addLayout(izq, 2)

        self.g_curva = pg.PlotWidget(title="Curva de calibracion")
        self.g_curva.setLabel("bottom", "altura", units="cm")
        self.g_curva.setLabel("left", "voltaje en la bomba", units="V")
        self.g_curva.showGrid(x=True, y=True, alpha=0.3)
        self.g_curva.addLegend()
        h.addWidget(self.g_curva, 3)
        return w

    def _refrescar_altura(self):
        c = self.n.curva
        self.tabla.setRowCount(len(c.puntos))
        for i, p in enumerate(c.puntos):
            for j, val in enumerate([f"{p.v:.2f}", f"{p.h_cm:.1f}", "si" if p.medido_v else "estimado", p.nota, p.fecha]):
                it = QTableWidgetItem(val)
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.tabla.setItem(i, j, it)
        g = self.g_curva
        g.clear()
        if c.a is not None:
            rv = c.rango_validado
            hs, vs, val = c.curva(0.5, max(35.0, rv[1] + 5))
            g.plot(hs[val], vs[val], pen=pg.mkPen("#43a047", width=3), name="validada (interpolada)")
            g.plot(hs, vs, pen=pg.mkPen("#ff9800", width=1, style=Qt.PenStyle.DashLine), name="modelo / extrapolada")
            g.plot([p.h_cm for p in c.puntos], [p.v for p in c.puntos], pen=None, symbol="o",
                   symbolBrush="#1e88e5", symbolSize=9, name="mediciones")
            g.addItem(pg.InfiniteLine(self.n.h_sel, angle=90, pen=pg.mkPen("#888", style=Qt.PenStyle.DotLine)))
            g.addItem(pg.InfiniteLine(self.n.perfil.v_max, angle=0, pen=pg.mkPen("#c62828", style=Qt.PenStyle.DashLine)))
            g.addItem(pg.LinearRegionItem(values=(self.n.perfil.h_min_ui, self.n.perfil.h_max_ui),
                                          orientation="vertical", movable=False, brush=(100, 100, 100, 30)))
            cal = c.calidad()
            self.lbl_modelo.setText(
                f"Modelo fisico h = a(V - V0)^2: a = {c.a:.4f} cm/V^2, V0 = {c.v0:.2f} V. "
                f"Error del modelo en los puntos: RMS {cal['rms_cm']:.2f} cm, max {cal['max_cm']:.2f} cm. "
                f"Rango validado: {rv[0]:.1f} a {rv[1]:.1f} cm. Metodo en uso: {c.metodo_efectivo}. "
                f"{'Datos monotonos.' if c.monotona() else 'ATENCION: los datos no son monotonos (revisa mediciones).'} "
                f"Linea roja: voltaje maximo del perfil.")
        else:
            self.lbl_modelo.setText("Se necesitan al menos 2 puntos con altura > 0.")

    def _agregar(self, *_):
        t = self.n.tel
        if t is not None and t.v_medido is not None and t.en:
            v, medido = t.v_medido, True
        else:
            v, medido = (self.n.v_estimado_aplicado() or self.n.est_sel.v_est or 12.0), False
        h, origen = None, "ninguno (escribela)"
        if self.n.cfg["modalidad"] == "B" and self.n.vision_ok() and self.n.h_real_mm is not None:
            h, origen = self.n.h_real_mm / 10.0, "camara (ultima medicion)"
        d = DialogoPunto(self, v, h, medido, origen)
        if d.exec():
            self.n.agregar_punto(d.spn_v.value(), d.spn_h.value(), d.txt_nota.text(), d.chk_medido.isChecked())
            self._refrescar_altura()

    def _eliminar(self, *_):
        fila = self.tabla.currentRow()
        if fila < 0:
            return
        if self.n.curva.n <= 2:
            QMessageBox.warning(self, "Calibracion", "La curva necesita al menos 2 puntos.")
            return
        if QMessageBox.question(self, "Eliminar", f"Eliminar el punto {fila + 1}?") == QMessageBox.StandardButton.Yes:
            self.n.eliminar_punto(fila)
            self._refrescar_altura()

    def _metodo(self, m):
        self.n.curva.metodo = m
        self.n.guardar_perfil()
        self.n.seleccionar_altura(self.n.h_sel)
        self._refrescar_altura()

    def _limites_perfil(self, *_):
        p = self.n.perfil
        p.v_nominal, p.v_max, p.v_arranque = self.spn_vnom.value(), self.spn_vmax.value(), self.spn_varr.value()
        self.n.guardar_perfil()
        self.n.seleccionar_altura(self.n.h_sel)
        self._refrescar_altura()

    def _cambiar_perfil(self, *_):
        self.n.cambiar_perfil(self.cmb_perfil.currentData())
        p = self.n.perfil
        for s, v in ((self.spn_vnom, p.v_nominal), (self.spn_vmax, p.v_max), (self.spn_varr, p.v_arranque)):
            s.blockSignals(True); s.setValue(v); s.blockSignals(False)
        self.cmb_metodo.blockSignals(True); self.cmb_metodo.setCurrentText(self.n.curva.metodo)
        self.cmb_metodo.blockSignals(False)
        self._refrescar_altura()

    def _nuevo_perfil(self, *_):
        nombre, ok = QInputDialog.getText(self, "Nuevo perfil", "Nombre de la bomba:")
        if not ok or not nombre.strip():
            return
        archivo = "".join(ch if ch.isalnum() else "_" for ch in nombre.strip().lower()) + ".json"
        ruta = os.path.join(DIR_PERFILES, archivo)
        if os.path.exists(ruta) and QMessageBox.question(self, "Perfil", "Ya existe. Sobrescribir?") != QMessageBox.StandardButton.Yes:
            return
        self.n.perfil.nombre = nombre.strip()
        self.n.guardar_perfil(ruta)
        self.n.cfg["perfil"] = archivo
        self.cmb_perfil.addItem(archivo, ruta)
        self.cmb_perfil.setCurrentText(archivo)

    # ------------------------------------------------------------ etapa
    def _tab_etapa(self):
        w = QWidget()
        h = QHBoxLayout(w)
        izq = QVBoxLayout()
        fl = QFormLayout()
        self.cmb_tipo = QComboBox(); self.cmb_tipo.addItems(["buck", "directo"])
        self.cmb_tipo.setCurrentText(self.n.etapa.tipo)
        self.spn_vin = QDoubleSpinBox(); self.spn_vin.setRange(5, 40); self.spn_vin.setSuffix(" V")
        self.spn_vin.setValue(self.n.etapa.v_entrada)
        self.lbl_origen = QLabel()
        fl.addRow("Tipo de etapa:", self.cmb_tipo)
        fl.addRow("Voltaje de la fuente:", self.spn_vin)
        fl.addRow("Origen de la curva:", self.lbl_origen)
        izq.addLayout(fl)
        self.tabla_e = QTableWidget(0, 2)
        self.tabla_e.setHorizontalHeaderLabels(["PWM", "V salida"])
        izq.addWidget(self.tabla_e, 1)
        b_teo = QPushButton("Usar curva teorica")
        b_teo.clicked.connect(self._etapa_teorica)
        self.btn_auto = QPushButton("Autocalibrar con el sensor de voltaje")
        self.btn_auto.clicked.connect(self._autocal)
        self.prog = QProgressBar()
        self.lbl_auto = QLabel("La autocalibracion deshabilita la bomba (CE=1) y barre el PWM midiendo el buck.")
        self.lbl_auto.setWordWrap(True)
        b_guardar = QPushButton("Guardar curva de la etapa")
        b_guardar.clicked.connect(self._guardar_etapa)
        for x in (b_teo, self.btn_auto, self.prog, self.lbl_auto, b_guardar):
            izq.addWidget(x)
        h.addLayout(izq, 2)
        self.g_etapa = pg.PlotWidget(title="Etapa de potencia")
        self.g_etapa.setLabel("bottom", "PWM (potencia)")
        self.g_etapa.setLabel("left", "voltaje de salida", units="V")
        self.g_etapa.showGrid(x=True, y=True, alpha=0.3)
        h.addWidget(self.g_etapa, 3)
        return w

    def _refrescar_etapa(self):
        e = self.n.etapa
        self.lbl_origen.setText(e.origen + ("" if e.regulada else "  (promedio, NO regulado)"))
        self.tabla_e.setRowCount(len(e.puntos))
        for i, (p, v) in enumerate(e.puntos):
            self.tabla_e.setItem(i, 0, QTableWidgetItem(f"{p:.0f}"))
            self.tabla_e.setItem(i, 1, QTableWidgetItem(f"{v:.3f}"))
        self.g_etapa.clear()
        xs = np.linspace(0, 1023, 60)
        self.g_etapa.plot(xs, [e.v_para_pwm(x) for x in xs], pen=pg.mkPen("#1e88e5", width=2))
        self.g_etapa.plot([p for p, _ in e.puntos], [v for _, v in e.puntos], pen=None, symbol="o", symbolSize=7)

    def _etapa_teorica(self, *_):
        tipo, vin = self.cmb_tipo.currentText(), self.spn_vin.value()
        if tipo == "buck":
            pts = [(p, buck_teorico(p)) for p in (0, 1023)]
            self.n.etapa = CurvaEtapa(pts, "buck", vin, "teorica (R1=10k, R2=1.1k, Rinj=4.9k)")
        else:
            self.n.etapa = CurvaEtapa(None, "directo", vin, "teorica (promedio = Vin * PWM/1023)")
        self.n.seleccionar_altura(self.n.h_sel)
        self._refrescar_etapa()

    def _guardar_etapa(self, *_):
        self.n.etapa.tipo = self.cmb_tipo.currentText()
        self.n.etapa.v_entrada = self.spn_vin.value()
        self.n.guardar_etapa()
        self.n.seleccionar_altura(self.n.h_sel)
        QMessageBox.information(self, "Etapa", "Curva de la etapa guardada en config.json")

    def _autocal(self, *_):
        if QMessageBox.question(self, "Autocalibrar",
                                "La bomba quedara DESHABILITADA mientras se barre el PWM de 0 al maximo.\n"
                                "Requiere el divisor de voltaje en AN0 (SV=1). Continuar?") != QMessageBox.StandardButton.Yes:
            return
        self.autocal = AutoCalEtapa(self.n)
        ok, msg = self.autocal.iniciar()
        self.lbl_auto.setText(msg)
        if not ok:
            self.autocal = None

    def _tick_autocal(self, *_):
        if self.autocal is None:
            return
        self.prog.setValue(int(self.autocal.progreso * 100))
        if self.autocal.estado != "midiendo":
            self.lbl_auto.setText(self.autocal.mensaje + ("  -> revisa y pulsa Guardar." if self.autocal.estado == "listo" else ""))
            self.autocal = None
            self._refrescar_etapa()

    def reject(self):
        if self.autocal is not None:
            self.autocal.cancelar()
        super().reject()


# ===========================================================================
#  Hardware y seguridad
# ===========================================================================
class DialogoHardware(QDialog):
    CAMPOS = [  # clave, etiqueta, min, max, decimales
        ("IV", "Etapa: 1 = buck por FB, 0 = PWM directo", 0, 1, 0),
        ("FQ", "Frecuencia PWM: 0=19.5 kHz, 1=4.88 kHz, 2=1.22 kHz", 0, 2, 0),
        ("LX", "PWM maximo", 0, 1023, 0),
        ("LN", "PWM de arranque (0 = sin salto)", 0, 1023, 0),
        ("TO", "Timeout de enlace [ms]", 100, 5000, 0),
        ("TP", "Periodo de telemetria [ms]", 20, 2000, 0),
        ("SV", "Sensor de voltaje en AN0 (0/1)", 0, 1, 0),
        ("RV", "Relacion del divisor x1000 (33k/10k = 4300)", 1000, 20000, 0),
        ("VX", "Sobrevoltaje [mV]", 1000, 30000, 0),
        ("SI", "Sensor de corriente ACS712 en AN1 (0/1)", 0, 1, 0),
        ("IO", "Offset ADC del ACS712 (cuentas)", 0, 1023, 0),
        ("IS", "Sensibilidad ACS712 [mV/A]", 10, 2000, 0),
        ("IX", "Sobrecorriente [mA]", 100, 10000, 0),
        ("MD", "Modo: 0 = PWM con rampa, 1 = lazo de voltaje", 0, 1, 0),
        ("KV", "Ganancia del lazo de voltaje", 0, 50, 3),
    ]

    def __init__(self, parent, nucleo):
        super().__init__(parent)
        self.n = nucleo
        self.setWindowTitle("Hardware, seguridad y corrector")
        lay = QVBoxLayout(self)
        f = QFormLayout()
        self.w = {}
        fw = nucleo.cfg["firmware"]
        for k, txt, mn, mx, dec in self.CAMPOS:
            s = QDoubleSpinBox() if dec else QSpinBox()
            s.setRange(mn, mx)
            if dec:
                s.setDecimals(dec)
            s.setValue(fw[k])
            self.w[k] = s
            f.addRow(f"{txt}  [{k}]:", s)
        seg = nucleo.cfg["seguridad"]
        self.chk_det = QCheckBox("Detener la bomba (rampa) si falla la vision en la modalidad B")
        self.chk_det.setChecked(seg["detener_si_falla_vision"])
        self.spn_tv = QDoubleSpinBox(); self.spn_tv.setRange(0.2, 10); self.spn_tv.setSuffix(" s")
        self.spn_tv.setValue(seg["t_falla_vision_s"])
        f.addRow("Falla de vision tras:", self.spn_tv)
        f.addRow(self.chk_det)
        co = nucleo.cfg["corrector"]
        self.chk_corr = QCheckBox("Correccion automatica con la camara (EXPERIMENTAL, modalidad B)")
        self.chk_corr.setChecked(co["habilitado"])
        self.spn_kp = QDoubleSpinBox(); self.spn_kp.setDecimals(4); self.spn_kp.setRange(0, 1); self.spn_kp.setValue(co["kp"])
        self.spn_ki = QDoubleSpinBox(); self.spn_ki.setDecimals(4); self.spn_ki.setRange(0, 1); self.spn_ki.setValue(co["ki"])
        self.spn_mc = QDoubleSpinBox(); self.spn_mc.setRange(0, 5); self.spn_mc.setSuffix(" V"); self.spn_mc.setValue(co["max_corr_v"])
        f.addRow(self.chk_corr)
        f.addRow("Corrector Kp [V/mm]:", self.spn_kp)
        f.addRow("Corrector Ki [V/(mm s)]:", self.spn_ki)
        f.addRow("Correccion maxima:", self.spn_mc)
        lay.addLayout(f)
        lay.addWidget(QLabel("<i>IV y FQ solo se pueden cambiar con el PIC en PARO.</i>"))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._aplicar)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _aplicar(self, *_):
        problemas = []
        fw = self.n.cfg["firmware"]
        for k, *_ in self.CAMPOS:
            v = self.w[k].value()
            v = float(v) if k == "KV" else int(v)
            if v != fw[k]:
                problemas += self.n.aplicar_param_firmware(k, v)
        seg = self.n.cfg["seguridad"]
        seg["detener_si_falla_vision"] = self.chk_det.isChecked()
        seg["t_falla_vision_s"] = self.spn_tv.value()
        co = self.n.cfg["corrector"]
        co["habilitado"] = self.chk_corr.isChecked()
        co["kp"], co["ki"], co["max_corr_v"] = self.spn_kp.value(), self.spn_ki.value(), self.spn_mc.value()
        self.n.corrector.reiniciar()
        self.n.guardar_config()
        self.n.seleccionar_altura(self.n.h_sel)
        if problemas:
            QMessageBox.warning(self, "Parametros", "\n".join(problemas))
        self.accept()
