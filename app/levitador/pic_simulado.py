"""
pic_simulado.py - Replica en Python de firmware/levitador_pwm.c + modelo fisico.

Sirve para el MODO SIMULACION de la aplicacion (sin hardware) y para las
pruebas. La logica (estados, rampas, protecciones, protocolo con checksum y
aritmetica entera del ADC) es la misma que la del firmware; la prueba
pruebas/test_firmware_vs_simulado.py compara ambos.
"""
from __future__ import annotations

import math
import random
import time

from .protocolo import checksum

EST_PARO, EST_ACTIVO, EST_FALLA = 0, 1, 2
ERR_NINGUNO, ERR_SIN_ENLACE, ERR_SOBREVOLTAJE, ERR_SOBRECORRIENTE, ERR_PARO_BOTON, ERR_PARO_PC = range(6)
ER_DESCONOCIDO, ER_CHECKSUM, ER_NO_PERMITIDO = 1, 2, 3
VERSION_FW = "2.0"


def _cdiv(a: int, b: int) -> int:
    """Division entera como en C (trunca hacia cero)."""
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b >= 0) else -q


# ===========================================================================
#  Hardware simulado: etapa de potencia + bomba + pelota
# ===========================================================================
class HardwareSimulado:
    """Buck XL4016 con inyeccion en FB (o PWM directo) + bomba + chorro + pelota.

    La curva REAL de la bomba simulada es parecida, pero no igual, a la de
    calibracion inicial, para que en la modalidad B se vea la diferencia entre
    la altura estimada y la medida.
    """

    def __init__(self, a=0.47, v0=6.9, v_arranque=7.5, tau_bomba=0.35, tau_pelota=0.25,
                 ruido_mm=1.5, v_entrada_directo=15.0, semilla=None):
        self.a, self.v0, self.v_arranque = a, v0, v_arranque
        self.tau_bomba, self.tau_pelota = tau_bomba, tau_pelota
        self.ruido_mm = ruido_mm
        self.v_entrada_directo = v_entrada_directo
        self.rng = random.Random(semilla)
        self.duty_hw = 1023
        self.en = False
        self.invertir = True
        self.v_extra = 0.0           # para simular fallas de sobrevoltaje
        self.v_efectiva = 0.0        # "velocidad" de la bomba expresada en volts
        self.h_mm = 0.0

    def v_salida(self) -> float:
        """Voltaje en la salida de la etapa (donde mide el divisor)."""
        if self.invertir:
            vc = 5.0 * self.duty_hw / 1023.0
            v = 1.25 + 10000.0 * (1.25 / 1100.0 + (1.25 - vc) / 4900.0)
            return max(1.25, v) + self.v_extra
        return self.v_entrada_directo * self.duty_hw / 1023.0 + self.v_extra

    def v_bomba(self) -> float:
        return self.v_salida() if self.en else 0.0

    def i_bomba(self) -> float:
        v = self.v_bomba()
        return 0.11 * v if v > self.v_arranque * 0.8 else 0.02 * v

    def altura_equilibrio_mm(self, v: float) -> float:
        if v < self.v_arranque or v <= self.v0:
            return 0.0
        return 10.0 * self.a * (v - self.v0) ** 2

    def avanzar(self, dt: float):
        pasos = max(1, int(dt / 0.005))
        h = dt / pasos
        for _ in range(pasos):
            self.v_efectiva += (self.v_bomba() - self.v_efectiva) * h / self.tau_bomba
            objetivo = self.altura_equilibrio_mm(self.v_efectiva)
            self.h_mm += (objetivo - self.h_mm) * h / self.tau_pelota
        self.h_mm = max(0.0, self.h_mm)

    def altura_medida_mm(self) -> float:
        return max(0.0, self.h_mm + self.rng.gauss(0, self.ruido_mm))

    def adc(self, canal: int) -> int:
        if canal == 0:
            v = self.v_salida() / 4.3
        else:
            v = 2.5 + 0.185 * self.i_bomba()
        return max(0, min(1023, int(v / 5.0 * 1023.0 + 0.5)))


