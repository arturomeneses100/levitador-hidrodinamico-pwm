"""
camara_simulada.py - Webcam sintetica para la modalidad B en simulacion.

Dibuja el montaje recomendado (fondo negro, poste con ArUco ID0 a 0 mm e
ID1 a 400 mm, boquilla, chorro, gotas y pelota naranja) a partir de la altura
del HardwareSimulado. Entrega cuadros de 480x640 ya "derechos" (rotacion 0).
"""
from __future__ import annotations

import threading
import time

import cv2
import numpy as np

from .vision import generar_marcador


class CamaraSimulada:
    ANCHO, ALTO = 480, 640

    def __init__(self, hw, px_por_mm: float = 1.2, distancia_mm: float = 400.0):
        self.hw = hw
        self.k = px_por_mm
        self.dist = distancia_mm
        self.y0 = 580                          # nivel de la boquilla
        self.x_poste = 110
        self.x_chorro = int(self.x_poste + 150 * self.k)
        self.rng = np.random.default_rng(2)
        self._fondo = self._crear_fondo()
        self._t = time.monotonic()
        self.lock = threading.Lock()

    def _crear_fondo(self):
        img = np.full((self.ALTO, self.ANCHO, 3), 16, np.uint8)
        cv2.rectangle(img, (self.x_poste - 5, 10), (self.x_poste + 5, self.ALTO), (45, 45, 45), -1)
        lado = int(60 * self.k)
        borde = int(8 * self.k)
        for id_m, alt in ((0, 0.0), (1, self.dist)):
            cy = int(self.y0 - alt * self.k)
            x0, y0 = self.x_poste - lado // 2, cy - lado // 2
            cv2.rectangle(img, (x0 - borde, y0 - borde), (x0 + lado + borde, y0 + lado + borde), (235, 235, 235), -1)
            img[y0:y0 + lado, x0:x0 + lado] = cv2.cvtColor(generar_marcador(id_m, lado), cv2.COLOR_GRAY2BGR)
        cv2.rectangle(img, (self.x_chorro - 4, self.y0), (self.x_chorro + 4, self.ALTO), (30, 30, 30), -1)
        cv2.line(img, (self.x_chorro - 80, self.y0 + 8), (self.x_chorro - 6, self.y0 + 35), (70, 70, 70), 3)
        cv2.line(img, (self.x_chorro + 80, self.y0 + 8), (self.x_chorro + 6, self.y0 + 35), (70, 70, 70), 3)
        return img

    def isOpened(self):
        return True

    def release(self):
        pass

    def set(self, *_):
        return True

    def read(self):
        time.sleep(1 / 30)
        img = self._fondo.copy()
        h = self.hw.h_mm
        r = 25 * self.k
        cx = self.x_chorro + 2.0 * np.sin(time.monotonic() * 6)
        cy = self.y0 - (h + 25) * self.k
        if self.hw.v_efectiva > self.hw.v_arranque:
            capa = img.copy()
            cv2.line(capa, (self.x_chorro, self.y0), (int(cx), int(cy)), (230, 200, 170), 5)
            img = cv2.addWeighted(capa, 0.5, img, 0.5, 0)
            for _ in range(20):
                cv2.circle(img, (int(cx + self.rng.normal(0, 20)), int(cy + self.rng.normal(0, 14))),
                           int(self.rng.integers(1, 3)), (235, 235, 240), -1)
        cv2.circle(img, (int(cx), int(cy)), int(r), (0, 110, 255), -1)
        cv2.circle(img, (int(cx - r / 3), int(cy - r / 3)), int(r / 3), (60, 160, 255), -1)
        ruido = self.rng.normal(0, 4, img.shape).astype(np.int16)
        return True, np.clip(img.astype(np.int16) + ruido, 0, 255).astype(np.uint8)
