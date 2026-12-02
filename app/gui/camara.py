"""
camara.py - Panel de camara (solo modalidad B): captura, medicion y dibujo.

El hilo de vision entrega cada medicion al nucleo (nucleo.medicion_vision) y
emite la imagen anotada para mostrarla. NO toca la bomba.
"""
from __future__ import annotations

import os
import threading
import time

import cv2
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGridLayout, QGroupBox, QLabel, QMessageBox,
                               QPushButton, QSpinBox, QVBoxLayout, QWidget)

from levitador.vision import ConfigVision, MedidorAltura, rotar


class HiloVision(QThread):
    cuadro = Signal(QImage, object)
    error = Signal(str)

    def __init__(self, nucleo, medidor: MedidorAltura):
        super().__init__()
        self.nucleo = nucleo
        self.medidor = medidor
        self.fuente = None
        self.es_real = False
        self.ver_mascara = False
        self.ultimo_frame = None
        self.fps = 0.0
        self._vivo = True
        self._lock = threading.Lock()
        self._ajustes = []

    def poner_fuente(self, fuente, es_real: bool):
        with self._lock:
            if self.fuente is not None and self.fuente is not fuente:
                try:
                    self.fuente.release()
                except Exception:
                    pass
            self.fuente, self.es_real = fuente, es_real
            self.medidor.reiniciar_filtro()
        if fuente is None:
            self.nucleo.vision_detenida()

    def ajustar(self, prop, valor):
        with self._lock:
            self._ajustes.append((prop, valor))

    def detener(self):
        self._vivo = False
        self.wait(1500)
        self.poner_fuente(None, False)

    def run(self):
        t_prev = time.perf_counter()
        while self._vivo:
            with self._lock:
                fuente, real = self.fuente, self.es_real
                ajustes, self._ajustes = self._ajustes, []
            if fuente is None:
                self.msleep(50)
                continue
            for prop, valor in ajustes:
                try:
                    fuente.set(prop, valor)
                except Exception:
                    pass
            ok, frame = fuente.read()
            if not ok or frame is None:
                self.nucleo.medicion_vision(None)
                self.error.emit("No se pudo leer la camara")
                self.msleep(200)
                continue
            if real:
                frame = rotar(frame, self.medidor.cfg.rotacion)
            r = self.medidor.procesar(frame, quiere_mascara=self.ver_mascara)
            self.nucleo.medicion_vision(r.altura_mm if (r.pelota_ok and r.marcadores_ok) else None)

            self.ultimo_frame = frame.copy()
            vista = cv2.cvtColor(r.mascara, cv2.COLOR_GRAY2BGR) if (self.ver_mascara and r.mascara is not None) else frame
            sp = None if self.nucleo.h_conf is None else self.nucleo.h_conf * 10.0
            vista = self.medidor.dibujar(vista, r, sp)
            ahora = time.perf_counter()
            if ahora > t_prev:
                self.fps = 0.9 * self.fps + 0.1 / (ahora - t_prev)
            t_prev = ahora
            rgb = cv2.cvtColor(vista, cv2.COLOR_BGR2RGB)
            h, w = rgb.shape[:2]
            self.cuadro.emit(QImage(rgb.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy(), r)


class VistaVideo(QLabel):
    clic = Signal(int, int)

    def __init__(self):
        super().__init__("Camara apagada")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(300, 400)
        self.setStyleSheet("background:#111; color:#aaa;")
        self._tam = None

    def mostrar(self, img: QImage):
        self._tam = (img.width(), img.height())
        self.setPixmap(QPixmap.fromImage(img).scaled(self.width(), self.height(),
                                                     Qt.AspectRatioMode.KeepAspectRatio,
                                                     Qt.TransformationMode.SmoothTransformation))

    def mousePressEvent(self, ev):
        pm = self.pixmap()
        if not self._tam or pm is None or pm.isNull():
            return
        ox, oy = (self.width() - pm.width()) / 2, (self.height() - pm.height()) / 2
        p = ev.position()
        x, y = p.x() - ox, p.y() - oy
        if 0 <= x < pm.width() and 0 <= y < pm.height():
            self.clic.emit(int(x * self._tam[0] / pm.width()), int(y * self._tam[1] / pm.height()))


class PanelCamara(QWidget):
    """Video + controles de camara. Se muestra solo en la modalidad B."""

    def __init__(self, nucleo, barra_estado):
        super().__init__()
        self.nucleo = nucleo
        self.barra = barra_estado
        self.medidor = MedidorAltura(ConfigVision.de_dict(nucleo.cfg.get("vision") or {}))
        self.hilo = HiloVision(nucleo, self.medidor)
        self.hilo.cuadro.connect(self._cuadro)
        self.hilo.error.connect(lambda m: self.barra.showMessage(m, 2000))
        self.hilo.start()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.video = VistaVideo()
        self.video.clic.connect(self._clic)
        lay.addWidget(self.video, 1)
        self.lbl_info = QLabel("-")
        lay.addWidget(self.lbl_info)

        g = QGroupBox("Camara")
        f = QGridLayout(g)
        c = nucleo.cfg["camara"]
        self.spn_cam = QSpinBox(); self.spn_cam.setRange(0, 9); self.spn_cam.setValue(int(c["indice"]))
        self.cmb_rot = QComboBox(); self.cmb_rot.addItems(["0", "90", "180", "270"])
        self.cmb_rot.setCurrentText(str(self.medidor.cfg.rotacion))
        self.cmb_rot.currentTextChanged.connect(self._rotacion)
        self.btn_abrir = QPushButton("Abrir camara")
        self.btn_abrir.clicked.connect(self.abrir)
        self.btn_cerrar = QPushButton("Cerrar")
        self.btn_cerrar.clicked.connect(self.cerrar)
        self.chk_expo = QCheckBox("Exposicion auto"); self.chk_expo.setChecked(bool(c["exposicion_auto"]))
        self.spn_expo = QSpinBox(); self.spn_expo.setRange(-13, 0); self.spn_expo.setValue(int(c["exposicion"]))
        self.chk_expo.toggled.connect(self._exposicion)
        self.spn_expo.valueChanged.connect(self._exposicion)
        btn_drv = QPushButton("Ajustes driver")
        btn_drv.clicked.connect(lambda: self.hilo.ajustar(cv2.CAP_PROP_SETTINGS, 1))
        self.chk_mascara = QCheckBox("Ver mascara")
        self.chk_mascara.toggled.connect(lambda v: setattr(self.hilo, "ver_mascara", v))
        self.chk_calibrar = QCheckBox("Calibrar color: clic en la pelota")
        f.addWidget(QLabel("Indice:"), 0, 0); f.addWidget(self.spn_cam, 0, 1)
        f.addWidget(self.btn_abrir, 0, 2); f.addWidget(self.btn_cerrar, 0, 3)
        f.addWidget(QLabel("Rotacion:"), 1, 0); f.addWidget(self.cmb_rot, 1, 1)
        f.addWidget(self.chk_expo, 1, 2); f.addWidget(self.spn_expo, 1, 3)
        f.addWidget(btn_drv, 2, 0); f.addWidget(self.chk_mascara, 2, 1)
        f.addWidget(self.chk_calibrar, 2, 2, 1, 2)
        lay.addWidget(g)

    # ------------------------------------------------------------ fuentes
    def abrir(self, *_):
        if self.nucleo.cfg.get("simulacion") and self.nucleo.conectado and hasattr(self.nucleo.enlace, "pic"):
            from levitador.camara_simulada import CamaraSimulada
            if getattr(self, "_cfg_real", None) is None:
                self._cfg_real = self.medidor.cfg      # se conserva la calibracion de la camara real
            self.medidor.cfg = ConfigVision()          # el montaje simulado usa los valores por defecto
            self.hilo.poner_fuente(CamaraSimulada(self.nucleo.enlace.pic.hw), es_real=False)
            self.barra.showMessage("Camara simulada", 3000)
            return
        if getattr(self, "_cfg_real", None) is not None:
            self.medidor.cfg, self._cfg_real = self._cfg_real, None
        i = self.spn_cam.value()
        cap = cv2.VideoCapture(i, cv2.CAP_DSHOW) if os.name == "nt" else cv2.VideoCapture(i)
        if not cap.isOpened():
            QMessageBox.warning(self, "Camara", f"No se pudo abrir la camara {i}")
            return
        c = self.nucleo.cfg["camara"]
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, c["ancho"])
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, c["alto"])
        cap.set(cv2.CAP_PROP_FPS, c["fps"])
        cap.set(cv2.CAP_PROP_AUTOFOCUS, 0)
        self.hilo.poner_fuente(cap, es_real=True)
        self._exposicion()
        self.barra.showMessage(f"Camara {i} abierta", 3000)

    def cerrar(self, *_):
        self.hilo.poner_fuente(None, False)
        self.video.clear()
        self.video.setText("Camara apagada")

    def _exposicion(self, *_):
        if self.chk_expo.isChecked():
            self.hilo.ajustar(cv2.CAP_PROP_AUTO_EXPOSURE, 0.75 if os.name == "nt" else 3)
        else:
            self.hilo.ajustar(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25 if os.name == "nt" else 1)
            self.hilo.ajustar(cv2.CAP_PROP_EXPOSURE, self.spn_expo.value())

    def _rotacion(self, txt):
        self.medidor.cfg.rotacion = int(txt)
        self.medidor.reiniciar_filtro()

    def _clic(self, x, y):
        if not self.chk_calibrar.isChecked() or self.hilo.ultimo_frame is None:
            return
        hm, sm, vm = self.medidor.calibrar_color(self.hilo.ultimo_frame, x, y)
        self.barra.showMessage(f"Color calibrado H={hm} S={sm} V={vm}; eje del chorro a "
                               f"{self.medidor.cfg.offset_chorro_mm:.0f} mm del poste", 5000)
        self.chk_calibrar.setChecked(False)

    def _cuadro(self, img, r):
        self.video.mostrar(img)
        txt = f"{self.hilo.fps:4.1f} fps | vision {r.t_proceso_ms:4.1f} ms | "
        txt += "marcadores OK" if r.marcadores_vistos else "SIN marcadores"
        txt += f" | pelota {r.altura_mm / 10:.1f} cm" if r.pelota_ok else " | pelota NO detectada"
        self.lbl_info.setText(txt)

    def guardar_config(self):
        c = self.nucleo.cfg["camara"]
        c["indice"] = self.spn_cam.value()
        c["exposicion_auto"] = self.chk_expo.isChecked()
        c["exposicion"] = self.spn_expo.value()
        cfg_real = getattr(self, "_cfg_real", None) or self.medidor.cfg
        if getattr(self, "_cfg_real", None) is not None or not self.nucleo.cfg.get("simulacion"):
            self.nucleo.cfg["vision"] = cfg_real.a_dict()

    def finalizar(self):
        self.guardar_config()
        self.hilo.detener()
