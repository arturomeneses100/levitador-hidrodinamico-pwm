"""
nucleo.py - Logica de la aplicacion SIN interfaz grafica.

La GUI solo muestra datos y llama a estos metodos. Asi la logica se puede
probar sin Qt (pruebas/test_nucleo.py) y ambas modalidades comparten
exactamente el mismo codigo, firmware, protocolo, calibracion y seguridad:

  Modalidad A (sin camara):  altura -> curva -> V estimado -> PWM -> PIC
  Modalidad B (con camara):  igual, y ademas la vision mide la altura real.
                             Corrector automatico opcional (apagado).
"""
from __future__ import annotations

import csv
import os
import threading
import time
from collections import deque
from dataclasses import dataclass

from . import config as cfgmod
from .calibracion import CurvaEtapa, Estimacion, PerfilBomba, estimar, listar_perfiles
from .corrector import CorrectorAltura
from .enlace import EnlaceSerial, EnlaceSimulado
from .pic_simulado import HardwareSimulado, PICSimulado
from .protocolo import ERRORES, ERRORES_RESPUESTA, ESTADOS, Telemetria, config_de_lineas

DIR_APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR_PERFILES = os.path.join(DIR_APP, "perfiles")
DIR_REGISTROS = os.path.join(DIR_APP, "registros")

ORDEN_FIRMWARE = ["TO", "TP", "IV", "FQ", "LX", "LN", "SV", "RV", "VX", "SI", "IO", "IS", "IX", "KV", "MD"]


@dataclass
class Aviso:
    t: float
    nivel: str        # "info", "aviso", "error"
    texto: str


