"""
ventana.py - Ventana principal del levitador PWM.

Una sola ventana con selector de modalidad:
  A - sin camara: altura -> voltaje estimado -> PWM -> PIC
  B - con camara: lo mismo + medicion de la altura real y graficas comparativas
Solo una modalidad esta activa a la vez (en A la camara se cierra).
"""
from __future__ import annotations

import time

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGridLayout, QGroupBox,
                               QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
                               QPushButton, QSlider, QSpinBox, QSplitter, QVBoxLayout, QWidget)

from levitador.enlace import listar_puertos
from levitador.protocolo import ERRORES, ESTADOS
from gui.camara import PanelCamara
from gui.dialogos import DialogoCalibracion, DialogoHardware

COLOR_ESTADO = {0: "#c62828", 1: "#2e7d32", 2: "#6a1b9a"}
VENTANA_S = 60.0


def _estilo(color, tam=14):
    return f"font-size:{tam}px; font-weight:bold; padding:4px; color:white; background:{color}; border-radius:4px;"


class Ventana(QMainWindow):
    def __init__(self, nucleo):
        super().__init__()
        self.n = nucleo
        self.setWindowTitle("Levitador hidrodinamico v2 - Control PWM de potencia (DUAL ARD / UTHH)")
        self.resize(1500, 900)
        self._construir()
        self._modalidad(self.n.cfg["modalidad"], inicial=True)
        self._seleccion(self.n.h_sel)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(30)
        self.timer_g = QTimer(self)
        self.timer_g.timeout.connect(self._graficas)
        self.timer_g.start(150)
        atajo = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        atajo.activated.connect(self._paro)
        self._n_avisos = 0

    # ================================================================ construccion
    def _construir(self):
        central = QWidget()
        self.setCentralWidget(central)
        raiz = QVBoxLayout(central)

        # --- barra superior: modalidad, conexion, estados
        barra = QHBoxLayout()
        self.cmb_modalidad = QComboBox()
        self.cmb_modalidad.addItem("A - Sin camara", "A")
        self.cmb_modalidad.addItem("B - Con camara", "B")
        self.cmb_modalidad.currentIndexChanged.connect(lambda _: self._modalidad(self.cmb_modalidad.currentData()))
        barra.addWidget(QLabel("<b>Modalidad:</b>"))
        barra.addWidget(self.cmb_modalidad)
        barra.addSpacing(20)
        self.cmb_puerto = QComboBox()
        self.cmb_puerto.setMinimumWidth(200)
        btn_ref = QPushButton("Actualizar")
        btn_ref.clicked.connect(self._puertos)
        self.chk_sim = QCheckBox("Simulacion")
        self.chk_sim.setChecked(bool(self.n.cfg.get("simulacion")))
        self.btn_con = QPushButton("Conectar")
        self.btn_con.clicked.connect(self._conectar)
        barra.addWidget(QLabel("Puerto PIC:"))
        barra.addWidget(self.cmb_puerto)
        barra.addWidget(btn_ref)
        barra.addWidget(self.chk_sim)
        barra.addWidget(self.btn_con)
        barra.addStretch()
        self.lbl_enlace = QLabel("DESCONECTADO")
        self.lbl_estado = QLabel("PIC: -")
        self.lbl_bomba = QLabel("BOMBA: -")
        for w in (self.lbl_enlace, self.lbl_estado, self.lbl_bomba):
            w.setStyleSheet(_estilo("#555"))
            barra.addWidget(w)
        raiz.addLayout(barra)
        self._puertos()

        div = QSplitter(Qt.Orientation.Horizontal)
        raiz.addWidget(div, 1)

        # --- camara (B)
        self.panel_cam = PanelCamara(self.n, self.statusBar())
        div.addWidget(self.panel_cam)

        # --- graficas
        centro = QWidget()
        lc = QVBoxLayout(centro)
        pg.setConfigOptions(antialias=True)
        self.g_h = pg.PlotWidget(title="Altura: objetivo vs real (camara)")
        self.g_h.setLabel("left", "altura", units="cm")
        self.g_h.addLegend()
        self.c_hobj = self.g_h.plot(pen=pg.mkPen("#43a047", width=2, style=Qt.PenStyle.DashLine), name="objetivo")
        self.c_hreal = self.g_h.plot(pen=pg.mkPen("#ff9800", width=2), name="real (camara)")
        self.g_pwm = pg.PlotWidget(title="PWM (potencia)")
        self.g_pwm.setLabel("left", "PWM")
        self.g_pwm.addLegend()
        self.c_pobj = self.g_pwm.plot(pen=pg.mkPen("#9e9e9e", width=2, style=Qt.PenStyle.DashLine), name="objetivo")
        self.c_papl = self.g_pwm.plot(pen=pg.mkPen("#1e88e5", width=2), name="aplicado")
        self.g_v = pg.PlotWidget(title="Voltaje en la bomba")
        self.g_v.setLabel("left", "V")
        self.g_v.setLabel("bottom", "tiempo", units="s")
        self.g_v.addLegend()
        self.c_vobj = self.g_v.plot(pen=pg.mkPen("#43a047", width=2, style=Qt.PenStyle.DashLine), name="objetivo estimado")
        self.c_vest = self.g_v.plot(pen=pg.mkPen("#8e24aa", width=2, style=Qt.PenStyle.DotLine), name="estimado por PWM aplicado")
        self.c_vmed = self.g_v.plot(pen=pg.mkPen("#e53935", width=2), name="MEDIDO (sensor)")
        for g in (self.g_h, self.g_pwm, self.g_v):
            g.showGrid(x=True, y=True, alpha=0.3)
        self.g_pwm.setXLink(self.g_v)
        self.g_h.setXLink(self.g_v)
        self.g_h.setYRange(0, 35)
        self.g_pwm.setYRange(0, 1050)
        lc.addWidget(self.g_h, 3)
        lc.addWidget(self.g_pwm, 2)
        lc.addWidget(self.g_v, 2)
        div.addWidget(centro)

        # --- panel derecho
        der = QWidget()
        der.setMaximumWidth(420)
        ld = QVBoxLayout(der)

        g_alt = QGroupBox("Altura objetivo")
        fa = QVBoxLayout(g_alt)
        fila = QHBoxLayout()
        self.sld_h = QSlider(Qt.Orientation.Horizontal)
        self.spn_h = QDoubleSpinBox()
        self.spn_h.setDecimals(1)
        self.spn_h.setSingleStep(0.5)
        self.spn_h.setSuffix(" cm")
        fila.addWidget(self.sld_h, 1)
        fila.addWidget(self.spn_h)
        fa.addLayout(fila)
        self.lbl_sel = QLabel()
        self.lbl_sel.setStyleSheet("font-size:15px; font-family:Consolas, monospace;")
        self.lbl_sel.setTextFormat(Qt.TextFormat.RichText)
        fa.addWidget(self.lbl_sel)
        self.lbl_valid = QLabel()
        fa.addWidget(self.lbl_valid)
        self.lbl_avisos_sel = QLabel()
        self.lbl_avisos_sel.setWordWrap(True)
        self.lbl_avisos_sel.setStyleSheet("color:#b26a00;")
        fa.addWidget(self.lbl_avisos_sel)
        self.btn_confirmar = QPushButton("CONFIRMAR ALTURA (enviar al PIC)")
        self.btn_confirmar.setStyleSheet("background:#1565c0; color:white; font-weight:bold; padding:8px;")
        self.btn_confirmar.clicked.connect(self._confirmar)
        fa.addWidget(self.btn_confirmar)
        ld.addWidget(g_alt)
        self._rango_altura()                     # despues de crear las etiquetas
        self.sld_h.valueChanged.connect(lambda v: self.spn_h.setValue(v / 10.0))
        self.spn_h.valueChanged.connect(self._seleccion)

        fb = QHBoxLayout()
        self.btn_armar = QPushButton("ARMAR")
        self.btn_armar.setStyleSheet("background:#2e7d32; color:white; font-weight:bold; padding:10px;")
        self.btn_armar.clicked.connect(self._armar)
        self.btn_det = QPushButton("DETENER (rampa)")
        self.btn_det.setStyleSheet("background:#ef6c00; color:white; font-weight:bold; padding:10px;")
        self.btn_det.clicked.connect(self._detener)
        self.btn_paro = QPushButton("PARO (Espacio)")
        self.btn_paro.setStyleSheet("background:#c62828; color:white; font-weight:bold; padding:10px;")
        self.btn_paro.clicked.connect(self._paro)
        for b in (self.btn_armar, self.btn_det, self.btn_paro):
            fb.addWidget(b)
        ld.addLayout(fb)

        g_act = QGroupBox("Estado actual")
        fe = QFormLayout(g_act)
        self.lv = {}
        for clave, txt in (("h_conf", "Altura confirmada"), ("v_obj", "V objetivo (estimado)"),
                           ("pwm_obj", "PWM objetivo (PIC)"), ("pwm_apl", "PWM aplicado (PIC)"),
                           ("v_est", "V aplicado (estimado por PWM)"), ("v_med", "V MEDIDO (sensor)"),
                           ("i_med", "Corriente medida"), ("h_real", "Altura real (camara)"),
                           ("t_rampa", "Rampa restante")):
            lbl = QLabel("-")
            lbl.setStyleSheet("font-family:Consolas, monospace; font-size:14px;")
            self.lv[clave] = lbl
            fe.addRow(txt + ":", lbl)
        ld.addWidget(g_act)

        g_r = QGroupBox("Rampas de potencia (se aplican al instante)")
        fr = QGridLayout(g_r)
        r = self.n.cfg["rampas"]
        self.spn_ru = QSpinBox(); self.spn_ru.setRange(1, 1023); self.spn_ru.setValue(r["RU"])
        self.spn_rd = QSpinBox(); self.spn_rd.setRange(1, 1023); self.spn_rd.setValue(r["RD"])
        self.spn_rt = QSpinBox(); self.spn_rt.setRange(5, 1000); self.spn_rt.setValue(r["RT"]); self.spn_rt.setSuffix(" ms")
        for s in (self.spn_ru, self.spn_rd, self.spn_rt):
            s.setKeyboardTracking(False)
            s.valueChanged.connect(self._rampas)
        self.lbl_ru = QLabel(); self.lbl_rd = QLabel()
        fr.addWidget(QLabel("Subida [PWM/paso]:"), 0, 0); fr.addWidget(self.spn_ru, 0, 1); fr.addWidget(self.lbl_ru, 0, 2)
        fr.addWidget(QLabel("Bajada [PWM/paso]:"), 1, 0); fr.addWidget(self.spn_rd, 1, 1); fr.addWidget(self.lbl_rd, 1, 2)
        fr.addWidget(QLabel("Intervalo:"), 2, 0); fr.addWidget(self.spn_rt, 2, 1)
        ld.addWidget(g_r)
        self._etiquetas_rampa()

        fo = QHBoxLayout()
        b_cal = QPushButton("Calibracion...")
        b_cal.clicked.connect(self._calibracion)
        b_hw = QPushButton("Hardware y seguridad...")
        b_hw.clicked.connect(self._hardware)
        self.btn_csv = QPushButton("Grabar CSV")
        self.btn_csv.setCheckable(True)
        self.btn_csv.toggled.connect(self._csv)
        for b in (b_cal, b_hw, self.btn_csv):
            fo.addWidget(b)
        ld.addLayout(fo)
        self.lbl_perfil = QLabel()
        self.lbl_perfil.setWordWrap(True)
        ld.addWidget(self.lbl_perfil)

        self.lst_avisos = QListWidget()
        ld.addWidget(QLabel("Eventos:"))
        ld.addWidget(self.lst_avisos, 1)
        div.addWidget(der)
        div.setSizes([380, 700, 420])

    def _rango_altura(self):
        p = self.n.perfil
        self.sld_h.setRange(int(p.h_min_ui * 10), int(p.h_max_ui * 10))
        self.spn_h.setRange(p.h_min_ui, p.h_max_ui)
        self.spn_h.setValue(min(p.h_max_ui, max(p.h_min_ui, self.n.h_sel)))

    # ================================================================ modalidad
    def _modalidad(self, m, inicial=False):
        if m not in ("A", "B"):
            return
        self.n.cfg["modalidad"] = m
        i = self.cmb_modalidad.findData(m)
        if self.cmb_modalidad.currentIndex() != i:
            self.cmb_modalidad.blockSignals(True)
            self.cmb_modalidad.setCurrentIndex(i)
            self.cmb_modalidad.blockSignals(False)
        b = m == "B"
        self.panel_cam.setVisible(b)
        self.g_h.setTitle("Altura: objetivo vs real (camara)" if b else "Altura objetivo (modalidad A: sin medicion)")
        if not b:
            self.panel_cam.cerrar()             # en A la camara no corre
        elif not inicial and self.n.cfg.get("simulacion") and self.n.conectado:
            self.panel_cam.abrir()
        self.lv["h_real"].setText("-" if b else "(sin camara)")
        if not inicial:
            self.n._avisar("info", f"Modalidad {'B (con camara)' if b else 'A (sin camara)'}")

    # ================================================================ acciones
    def _puertos(self, *_):
        actual = self.n.cfg.get("puerto", "")
        self.cmb_puerto.clear()
        for dev, desc in listar_puertos():
            self.cmb_puerto.addItem(desc, dev)
        i = self.cmb_puerto.findData(actual)
        if i >= 0:
            self.cmb_puerto.setCurrentIndex(i)

    def _conectar(self, *_):
        if self.n.conectado:
            self.n.desconectar()
            self.panel_cam.cerrar() if self.n.cfg.get("simulacion") else None
            self.btn_con.setText("Conectar")
            return
        try:
            problemas = self.n.conectar(self.chk_sim.isChecked(), self.cmb_puerto.currentData() or "")
        except Exception as e:
            QMessageBox.critical(self, "Conexion", f"No se pudo conectar:\n{e}")
            return
        self.btn_con.setText("Desconectar")
        if problemas:
            QMessageBox.warning(self, "Conexion", "Conectado, pero:\n" + "\n".join(problemas))
        if self.n.cfg["modalidad"] == "B" and self.chk_sim.isChecked():
            self.panel_cam.abrir()

    def _armar(self, *_):
        ok, msg = self.n.armar()
        if not ok:
            QMessageBox.warning(self, "Armar", msg)

    def _detener(self, *_):
        self.n.detener()

    def _paro(self, *_):
        self.n.paro()

    def _seleccion(self, h):
        self.sld_h.blockSignals(True)
        self.sld_h.setValue(int(round(h * 10)))
        self.sld_h.blockSignals(False)
        e = self.n.seleccionar_altura(h)
        if e.v_est is None:
            self.lbl_sel.setText(f"Seleccionada: <b>{h:.1f} cm</b><br>Voltaje estimado: <b>-</b>")
        else:
            t = self.n.tel
            desde = t.pwm_apl if t else 0
            tr = self.n.tiempo_rampa(desde, e.pwm_est)
            self.lbl_sel.setText(
                f"Seleccionada: <b>{h:.1f} cm</b><br>"
                f"Voltaje estimado: <b>{e.v_est:.2f} V</b> <i>(calculado)</i><br>"
                f"PWM objetivo estimado: <b>{e.pwm_est}</b><br>"
                f"Rampa estimada: {tr:.1f} s")
        if not e.enviable:
            self.lbl_valid.setText("NO ALCANZABLE / NO SE ENVIARA")
            self.lbl_valid.setStyleSheet(_estilo("#c62828", 13))
        elif e.validado:
            self.lbl_valid.setText("Dentro del rango experimental VALIDADO")
            self.lbl_valid.setStyleSheet(_estilo("#2e7d32", 13))
        else:
            self.lbl_valid.setText("EXTRAPOLADO: fuera del rango validado")
            self.lbl_valid.setStyleSheet(_estilo("#ef6c00", 13))
        self.lbl_avisos_sel.setText("\n".join("- " + a for a in e.avisos))
        self.btn_confirmar.setEnabled(e.enviable)

    def _confirmar(self, *_):
        ok, msg = self.n.confirmar_altura()
        if not ok and msg == "NO_VALIDADO":
            r = QMessageBox.question(
                self, "Altura no validada",
                f"{self.n.h_sel:.1f} cm esta fuera del rango medido de la curva.\n"
                f"El voltaje ({self.n.est_sel.v_est:.2f} V) es una EXTRAPOLACION del modelo y la altura no "
                "esta garantizada.\n\nEnviar de todos modos?")
            if r != QMessageBox.StandardButton.Yes:
                return
            ok, msg = self.n.confirmar_altura(aceptar_no_validado=True)
        if not ok:
            QMessageBox.warning(self, "Confirmar altura", msg)

    def _rampas(self, *_):
        problemas = self.n.aplicar_rampas(self.spn_ru.value(), self.spn_rd.value(), self.spn_rt.value())
        self._etiquetas_rampa()
        if problemas:
            self.statusBar().showMessage("; ".join(problemas), 5000)

    def _etiquetas_rampa(self):
        rt = self.spn_rt.value() / 1000.0
        pend = self.n.etapa.v_para_pwm(1023) - self.n.etapa.v_para_pwm(0)
        for spn, lbl in ((self.spn_ru, self.lbl_ru), (self.spn_rd, self.lbl_rd)):
            ps = spn.value() / rt
            lbl.setText(f"= {ps:.0f} PWM/s (~{ps * pend / 1023:.2f} V/s)")

    def _calibracion(self, *_):
        DialogoCalibracion(self, self.n).exec()
        self._rango_altura()
        self._seleccion(self.spn_h.value())
        self._etiquetas_rampa()

    def _hardware(self, *_):
        DialogoHardware(self, self.n).exec()
        self._seleccion(self.spn_h.value())

    def _csv(self, activo):
        if activo:
            ruta = self.n.iniciar_registro()
            self.btn_csv.setText("Detener CSV")
            self.statusBar().showMessage(f"Grabando en {ruta}", 5000)
        else:
            self.n.detener_registro()
            self.btn_csv.setText("Grabar CSV")

    # ================================================================ actualizacion
    def _tick(self):
        self.n.procesar()
        n = self.n
        # enlace
        col = {"CONECTADO": "#2e7d32", "SIN RESPUESTA": "#c62828"}.get(n.estado_enlace, "#555")
        self.lbl_enlace.setText(("SIMULACION - " if n.cfg.get("simulacion") and n.conectado else "") + n.estado_enlace)
        self.lbl_enlace.setStyleSheet(_estilo(col))
        t = n.tel
        if t is not None and n.conectado:
            self.lbl_estado.setText(f"PIC: {ESTADOS.get(t.estado, '?')}" +
                                    (f" - {ERRORES.get(t.error, t.error)}" if t.error not in (0, 5) else ""))
            self.lbl_estado.setStyleSheet(_estilo(COLOR_ESTADO.get(t.estado, "#555")))
            self.lbl_bomba.setText("BOMBA: ENCENDIDA" if t.en else "BOMBA: APAGADA")
            self.lbl_bomba.setStyleSheet(_estilo("#1565c0" if t.en else "#555"))
            self.lv["pwm_obj"].setText(f"{t.pwm_obj}")
            self.lv["pwm_apl"].setText(f"{t.pwm_apl}")
            ve = n.v_estimado_aplicado()
            self.lv["v_est"].setText("-" if ve is None else f"{ve:.2f} V (calculado)")
            self.lv["v_med"].setText("sin sensor" if t.v_medido is None else f"{t.v_medido:.2f} V")
            self.lv["i_med"].setText("sin sensor" if t.i_medida is None else f"{t.i_medida:.2f} A")
            self.lv["t_rampa"].setText("-" if t.pwm_apl == t.pwm_obj else f"{n.tiempo_rampa(t.pwm_apl, t.pwm_obj):.1f} s")
        else:
            self.lbl_estado.setText("PIC: -")
            self.lbl_estado.setStyleSheet(_estilo("#555"))
            self.lbl_bomba.setText("BOMBA: -")
            self.lbl_bomba.setStyleSheet(_estilo("#555"))
        self.lv["h_conf"].setText("-" if n.h_conf is None else f"{n.h_conf:.1f} cm")
        self.lv["v_obj"].setText("-" if n.v_enviado is None else f"{n.v_enviado:.2f} V (calculado)")
        if n.cfg["modalidad"] == "B":
            self.lv["h_real"].setText(f"{n.h_real_mm / 10:.1f} cm" if (n.vision_ok() and n.h_real_mm is not None)
                                      else "NO DETECTADA")
        p = n.perfil
        self.lbl_perfil.setText(f"Perfil: <b>{p.nombre}</b> ({n.curva.n} puntos, validado "
                                f"{n.curva.rango_validado[0]:.0f}-{n.curva.rango_validado[1]:.0f} cm, "
                                f"V max {p.v_max:.1f} V) | Etapa: {n.etapa.tipo}, {n.etapa.origen}")
        # avisos nuevos
        nuevos = n.total_avisos - self._n_avisos
        if nuevos > 0:
            avisos = list(n.avisos)
            for a in avisos[-min(nuevos, len(avisos)):]:
                it = QListWidgetItem(f"[{a.t:7.1f} s] {a.texto}")
                it.setForeground(QColor({"error": "#c62828", "aviso": "#b26a00"}.get(a.nivel, "#333")))
                self.lst_avisos.insertItem(0, it)
            while self.lst_avisos.count() > 300:
                self.lst_avisos.takeItem(self.lst_avisos.count() - 1)
            self._n_avisos = n.total_avisos

    def _graficas(self):
        h = list(self.n.historial)
        if not h:
            return
        t = np.array([x["t"] for x in h])
        sel = t >= t[-1] - VENTANA_S
        t = t[sel]
        h = [x for x, s in zip(h, sel) if s]
        f = lambda k: np.array([np.nan if x[k] is None else x[k] for x in h], float)
        self.c_hobj.setData(t, f("h_obj_cm"), connect="finite")
        self.c_hreal.setData(t, f("h_real_cm"), connect="finite")
        self.c_pobj.setData(t, f("pwm_obj"))
        self.c_papl.setData(t, f("pwm_apl"))
        self.c_vobj.setData(t, f("v_est_obj"), connect="finite")
        self.c_vest.setData(t, f("v_est_apl"))
        self.c_vmed.setData(t, f("v_med"), connect="finite")
        self.g_v.setXRange(max(0.0, t[-1] - VENTANA_S), max(VENTANA_S, t[-1]), padding=0)

    def closeEvent(self, ev):
        self.n.cfg["h_inicial_cm"] = self.spn_h.value()
        self.panel_cam.finalizar()
        self.n.cerrar()
        super().closeEvent(ev)
