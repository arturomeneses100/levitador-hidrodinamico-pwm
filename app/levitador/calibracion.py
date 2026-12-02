"""
calibracion.py - Curvas de calibracion del levitador.

Dos curvas independientes:

1. CurvaAltura (por BOMBA):  voltaje en la bomba  <->  altura de la pelota.
   - Modelo fisico:  h = a * (V - V0)^2   para V > V0
     (la altura del chorro crece con el cuadrado de la velocidad del agua y la
     velocidad de la bomba es aproximadamente proporcional al voltaje).
   - Con 2 puntos se usa el modelo ajustado. Con 3 o mas puntos, dentro del
     rango medido se interpola con PCHIP (curva monotona, sin oscilaciones) y
     fuera del rango se extrapola con el modelo, marcando "no validado".

2. CurvaEtapa (por HARDWARE): PWM (potencia 0..1023) <-> voltaje de salida.
   - Buck XL4016 con inyeccion en FB: aproximadamente lineal.
   - Se puede autocalibrar con el sensor de voltaje (AN0).

PerfilBomba guarda la curva de altura, los limites y las rampas sugeridas de
una bomba en un archivo JSON (carpeta perfiles/).
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field, asdict
from datetime import datetime

import numpy as np


# ===========================================================================
#  Interpolacion monotona PCHIP (Fritsch-Carlson), sin depender de scipy
# ===========================================================================
def _pchip_pendientes(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    n = len(x)
    h = np.diff(x)
    delta = np.diff(y) / h
    d = np.zeros(n)
    if n == 2:
        d[:] = delta[0]
        return d
    for k in range(1, n - 1):
        if delta[k - 1] * delta[k] <= 0:
            d[k] = 0.0
        else:
            w1 = 2 * h[k] + h[k - 1]
            w2 = h[k] + 2 * h[k - 1]
            d[k] = (w1 + w2) / (w1 / delta[k - 1] + w2 / delta[k])

    def extremo(h0, h1, del0, del1):
        dd = ((2 * h0 + h1) * del0 - h0 * del1) / (h0 + h1)
        if np.sign(dd) != np.sign(del0):
            dd = 0.0
        elif np.sign(del0) != np.sign(del1) and abs(dd) > abs(3 * del0):
            dd = 3 * del0
        return dd

    d[0] = extremo(h[0], h[1], delta[0], delta[1])
    d[-1] = extremo(h[-1], h[-2], delta[-1], delta[-2])
    return d


def pchip(x, y, xq):
    """Evalua el interpolante PCHIP en xq (x estrictamente creciente)."""
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    xq_arr = np.atleast_1d(np.asarray(xq, float))
    d = _pchip_pendientes(x, y)
    idx = np.clip(np.searchsorted(x, xq_arr) - 1, 0, len(x) - 2)
    x0, x1 = x[idx], x[idx + 1]
    y0, y1 = y[idx], y[idx + 1]
    d0, d1 = d[idx], d[idx + 1]
    hh = x1 - x0
    t = (xq_arr - x0) / hh
    h00 = (1 + 2 * t) * (1 - t) ** 2
    h10 = t * (1 - t) ** 2
    h01 = t * t * (3 - 2 * t)
    h11 = t * t * (t - 1)
    r = h00 * y0 + h10 * hh * d0 + h01 * y1 + h11 * hh * d1
    return r if np.ndim(xq) else float(r[0])


# ===========================================================================
#  Curva voltaje <-> altura (bomba)
# ===========================================================================
@dataclass
class Punto:
    v: float                 # voltaje en la bomba [V]
    h_cm: float              # altura de la pelota [cm]
    nota: str = ""
    fecha: str = ""
    medido_v: bool = False   # True si el voltaje fue MEDIDO (sensor/multimetro)


class CurvaAltura:
    def __init__(self, puntos: list[Punto] | None = None, metodo: str = "auto"):
        self.puntos: list[Punto] = list(puntos or [])
        self.metodo = metodo           # "auto", "modelo" o "interpolacion"
        self.a = None                  # modelo h = a (V - V0)^2
        self.v0 = None
        self.recalcular()

    # ------------------------------------------------------------ datos
    def agregar(self, v: float, h_cm: float, nota: str = "", medido_v: bool = False):
        self.puntos.append(Punto(float(v), float(h_cm), nota,
                                 datetime.now().strftime("%Y-%m-%d %H:%M"), medido_v))
        self.recalcular()

    def eliminar(self, i: int):
        del self.puntos[i]
        self.recalcular()

    def _agrupados(self):
        """Promedia puntos con la misma altura o el mismo voltaje (repeticiones)."""
        pts = sorted(self.puntos, key=lambda p: p.v)
        grupos: list[list[Punto]] = []
        for p in pts:
            if grupos and (abs(p.v - grupos[-1][-1].v) < 0.02 or abs(p.h_cm - grupos[-1][-1].h_cm) < 0.05):
                grupos[-1].append(p)
            else:
                grupos.append([p])
        v = np.array([np.mean([p.v for p in g]) for g in grupos])
        h = np.array([np.mean([p.h_cm for p in g]) for g in grupos])
        return v, h

    def recalcular(self):
        self.a = self.v0 = None
        validos = [p for p in self.puntos if p.h_cm > 0]
        if len(validos) >= 2:
            v = np.array([p.v for p in validos])
            s = np.sqrt(np.array([p.h_cm for p in validos]))
            # sqrt(h) = b*V + c  ->  a = b^2, V0 = -c/b
            b, c = np.polyfit(v, s, 1)
            if b > 0:
                self.a = float(b * b)
                self.v0 = float(-c / b)

    # ------------------------------------------------------------ propiedades
    @property
    def n(self) -> int:
        return len(self.puntos)

    @property
    def rango_validado(self) -> tuple[float, float] | None:
        if not self.puntos:
            return None
        hs = [p.h_cm for p in self.puntos]
        return min(hs), max(hs)

    @property
    def metodo_efectivo(self) -> str:
        if self.metodo == "modelo":
            return "modelo"
        if self.metodo == "interpolacion" and self.n >= 2:
            return "interpolacion"
        v, _ = self._agrupados() if self.n else (np.array([]), None)
        return "interpolacion" if len(v) >= 3 else "modelo"

    def monotona(self) -> bool:
        v, h = self._agrupados()
        return bool(np.all(np.diff(h) > 0)) if len(v) >= 2 else True

    def calidad(self) -> dict:
        """Error del modelo fisico en cada punto (para mostrar al usuario)."""
        if self.a is None:
            return {"rms_cm": None, "max_cm": None}
        err = [self.altura_modelo(p.v) - p.h_cm for p in self.puntos]
        return {"rms_cm": float(np.sqrt(np.mean(np.square(err)))), "max_cm": float(np.max(np.abs(err)))}

    # ------------------------------------------------------------ modelo
    def altura_modelo(self, v: float) -> float:
        if self.a is None or v <= self.v0:
            return 0.0
        return self.a * (v - self.v0) ** 2

    def voltaje_modelo(self, h_cm: float) -> float:
        if self.a is None:
            raise ValueError("La curva necesita al menos 2 puntos con altura > 0")
        return self.v0 + math.sqrt(max(0.0, h_cm) / self.a)

    # ------------------------------------------------------------ consultas
    def voltaje_para(self, h_cm: float) -> tuple[float, bool]:
        """Voltaje estimado para una altura. Regresa (V, dentro_del_rango_validado)."""
        if self.a is None:
            raise ValueError("La curva necesita al menos 2 puntos con altura > 0")
        hmin, hmax = self.rango_validado
        dentro = hmin - 1e-9 <= h_cm <= hmax + 1e-9
        if self.metodo_efectivo == "modelo":
            return self.voltaje_modelo(h_cm), dentro
        v, h = self._agrupados()
        orden = np.argsort(h)
        h, v = h[orden], v[orden]
        if dentro:
            return float(pchip(h, v, h_cm)), True
        # Extrapolacion: modelo fisico desplazado para que sea continuo en el borde
        borde = 0 if h_cm < h[0] else -1
        desplazamiento = v[borde] - self.voltaje_modelo(h[borde])
        return self.voltaje_modelo(h_cm) + desplazamiento, False

    def altura_para(self, v_bomba: float) -> float:
        """Altura esperada para un voltaje (inversa; para graficas y simulacion)."""
        if self.a is None:
            return 0.0
        if self.metodo_efectivo == "modelo":
            return self.altura_modelo(v_bomba)
        v, h = self._agrupados()
        if v[0] <= v_bomba <= v[-1]:
            return float(pchip(v, h, v_bomba))
        borde = 0 if v_bomba < v[0] else -1
        return max(0.0, self.altura_modelo(v_bomba) + (h[borde] - self.altura_modelo(v[borde])))

    def curva(self, h_desde=0.0, h_hasta=35.0, n=120):
        """Puntos (h, V) para graficar, con bandera de validado."""
        hs = np.linspace(max(0.5, h_desde), h_hasta, n)
        out = [self.voltaje_para(float(x)) for x in hs]
        return hs, np.array([o[0] for o in out]), np.array([o[1] for o in out])

    def a_lista(self) -> list[dict]:
        return [asdict(p) for p in self.puntos]


# ===========================================================================
#  Curva PWM <-> voltaje (etapa de potencia)
# ===========================================================================
def buck_teorico(pwm: float, r1=10000.0, r2=1100.0, rinj=4900.0, vref=1.25, vdd=5.0,
                 invertir=True) -> float:
    """Voltaje de salida del buck con inyeccion de corriente en FB."""
    duty = (1023 - pwm) if invertir else pwm
    vc = vdd * duty / 1023.0
    return max(vref, vref + r1 * (vref / r2 + (vref - vc) / rinj))


class CurvaEtapa:
    """Relacion PWM (potencia) -> voltaje en la bomba, por tramos lineales."""

    def __init__(self, puntos: list[tuple[float, float]] | None = None, tipo: str = "buck",
                 v_entrada: float = 24.0, origen: str = "teorica"):
        self.tipo = tipo                 # "buck" o "directo"
        self.v_entrada = v_entrada
        self.origen = origen             # "teorica" o "medida AAAA-MM-DD"
        if puntos:
            self.puntos = sorted((float(p), float(v)) for p, v in puntos)
        elif tipo == "directo":
            self.puntos = [(0.0, 0.0), (1023.0, v_entrada)]
        else:
            self.puntos = [(float(p), buck_teorico(p)) for p in (0, 1023)]

    @property
    def regulada(self) -> bool:
        """False en modo directo: el 'voltaje' es solo un promedio del PWM."""
        return self.tipo == "buck"

    def _xy(self):
        p = np.array([q[0] for q in self.puntos])
        v = np.array([q[1] for q in self.puntos])
        return p, v

    def v_para_pwm(self, pwm: float) -> float:
        p, v = self._xy()
        if len(p) == 1:
            return float(v[0])
        if pwm <= p[0]:
            return float(v[0] + (pwm - p[0]) * (v[1] - v[0]) / (p[1] - p[0]))
        if pwm >= p[-1]:
            return float(v[-1] + (pwm - p[-1]) * (v[-1] - v[-2]) / (p[-1] - p[-2]))
        return float(np.interp(pwm, p, v))

    def pwm_para_v(self, volts: float) -> float:
        p, v = self._xy()
        # se fuerza monotonia (el ruido de medicion puede romperla)
        v = np.maximum.accumulate(v)
        if volts <= v[0]:
            return float(p[0] + (volts - v[0]) * (p[1] - p[0]) / max(1e-9, v[1] - v[0]))
        if volts >= v[-1]:
            return float(p[-1] + (volts - v[-1]) * (p[-1] - p[-2]) / max(1e-9, v[-1] - v[-2]))
        return float(np.interp(volts, v, p))

    @property
    def v_min(self) -> float:
        return self.v_para_pwm(0)

    def v_max(self, pwm_max: int = 1023) -> float:
        return self.v_para_pwm(pwm_max)

    def a_dict(self) -> dict:
        return {"tipo": self.tipo, "v_entrada": self.v_entrada, "origen": self.origen,
                "puntos": [list(q) for q in self.puntos]}

    @classmethod
    def de_dict(cls, d: dict) -> "CurvaEtapa":
        return cls([tuple(q) for q in d.get("puntos", [])] or None, d.get("tipo", "buck"),
                   d.get("v_entrada", 24.0), d.get("origen", "teorica"))


# ===========================================================================
#  Perfil de bomba
# ===========================================================================
@dataclass
class PerfilBomba:
    nombre: str = "QWORK DC40 12V 800 L/h 5 m"
    descripcion: str = ""
    v_nominal: float = 12.0
    v_max: float = 15.0              # limite de seguridad del perfil
    v_arranque: float = 7.5          # por debajo la bomba no gira
    h_min_ui: float = 10.0
    h_max_ui: float = 30.0
    metodo: str = "auto"
    rampa_sub: int = 2               # cuentas por paso
    rampa_baj: int = 4
    rampa_t: int = 20                # ms
    puntos: list = field(default_factory=list)
    archivo: str = ""

    def curva(self) -> CurvaAltura:
        return CurvaAltura([Punto(**p) for p in self.puntos], self.metodo)

    def guardar_curva(self, curva: CurvaAltura):
        self.puntos = curva.a_lista()
        self.metodo = curva.metodo

    def a_dict(self) -> dict:
        d = asdict(self)
        d.pop("archivo", None)
        return d

    @classmethod
    def de_dict(cls, d: dict, archivo: str = "") -> "PerfilBomba":
        campos = {k: v for k, v in d.items() if k in cls.__dataclass_fields__ and k != "archivo"}
        p = cls(**campos)
        p.archivo = archivo
        return p

    def guardar(self, ruta: str | None = None):
        ruta = ruta or self.archivo
        if not ruta:
            raise ValueError("Falta la ruta del perfil")
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(self.a_dict(), f, indent=2, ensure_ascii=False)
        self.archivo = ruta

    @classmethod
    def cargar(cls, ruta: str) -> "PerfilBomba":
        with open(ruta, encoding="utf-8") as f:
            return cls.de_dict(json.load(f), ruta)


def listar_perfiles(carpeta: str) -> list[str]:
    if not os.path.isdir(carpeta):
        return []
    return sorted(os.path.join(carpeta, f) for f in os.listdir(carpeta) if f.endswith(".json"))


# ===========================================================================
#  Estimacion: altura -> voltaje -> PWM, con validaciones
# ===========================================================================
@dataclass
class Estimacion:
    h_cm: float
    v_est: float | None = None
    pwm_est: int | None = None
    validado: bool = False          # dentro del rango experimental medido
    enviable: bool = False          # pasa todos los limites de seguridad
    avisos: list = field(default_factory=list)
    metodo: str = ""


def estimar(h_cm: float, perfil: PerfilBomba, curva: CurvaAltura, etapa: CurvaEtapa,
            pwm_max: int = 1023) -> Estimacion:
    e = Estimacion(h_cm=h_cm)
    try:
        v, dentro = curva.voltaje_para(h_cm)
    except ValueError as ex:
        e.avisos.append(str(ex))
        return e
    e.v_est = v
    e.validado = dentro
    e.metodo = curva.metodo_efectivo
    e.enviable = True
    rv = curva.rango_validado
    if not dentro:
        e.avisos.append(f"Fuera del rango experimental validado ({rv[0]:.1f}-{rv[1]:.1f} cm): "
                        "estimacion extrapolada con el modelo fisico, no garantizada.")
    if v > perfil.v_max:
        e.enviable = False
        e.avisos.append(f"Requiere {v:.2f} V, mas que el limite del perfil ({perfil.v_max:.2f} V). "
                        "No se enviara: la bomba probablemente no alcanza esa altura.")
    if v < perfil.v_arranque:
        e.avisos.append(f"{v:.2f} V esta por debajo del voltaje de arranque de la bomba "
                        f"({perfil.v_arranque:.2f} V): puede no girar.")
    if v > perfil.v_nominal:
        e.avisos.append(f"Sobre el voltaje nominal de la bomba ({perfil.v_nominal:.1f} V): "
                        "vigila la temperatura y no la dejes asi mucho tiempo.")
    pwm = etapa.pwm_para_v(v)
    e.pwm_est = int(round(pwm))
    if pwm > pwm_max + 0.5:
        e.enviable = False
        e.avisos.append(f"La etapa de potencia no entrega {v:.2f} V con PWM <= {pwm_max} "
                        f"(maximo {etapa.v_max(pwm_max):.2f} V).")
    if pwm < 0:
        e.pwm_est = 0
        e.avisos.append(f"La etapa no baja a {v:.2f} V (minimo {etapa.v_min:.2f} V).")
    if not etapa.regulada:
        e.avisos.append("Etapa en modo DIRECTO: el voltaje es un promedio del PWM, no un voltaje regulado.")
    return e