class Nucleo:
    def __init__(self, ruta_config: str | None = None):
        self.ruta_config = ruta_config or os.path.join(DIR_APP, "config.json")
        self.cfg = cfgmod.cargar(self.ruta_config)
        self.perfil = self._cargar_perfil(self.cfg["perfil"])
        self.curva = self.perfil.curva()
        self.etapa = CurvaEtapa.de_dict(self.cfg["etapa"])
        self.corrector = CorrectorAltura(self.cfg["corrector"])

        self.enlace = None
        self.estado_enlace = "DESCONECTADO"
        self.tel: Telemetria | None = None
        self.config_pic: dict = {}
        self._lineas_cfg = {"C": None, "S": None}

        self.h_sel = float(self.cfg["h_inicial_cm"])
        self.est_sel: Estimacion = self._estimar(self.h_sel)
        self.h_conf: float | None = None
        self.est_conf: Estimacion | None = None
        self.v_enviado: float | None = None      # voltaje que se pidio (incluye correccion)

        self._lock_vision = threading.Lock()
        self.h_real_mm: float | None = None
        self.t_vision = 0.0                      # ultima vez que se vio la pelota
        self.vision_activa = False               # la camara esta entregando cuadros
        self._aviso_vision = False
        self._t_corrector = 0.0

        self.t0 = time.monotonic()
        self.historial = deque(maxlen=6000)      # ~10 min a 10 Hz
        self.avisos: deque[Aviso] = deque(maxlen=300)
        self.total_avisos = 0
        self._csv = None
        self._csv_w = None
        self.autocal = None

    # ================================================================ perfiles
    def _cargar_perfil(self, nombre: str) -> PerfilBomba:
        ruta = nombre if os.path.isabs(nombre) else os.path.join(DIR_PERFILES, nombre)
        try:
            return PerfilBomba.cargar(ruta)
        except (OSError, ValueError):
            p = PerfilBomba(puntos=[{"v": 11.5, "h_cm": 10.0, "nota": "prueba inicial"},
                                    {"v": 14.25, "h_cm": 25.0, "nota": "prueba inicial"}])
            p.archivo = ruta
            return p

    def perfiles_disponibles(self) -> list[str]:
        return listar_perfiles(DIR_PERFILES)

    def cambiar_perfil(self, ruta: str):
        self.perfil = PerfilBomba.cargar(ruta)
        self.curva = self.perfil.curva()
        self.cfg["perfil"] = os.path.basename(ruta)
        self.cfg["rampas"] = {"RU": self.perfil.rampa_sub, "RD": self.perfil.rampa_baj, "RT": self.perfil.rampa_t}
        self.seleccionar_altura(self.h_sel)
        self._avisar("info", f"Perfil cargado: {self.perfil.nombre}")

    def guardar_perfil(self, ruta: str | None = None):
        self.perfil.guardar_curva(self.curva)
        self.perfil.guardar(ruta)

    def agregar_punto(self, v: float, h_cm: float, nota: str = "", medido_v: bool = False):
        self.curva.agregar(v, h_cm, nota, medido_v)
        self.guardar_perfil()
        self.seleccionar_altura(self.h_sel)

    def eliminar_punto(self, i: int):
        self.curva.eliminar(i)
        self.guardar_perfil()
        self.seleccionar_altura(self.h_sel)

    def guardar_etapa(self):
        self.cfg["etapa"] = self.etapa.a_dict()
        self.guardar_config()

    def guardar_config(self):
        cfgmod.guardar(self.cfg, self.ruta_config)

    # ================================================================ estimacion
    @property
    def pwm_max(self) -> int:
        return int(self.cfg["firmware"]["LX"])

    def _estimar(self, h_cm: float) -> Estimacion:
        return estimar(h_cm, self.perfil, self.curva, self.etapa, self.pwm_max)

    def seleccionar_altura(self, h_cm: float) -> Estimacion:
        """Calcula al instante (sin enviar nada) el voltaje y PWM estimados."""
        self.h_sel = float(h_cm)
        self.est_sel = self._estimar(self.h_sel)
        return self.est_sel

    def v_estimado_aplicado(self) -> float | None:
        """Voltaje CALCULADO a partir del PWM aplicado (no es una medicion)."""
        if self.tel is None:
            return None
        if not self.tel.en:
            return 0.0
        return self.etapa.v_para_pwm(self.tel.pwm_apl)

    def tiempo_rampa(self, desde: int, hasta: int) -> float:
        r = self.cfg["rampas"]
        paso = r["RU"] if hasta > desde else r["RD"]
        return abs(hasta - desde) / max(1, paso) * r["RT"] / 1000.0

    # ================================================================ enlace
    @property
    def conectado(self) -> bool:
        return self.enlace is not None and self.enlace.conectado

    def conectar(self, simulacion: bool, puerto: str = "", enlace=None) -> list[str]:
        """Abre el enlace y envia todos los parametros. Regresa los problemas.
        `enlace` permite inyectar otro enlace (pruebas con el firmware compilado)."""
        self.desconectar()
        if enlace is not None:
            self.enlace = enlace
        elif simulacion:
            pic = PICSimulado(HardwareSimulado())
            self.enlace = EnlaceSimulado(pic)
        else:
            if not puerto:
                raise ValueError("Selecciona un puerto serie")
            self.enlace = EnlaceSerial(puerto)
        self.enlace.abrir()
        self.cfg["simulacion"] = simulacion
        self.cfg["puerto"] = puerto
        self.estado_enlace = "CONECTADO"
        time.sleep(0.15)
        r = self.enlace.enviar_y_confirmar("ID", None, 1.0)
        problemas = []
        if r is None:
            time.sleep(0.2)
            ids = [x for x in self.enlace.respuestas() if x.tipo == "I"]
            if not ids:
                problemas.append("El PIC no respondio a ID (revisa puerto, cable y alimentacion)")
        self.enlace.enviar_y_confirmar("PA", None, 0.5)           # empezar en estado seguro
        problemas += self.sincronizar_parametros()
        self.enlace.enviar("CF")
        self._avisar("info" if not problemas else "aviso",
                     "Conectado" + (" (simulacion)" if simulacion else f" a {puerto}") +
                     ("" if not problemas else f" con {len(problemas)} problema(s)"))
        for p in problemas:
            self._avisar("aviso", p)
        return problemas

    def sincronizar_parametros(self) -> list[str]:
        problemas = []
        fw = self.cfg["firmware"]
        for k in ORDEN_FIRMWARE:
            if k == "MD" and fw.get("MD") == 1 and not fw.get("SV"):
                fw["MD"] = 0
            problemas += self._enviar_param(k, fw[k])
        for k in ("RU", "RD", "RT"):
            problemas += self._enviar_param(k, self.cfg["rampas"][k])
        return problemas

    def _enviar_param(self, cmd, valor) -> list[str]:
        r = self.enlace.enviar_y_confirmar(cmd, valor, 0.5)
        if r is None:
            return [f"{cmd}: sin confirmacion del PIC"]
        if r.tipo == "ER":
            return [f"{cmd}: rechazado ({ERRORES_RESPUESTA.get(int(r.campos[1]), r.campos[1])})"]
        return []

    def desconectar(self):
        if self.enlace is not None:
            self.enlace.cerrar()
            self._avisar("info", "Desconectado (bomba apagada)")
        self.enlace = None
        self.estado_enlace = "DESCONECTADO"
        self.tel = None

    def boton_paro_simulado(self):
        if isinstance(self.enlace, EnlaceSimulado):
            self.enlace.boton_paro()

    # ================================================================ operacion
    def armar(self) -> tuple[bool, str]:
        if not self.conectado:
            return False, "No hay conexion con el PIC"
        r = self.enlace.enviar_y_confirmar("AR", None, 0.5)
        if r is None or r.tipo != "OK":
            return False, "El PIC no confirmo el armado"
        r = self.enlace.enviar_y_confirmar("ST", None, 0.0)   # pide telemetria inmediata
        limite = time.monotonic() + 0.5
        while time.monotonic() < limite and (self.tel is None or self.tel.estado != 1):
            self.procesar()
            time.sleep(0.01)
        self.h_conf = self.est_conf = self.v_enviado = None
        self.corrector.reiniciar()
        self._avisar("info", "Sistema ARMADO: confirma una altura para encender la bomba")
        return True, "Armado"

    def paro(self):
        """Paro de emergencia: inmediato, sin esperar confirmacion."""
        if self.conectado:
            self.enlace.enviar("PA")
            self.enlace.enviar("PA")
        self.h_conf = self.est_conf = self.v_enviado = None
        self._avisar("error", "PARO DE EMERGENCIA")

    def detener(self) -> tuple[bool, str]:
        if not self.conectado:
            return False, "No hay conexion"
        r = self.enlace.enviar_y_confirmar("DE", None, 0.5)
        self.h_conf = self.est_conf = self.v_enviado = None
        self.corrector.reiniciar()
        return (r is not None and r.tipo == "OK"), "Deteniendo con rampa de bajada"

    def confirmar_altura(self, aceptar_no_validado: bool = False) -> tuple[bool, str]:
        """Envia al PIC la referencia de la altura seleccionada."""
        e = self.est_sel
        if not self.conectado:
            return False, "No hay conexion con el PIC"
        if self.tel is None or self.tel.estado != 1:
            return False, "El PIC no esta ACTIVO: pulsa ARMAR primero"
        if not e.enviable or e.v_est is None:
            return False, "Altura no alcanzable con este perfil/etapa: " + " ".join(e.avisos[:1])
        if not e.validado and not aceptar_no_validado:
            return False, "NO_VALIDADO"
        ok = self._enviar_referencia(e.h_cm, e.v_est)
        if not ok:
            return False, "El PIC no confirmo la referencia"
        self.h_conf, self.est_conf = e.h_cm, e
        self.corrector.reiniciar()
        self._avisar("info", f"Referencia enviada: {e.h_cm:.1f} cm -> {e.v_est:.2f} V estimados -> PWM {e.pwm_est}"
                     + ("" if e.validado else " (fuera del rango validado)"))
        return True, "Referencia enviada"

    def _enviar_referencia(self, h_cm: float, v: float) -> bool:
        pwm = int(round(min(self.pwm_max, max(0, self.etapa.pwm_para_v(v)))))
        ok = True
        r = self.enlace.enviar_y_confirmar("HT", int(round(h_cm * 10)), 0.5)
        ok &= r is not None and r.tipo == "OK"
        r = self.enlace.enviar_y_confirmar("PW", pwm, 0.5)          # en lazo V: punto de partida
        ok &= r is not None and r.tipo == "OK"
        if self.cfg["firmware"].get("MD") == 1:
            r = self.enlace.enviar_y_confirmar("VT", int(round(v * 1000)), 0.5)
            ok &= r is not None and r.tipo == "OK"
        if ok:
            self.v_enviado = v
        return ok

    def aplicar_rampas(self, ru: int, rd: int, rt: int) -> list[str]:
        self.cfg["rampas"] = {"RU": int(ru), "RD": int(rd), "RT": int(rt)}
        if not self.conectado:
            return []
        problemas = sum((self._enviar_param(k, v) for k, v in self.cfg["rampas"].items()), [])
        self.enlace.enviar("CF")                       # refresca la configuracion leida del PIC
        return problemas

    def aplicar_param_firmware(self, cmd: str, valor) -> list[str]:
        self.cfg["firmware"][cmd] = valor
        if not self.conectado:
            return []
        problemas = self._enviar_param(cmd, valor)
        self.enlace.enviar("CF")
        return problemas

    # ================================================================ vision
    def medicion_vision(self, h_mm: float | None):
        """Lo llama el hilo de vision en cada cuadro (None = pelota no vista)."""
        with self._lock_vision:
            self.vision_activa = True
            if h_mm is not None:
                self.h_real_mm = h_mm
                self.t_vision = time.monotonic()

    def vision_detenida(self):
        with self._lock_vision:
            self.vision_activa = False
            self.h_real_mm = None

    def vision_ok(self) -> bool:
        lim = self.cfg["seguridad"]["t_falla_vision_s"]
        return self.vision_activa and (time.monotonic() - self.t_vision) <= lim

    # ================================================================ ciclo
    def procesar(self):
        """Llamar periodicamente (cada ~20-50 ms) desde la GUI."""
        ahora = time.monotonic()
        if self.enlace is not None:
            for r in self.enlace.respuestas():
                self._respuesta(r, ahora)
            if self.enlace.conectado:
                lim = self.cfg["seguridad"]["t_sin_respuesta_s"]
                nuevo = "SIN RESPUESTA" if ahora - self.enlace.t_ultima_rx > lim else "CONECTADO"
                if nuevo != self.estado_enlace:
                    self._avisar("error" if nuevo == "SIN RESPUESTA" else "info",
                                 "El PIC no responde (sin telemetria)" if nuevo == "SIN RESPUESTA"
                                 else "Comunicacion restablecida")
                self.estado_enlace = nuevo
            else:
                if self.estado_enlace != "DESCONECTADO":
                    self._avisar("error", "Se perdio el puerto serie")
                self.estado_enlace = "DESCONECTADO"
        if self.cfg["modalidad"] == "B":
            self._vigilar_vision(ahora)
            self._corregir(ahora)
        if self.autocal is not None:
            self.autocal.tick(ahora)

    def _respuesta(self, r, ahora):
        if r.tipo == "T":
            try:
                self.tel = Telemetria.de_campos(r.campos, ahora - self.t0)
            except (ValueError, TypeError):
                return
            self._registrar(self.tel)
            if self.tel.estado != 1 and self.h_conf is not None:
                self.h_conf = self.est_conf = self.v_enviado = None
        elif r.tipo == "ER":
            self._avisar("aviso", f"PIC rechazo {r.campos[2] if len(r.campos) > 2 else '?'}: "
                                  f"{ERRORES_RESPUESTA.get(int(r.campos[1]), r.campos[1])}")
        elif r.tipo == "E":
            texto = r.campos[1] if len(r.campos) > 1 else "?"
            nivel = "error" if ("FALLA" in texto or "PARO" in texto or "ERROR" in texto) else "info"
            self._avisar(nivel, "PIC: " + texto.replace("_", " "))
        elif r.tipo in ("C", "S"):
            self._lineas_cfg[r.tipo] = r.campos
            self.config_pic = config_de_lineas(self._lineas_cfg["C"], self._lineas_cfg["S"])

    def _registrar(self, t: Telemetria):
        h_real = None
        with self._lock_vision:
            if self.cfg["modalidad"] == "B" and self.vision_ok():
                h_real = self.h_real_mm
        fila = {
            "t": t.t, "estado": t.estado, "error": t.error, "pwm_obj": t.pwm_obj, "pwm_apl": t.pwm_apl,
            "v_med": t.v_medido, "i_med": t.i_medida, "en": t.en,
            "v_est_apl": self.etapa.v_para_pwm(t.pwm_apl) if t.en else 0.0,
            "v_est_obj": self.est_conf.v_est if self.est_conf else None,
            "h_obj_cm": self.h_conf, "h_real_cm": None if h_real is None else h_real / 10.0,
        }
        self.historial.append(fila)
        if self._csv_w:
            self._csv_w.writerow([f"{fila['t']:.3f}", self.cfg["modalidad"],
                                  "" if self.h_conf is None else f"{self.h_conf:.1f}",
                                  "" if fila["v_est_obj"] is None else f"{fila['v_est_obj']:.3f}",
                                  t.pwm_obj, t.pwm_apl, f"{fila['v_est_apl']:.3f}",
                                  "" if t.v_medido is None else f"{t.v_medido:.3f}",
                                  "" if t.i_medida is None else f"{t.i_medida:.3f}",
                                  "" if fila["h_real_cm"] is None else f"{fila['h_real_cm']:.1f}",
                                  ESTADOS.get(t.estado, t.estado), ERRORES.get(t.error, t.error)])

    def _vigilar_vision(self, ahora):
        bomba_on = self.tel is not None and self.tel.en == 1
        falla = bomba_on and not self.vision_ok()
        if falla and not self._aviso_vision:
            self._aviso_vision = True
            self._avisar("aviso", "Falla de vision: no se ve la pelota (o la camara no entrega cuadros)")
            if self.cfg["seguridad"]["detener_si_falla_vision"]:
                self.detener()
                self._avisar("aviso", "Bomba detenida por falla de vision (opcion de seguridad activa)")
        elif not falla:
            self._aviso_vision = False

    def _corregir(self, ahora):
        """Correccion automatica OPCIONAL (apagada por defecto)."""
        if not self.corrector.habilitado or self.est_conf is None or self.tel is None:
            return
        periodo = float(self.cfg["corrector"]["periodo_s"])
        if ahora - self._t_corrector < periodo:
            return
        dt = ahora - self._t_corrector if self._t_corrector else periodo
        self._t_corrector = ahora
        if self.tel.estado != 1 or self.tel.pwm_apl != self.tel.pwm_obj or not self.vision_ok():
            return                       # rampa en curso o vision no confiable: congelar
        with self._lock_vision:
            h = self.h_real_mm
        corr = self.corrector.paso(self.est_conf.h_cm * 10.0, h, min(dt, 2.0))
        v = min(self.perfil.v_max, self.est_conf.v_est + corr)
        pwm = int(round(min(self.pwm_max, max(0, self.etapa.pwm_para_v(v)))))
        if abs(pwm - self.tel.pwm_obj) >= 2:
            self.enlace.enviar("PW", pwm)
            if self.cfg["firmware"].get("MD") == 1:
                self.enlace.enviar("VT", int(round(v * 1000)))
            self.v_enviado = v

    # ================================================================ registro CSV
    def iniciar_registro(self, ruta: str | None = None) -> str:
        os.makedirs(DIR_REGISTROS, exist_ok=True)
        ruta = ruta or os.path.join(DIR_REGISTROS, time.strftime("levitador_pwm_%Y%m%d_%H%M%S.csv"))
        self._csv = open(ruta, "w", newline="", encoding="utf-8")
        self._csv_w = csv.writer(self._csv)
        self._csv_w.writerow(["t_s", "modalidad", "h_objetivo_cm", "v_estimado_objetivo", "pwm_objetivo",
                              "pwm_aplicado", "v_estimado_aplicado", "v_medido", "i_medida",
                              "h_real_cm", "estado", "error"])
        return ruta

    def detener_registro(self):
        self._csv_w = None
        if self._csv:
            self._csv.close()
        self._csv = None

    # ================================================================ utilidades
    def _avisar(self, nivel, texto):
        self.avisos.append(Aviso(time.monotonic() - self.t0, nivel, texto))
        self.total_avisos += 1

    def cerrar(self):
        self.detener_registro()
        self.desconectar()
        self.guardar_config()