# ===========================================================================
#  PIC simulado
# ===========================================================================
class PICSimulado:
    def __init__(self, hw: HardwareSimulado | None = None, reloj_ms=None):
        self.hw = hw or HardwareSimulado()
        self.reloj_ms = reloj_ms or (lambda: int(time.monotonic() * 1000))
        # parametros (mismos valores por defecto que el firmware)
        self.rampa_sub, self.rampa_baj, self.rampa_t = 2, 4, 20
        self.pwm_max, self.pwm_arranque = 1023, 0
        self.invertir, self.frec = 1, 0
        self.t_enlace, self.t_telem = 500, 100
        self.modo_pot, self.kv = 0, 2.0
        self.sensor_v, self.ratio_v, self.v_max_mv = 0, 4300, 15500
        self.sensor_i, self.i_offset, self.i_sens, self.i_max_ma = 0, 512, 185, 2500
        self.cal_etapa = 0
        # estado
        self.estado, self.error = EST_PARO, ERR_NINGUNO
        self.pwm_obj = self.pwm_apl = 0
        self.pwm_obj_f = 0.0
        self.v_obj_mv = self.h_obj_mm = 0
        self.v_med_mv = self.i_med_ma = -1
        self.adc_v_f = self.adc_i_f = 0
        self.adc_listo = 0
        self.cnt_v = self.cnt_i = 0
        self.en_bomba = 0
        ahora = self.reloj_ms()
        self.t_ult_msg = self.t_ult_rampa = self.t_ult_telem = self.t_ult_adc = ahora
        self.salida: list[str] = []
        self._buf = ""
        self._tx(f"I,LEVITADOR-PWM,{VERSION_FW}")
        self._config()
        self.actualizar_salida()

    # ------------------------------------------------------------ salida serie
    def _tx(self, texto: str):
        self.salida.append(f"{texto}*{checksum(texto)}")

    def _ok(self, cmd: str, valor: int):
        self._tx(f"OK,{cmd},{valor}")

    def _er(self, cod: int, cmd: str):
        self._tx(f"ER,{cod},{cmd}")

    def _telemetria(self):
        self._tx(f"T,{self.estado},{self.error},{self.pwm_obj},{self.pwm_apl},{self.v_med_mv},"
                 f"{self.i_med_ma},{self.h_obj_mm},{self.modo_pot},{self.v_obj_mv},{self.en_bomba}")
        self.t_ult_telem = self.reloj_ms()

    def _config(self):
        self._tx(f"C,{self.rampa_sub},{self.rampa_baj},{self.rampa_t},{self.pwm_max},{self.pwm_arranque},"
                 f"{self.invertir},{self.frec},{self.t_enlace},{self.t_telem},{self.modo_pot},{self.kv:5.3f}")
        self._tx(f"S,{self.sensor_v},{self.ratio_v},{self.v_max_mv},{self.sensor_i},{self.i_offset},"
                 f"{self.i_sens},{self.i_max_ma},{self.cal_etapa}")

    # ------------------------------------------------------------ potencia
    def actualizar_salida(self):
        self.pwm_apl = max(0, min(1023, self.pwm_apl))
        self.en_bomba = int(self.estado == EST_ACTIVO and self.pwm_apl > 0 and not self.cal_etapa)
        hw = (1023 - self.pwm_apl) if self.invertir else self.pwm_apl
        self.hw.duty_hw = hw
        self.hw.invertir = bool(self.invertir)
        self.hw.en = bool(self.en_bomba)

    def _apagar_todo(self):
        self.pwm_apl = self.pwm_obj = 0
        self.pwm_obj_f = 0.0
        self.v_obj_mv = 0
        self.actualizar_salida()

    def _falla(self, cod: int):
        self.estado, self.error = EST_FALLA, cod
        self._apagar_todo()
        nombre = {ERR_SIN_ENLACE: "FALLA_SIN_ENLACE", ERR_SOBREVOLTAJE: "FALLA_SOBREVOLTAJE",
                  ERR_SOBRECORRIENTE: "FALLA_SOBRECORRIENTE"}.get(cod)
        if nombre:
            self._tx(f"E,{nombre}")
        self._telemetria()

    def _paro(self, cod: int):
        self.estado, self.error = EST_PARO, cod
        self._apagar_todo()
        self._telemetria()

    def boton_paro(self):
        self._paro(ERR_PARO_BOTON)
        self._tx("E,PARO_BOTON")

    def _paso_rampa(self):
        if self.estado != EST_ACTIVO:
            self.pwm_apl = 0
            self.actualizar_salida()
            return
        if self.modo_pot == 1 and self.sensor_v and self.adc_listo:
            if self.v_obj_mv <= 0:
                self.pwm_obj_f = 0.0
            else:
                dv = (self.v_obj_mv - self.v_med_mv) / 1000.0
                self.pwm_obj_f = min(float(self.pwm_max), max(0.0, self.pwm_obj_f + self.kv * dv))
            self.pwm_obj = int(self.pwm_obj_f)
        obj = min(self.pwm_max, max(0, self.pwm_obj))
        if self.pwm_apl < obj:
            if self.pwm_apl == 0 and self.pwm_arranque > 0:
                self.pwm_apl = min(self.pwm_arranque, obj)
            else:
                self.pwm_apl = min(obj, self.pwm_apl + self.rampa_sub)
        elif self.pwm_apl > obj:
            self.pwm_apl = max(obj, self.pwm_apl - self.rampa_baj)
            if obj == 0 and self.pwm_apl < self.pwm_arranque:
                self.pwm_apl = 0
        self.actualizar_salida()

    def _medir(self):
        if self.sensor_v:
            a = self.hw.adc(0)
            self.adc_v_f = a * 16 if not self.adc_listo else self.adc_v_f + a - _cdiv(self.adc_v_f, 16)
            mv = _cdiv(_cdiv(self.adc_v_f, 16) * 5000, 1023)
            self.v_med_mv = _cdiv(mv * self.ratio_v, 1000)
        else:
            self.v_med_mv = -1
        if self.sensor_i:
            a = self.hw.adc(1)
            self.adc_i_f = a * 16 if not self.adc_listo else self.adc_i_f + a - _cdiv(self.adc_i_f, 16)
            mv = _cdiv((_cdiv(self.adc_i_f, 16) - self.i_offset) * 5000, 1023)
            self.i_med_ma = abs(_cdiv(mv * 1000, self.i_sens))
        else:
            self.i_med_ma = -1
        self.adc_listo = 1
        if self.estado == EST_ACTIVO:
            if self.sensor_v and self.v_med_mv > self.v_max_mv:
                self.cnt_v += 1
                if self.cnt_v >= 3:
                    self._falla(ERR_SOBREVOLTAJE)
            else:
                self.cnt_v = 0
            if self.estado == EST_ACTIVO and self.sensor_i and self.i_med_ma > self.i_max_ma:
                self.cnt_i += 1
                if self.cnt_i >= 3:
                    self._falla(ERR_SOBRECORRIENTE)
            else:
                self.cnt_i = 0

    # ------------------------------------------------------------ comandos
    @staticmethod
    def _entero(s: str) -> int:
        """atoi32: digitos iniciales con signo; si no hay, 0."""
        s = s.strip()
        i, signo = 0, 1
        if s[:1] in "+-" and s[:1]:
            signo = -1 if s[0] == "-" else 1
            i = 1
        j = i
        while j < len(s) and s[j].isdigit():
            j += 1
        return signo * int(s[i:j]) if j > i else 0

    @staticmethod
    def _real(s: str) -> float:
        try:
            return float(s)
        except ValueError:
            num = ""
            for ch in s:
                if ch.isdigit() or ch in ".-+":
                    num += ch
                else:
                    break
            try:
                return float(num)
            except ValueError:
                return 0.0

    def _linea(self, s: str):
        if "*" in s:
            texto, resto = s.split("*", 1)
            if resto[:2].upper() != checksum(texto) or len(resto) < 2:
                self._er(ER_CHECKSUM, (texto + "  ")[:2])
                return
            s = texto
        self.t_ult_msg = self.reloj_ms()
        if len(s) < 2:
            return
        cmd, arg = s[:2], s[2:]
        n = self._entero(arg)
        lim = lambda v, a, b: max(a, min(b, v))
        activo = self.estado == EST_ACTIVO

        if cmd == "KA":
            return
        if cmd == "AR":
            self.estado, self.error = EST_ACTIVO, ERR_NINGUNO
            self.cnt_v = self.cnt_i = 0
            self.pwm_obj = self.pwm_apl = 0
            self.pwm_obj_f = 0.0
            self.v_obj_mv = 0
            self.actualizar_salida()
            n = 1
        elif cmd == "PA":
            self._paro(ERR_PARO_PC)
            n = 0
        elif cmd == "DE":
            self.pwm_obj, self.pwm_obj_f, self.v_obj_mv = 0, 0.0, 0
            n = 0
        elif cmd == "PW":
            n = lim(n, 0, self.pwm_max)
            if not activo:
                return self._er(ER_NO_PERMITIDO, cmd)
            self.pwm_obj, self.pwm_obj_f = n, float(n)
        elif cmd == "VT":
            n = lim(n, 0, self.v_max_mv)
            if not activo:
                return self._er(ER_NO_PERMITIDO, cmd)
            self.v_obj_mv = n
            if n == 0:
                self.pwm_obj, self.pwm_obj_f = 0, 0.0
        elif cmd == "HT":
            n = lim(n, 0, 2000); self.h_obj_mm = n
        elif cmd == "RU":
            n = lim(n, 1, 1023); self.rampa_sub = n
        elif cmd == "RD":
            n = lim(n, 1, 1023); self.rampa_baj = n
        elif cmd == "RT":
            n = lim(n, 5, 1000); self.rampa_t = n
        elif cmd == "LX":
            n = lim(n, 0, 1023); self.pwm_max = n
            self.pwm_obj = min(self.pwm_obj, self.pwm_max)
        elif cmd == "LN":
            n = lim(n, 0, 1023); self.pwm_arranque = n
        elif cmd == "IV":
            if activo:
                return self._er(ER_NO_PERMITIDO, cmd)
            n = lim(n, 0, 1); self.invertir = n; self.actualizar_salida()
        elif cmd == "FQ":
            if activo:
                return self._er(ER_NO_PERMITIDO, cmd)
            n = lim(n, 0, 2); self.frec = n
        elif cmd == "TO":
            n = lim(n, 100, 5000); self.t_enlace = n
        elif cmd == "TP":
            n = lim(n, 20, 2000); self.t_telem = n
        elif cmd == "MD":
            n = lim(n, 0, 1)
            if n == 1 and not self.sensor_v:
                return self._er(ER_NO_PERMITIDO, cmd)
            self.modo_pot = n
            self.pwm_obj_f = float(self.pwm_obj)
        elif cmd == "KV":
            self.kv = min(50.0, max(0.0, self._real(arg)))
            n = int(self.kv * 1000.0)
        elif cmd == "SV":
            n = lim(n, 0, 1); self.sensor_v = n; self.adc_listo = 0
            if not n:
                self.modo_pot, self.v_med_mv = 0, -1
        elif cmd == "RV":
            n = lim(n, 1000, 20000); self.ratio_v = n
        elif cmd == "VX":
            n = lim(n, 1000, 30000); self.v_max_mv = n
        elif cmd == "SI":
            n = lim(n, 0, 1); self.sensor_i = n; self.adc_listo = 0
            if not n:
                self.i_med_ma = -1
        elif cmd == "IO":
            n = lim(n, 0, 1023); self.i_offset = n
        elif cmd == "IS":
            n = lim(n, 10, 2000); self.i_sens = n
        elif cmd == "IX":
            n = lim(n, 100, 10000); self.i_max_ma = n
        elif cmd == "CE":
            n = lim(n, 0, 1); self.cal_etapa = n; self.actualizar_salida()
        elif cmd == "CF":
            return self._config()
        elif cmd == "ST":
            return self._telemetria()
        elif cmd == "ID":
            return self._tx(f"I,LEVITADOR-PWM,{VERSION_FW}")
        else:
            return self._er(ER_DESCONOCIDO, cmd)
        self._ok(cmd, n)

    # ------------------------------------------------------------ interfaz tipo puerto
    def escribir(self, texto: str):
        self._buf += texto
        while True:
            pos = [p for p in (self._buf.find("\n"), self._buf.find("\r")) if p >= 0]
            if not pos:
                break
            p = min(pos)
            linea, self._buf = self._buf[:p], self._buf[p + 1:]
            if linea:
                self._linea(linea[:31])

    def tick(self):
        """Equivale a una vuelta del ciclo principal del firmware."""
        ahora = self.reloj_ms()
        if self.estado == EST_ACTIVO and ahora - self.t_ult_msg > self.t_enlace:
            self._falla(ERR_SIN_ENLACE)
        if ahora - self.t_ult_adc >= 10:
            self.t_ult_adc = ahora
            self._medir()
        if ahora - self.t_ult_rampa >= self.rampa_t:
            self.t_ult_rampa = ahora
            self._paso_rampa()
        if ahora - self.t_ult_telem >= self.t_telem:
            self._telemetria()

    def leer_lineas(self) -> list[str]:
        out, self.salida = self.salida, []
        return out