# ===========================================================================
#  Autocalibracion de la etapa de potencia (requiere sensor de voltaje)
# ===========================================================================
class AutoCalEtapa:
    """Barre el PWM con la bomba DESHABILITADA (CE=1) y mide el voltaje del buck.

    Pasos de `paso` cuentas; en cada uno espera `espera_s` y promedia la
    telemetria. Al terminar ajusta nucleo.etapa (no la guarda: la GUI pregunta).
    """

    def __init__(self, nucleo: Nucleo, paso: int = 64, espera_s: float = 1.0):
        self.n = nucleo
        self.paso, self.espera = paso, espera_s
        self.puntos: list[tuple[int, float]] = []
        self.estado = "inicio"
        self.pwm = 0
        self.t_cambio = 0.0
        self.muestras: list[float] = []
        self.mensaje = ""

    @property
    def progreso(self) -> float:
        return min(1.0, self.pwm / max(1, self.n.pwm_max))

    def iniciar(self) -> tuple[bool, str]:
        if not self.n.conectado:
            return False, "No hay conexion"
        if not self.n.cfg["firmware"].get("SV"):
            return False, "Se necesita el sensor de voltaje (SV=1) para autocalibrar"
        en = self.n.enlace
        for cmd, v in (("PA", None), ("CE", 1), ("MD", 0), ("RU", 1023), ("RD", 1023), ("AR", None)):
            r = en.enviar_y_confirmar(cmd, v, 0.5)
            if r is None or r.tipo != "OK":
                self.cancelar()
                return False, f"El PIC no acepto {cmd}"
        self.n.procesar()                                 # vacia la telemetria anterior al armado
        self.pwm = 0
        self.t_cambio = time.monotonic()
        self.t_inicio_rel = self.t_cambio - self.n.t0     # ignorar telemetria anterior
        self.estado = "midiendo"
        self.n.autocal = self
        return True, "Autocalibracion iniciada (bomba deshabilitada)"

    def tick(self, ahora):
        if self.estado != "midiendo":
            return
        t = self.n.tel
        if t is None or t.t < self.t_inicio_rel:
            return                                        # aun no llega telemetria nueva
        if t.estado != 1:
            self.mensaje = "Se interrumpio (el PIC salio de ACTIVO)"
            self.cancelar()
            return
        espera = self.espera * (2 if self.pwm == 0 else 1)   # el primer escalon parte de cualquier voltaje
        if ahora - self.t_cambio < espera:
            # solo el ultimo 40 % del escalon: el filtro del ADC (~160 ms) ya se asento
            if ahora - self.t_cambio > espera * 0.6 and t.pwm_apl == self.pwm and t.v_medido is not None:
                self.muestras.append(t.v_medido)
            return
        if self.muestras:
            self.puntos.append((self.pwm, sum(self.muestras) / len(self.muestras)))
        self.muestras = []
        if self.pwm >= self.n.pwm_max:
            self.terminar()
            return
        self.pwm = min(self.n.pwm_max, self.pwm + self.paso)
        self.n.enlace.enviar("PW", self.pwm)
        self.t_cambio = ahora

    def terminar(self):
        self._restaurar()
        if len(self.puntos) >= 2:
            origen = "medida " + time.strftime("%Y-%m-%d %H:%M")
            self.n.etapa = CurvaEtapa(self.puntos, self.n.etapa.tipo, self.n.etapa.v_entrada, origen)
            self.estado = "listo"
            self.mensaje = (f"Etapa calibrada con {len(self.puntos)} puntos: "
                            f"{self.puntos[0][1]:.2f} V a {self.puntos[-1][1]:.2f} V")
            self.n.seleccionar_altura(self.n.h_sel)
        else:
            self.estado = "error"
            self.mensaje = "No hubo lecturas de voltaje"
        self.n.autocal = None

    def cancelar(self):
        self._restaurar()
        self.estado = "cancelado"
        self.n.autocal = None

    def _restaurar(self):
        en = self.n.enlace
        if en is None:
            return
        en.enviar("PA")
        en.enviar_y_confirmar("CE", 0, 0.5)
        for k in ("RU", "RD", "MD"):
            v = self.n.cfg["rampas"][k] if k in ("RU", "RD") else self.n.cfg["firmware"]["MD"]
            en.enviar_y_confirmar(k, v, 0.5)
