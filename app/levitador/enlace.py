"""
enlace.py - Enlace con el PIC: puerto serie real, PIC simulado o proceso.

Todas las variantes comparten la interfaz:
    abrir(), cerrar(), conectado, enviar(cmd, valor=None),
    enviar_y_confirmar(cmd, valor, timeout) -> Respuesta | None,
    respuestas() -> list[Respuesta]

- Un hilo envia "KA" (latido) cada `periodo_latido` s: si la aplicacion se
  congela o se desconecta, el PIC detecta la perdida de enlace y apaga la bomba.
- Un hilo lee lineas, valida el checksum y las deja en una cola.
"""
from __future__ import annotations

import queue
import subprocess
import threading
import time

from .protocolo import Respuesta, armar_comando, interpretar

try:
    import serial
    import serial.tools.list_ports
except ImportError:  # el modo simulacion no necesita pyserial
    serial = None


def listar_puertos() -> list[tuple[str, str]]:
    if serial is None:
        return []
    return [(p.device, f"{p.device} - {p.description}") for p in serial.tools.list_ports.comports()]


class EnlaceBase:
    periodo_latido = 0.1

    def __init__(self):
        self._cola: queue.Queue[Respuesta] = queue.Queue()
        self._acks: queue.Queue[Respuesta] = queue.Queue()
        self._vivo = False
        self._lock_tx = threading.Lock()
        self._lock_ack = threading.Lock()
        self._hilos: list[threading.Thread] = []
        self.lineas_malas = 0
        self.t_ultima_rx = 0.0

    # --- a implementar por cada variante
    def _escribir(self, datos: str):
        raise NotImplementedError

    def _leer_lineas(self) -> list[str]:
        raise NotImplementedError

    def _abrir(self):
        pass

    def _cerrar(self):
        pass

    # --- comun
    @property
    def conectado(self) -> bool:
        return self._vivo

    def abrir(self):
        self._abrir()
        self._vivo = True
        self.t_ultima_rx = time.monotonic()
        for f in (self._bucle_lectura, self._bucle_latido):
            h = threading.Thread(target=f, daemon=True)
            h.start()
            self._hilos.append(h)

    def cerrar(self):
        if self._vivo:
            try:
                self.enviar("PA")            # deja la bomba apagada
                time.sleep(0.05)
            except Exception:
                pass
        self._vivo = False
        for h in self._hilos:
            h.join(timeout=1.0)
        self._hilos.clear()
        self._cerrar()

    def enviar(self, cmd: str, valor=None):
        linea = armar_comando(cmd, valor)
        with self._lock_tx:
            self._escribir(linea + "\n")
        return linea

    def enviar_y_confirmar(self, cmd: str, valor=None, timeout: float = 0.5) -> Respuesta | None:
        """Envia y espera OK/ER del mismo comando. Regresa la respuesta o None."""
        with self._lock_ack:
            while not self._acks.empty():
                self._acks.get_nowait()
            self.enviar(cmd, valor)
            limite = time.monotonic() + timeout
            while time.monotonic() < limite:
                try:
                    r = self._acks.get(timeout=max(0.001, limite - time.monotonic()))
                except queue.Empty:
                    break
                if r.tipo == "OK" and len(r.campos) > 1 and r.campos[1] == cmd:
                    return r
                if r.tipo == "ER" and len(r.campos) > 2 and r.campos[2] == cmd:
                    return r
            return None

    def respuestas(self) -> list[Respuesta]:
        out = []
        while True:
            try:
                out.append(self._cola.get_nowait())
            except queue.Empty:
                return out

    def _bucle_lectura(self):
        while self._vivo:
            try:
                lineas = self._leer_lineas()
            except Exception as e:
                self._cola.put(Respuesta("E", ["E", f"ERROR_ENLACE {e}"], str(e), True))
                self._vivo = False
                break
            for ln in lineas:
                r = interpretar(ln)
                if r is None:
                    continue
                if not r.checksum_ok:
                    self.lineas_malas += 1
                    continue
                self.t_ultima_rx = time.monotonic()
                if r.tipo in ("OK", "ER"):
                    self._acks.put(r)
                self._cola.put(r)
            if not lineas:
                time.sleep(0.002)

    def _bucle_latido(self):
        while self._vivo:
            try:
                self.enviar("KA")
            except Exception:
                pass
            time.sleep(self.periodo_latido)


class EnlaceSerial(EnlaceBase):
    def __init__(self, puerto: str, baudios: int = 115200):
        super().__init__()
        self.puerto, self.baudios = puerto, baudios
        self._ser = None
        self._buf = b""

    def _abrir(self):
        if serial is None:
            raise RuntimeError("Falta pyserial:  pip install pyserial")
        self._ser = serial.Serial(self.puerto, self.baudios, timeout=0.02, write_timeout=0.3)
        time.sleep(0.1)
        self._ser.reset_input_buffer()

    def _cerrar(self):
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
        self._ser = None

    def _escribir(self, datos: str):
        if self._ser is not None:
            self._ser.write(datos.encode("ascii"))

    def _leer_lineas(self) -> list[str]:
        datos = self._ser.read(512)
        if not datos:
            return []
        self._buf += datos
        partes = self._buf.split(b"\n")
        self._buf = partes[-1]
        return [p.decode("ascii", errors="replace").strip() for p in partes[:-1] if p.strip()]


class EnlaceSimulado(EnlaceBase):
    """PIC simulado + hardware simulado, con el reloj real."""

    def __init__(self, pic):
        super().__init__()
        self.pic = pic
        self._lock_pic = threading.Lock()
        self._t_prev = time.monotonic()

    def _escribir(self, datos: str):
        with self._lock_pic:
            self.pic.escribir(datos)

    def _leer_lineas(self) -> list[str]:
        time.sleep(0.005)
        with self._lock_pic:
            ahora = time.monotonic()
            self.pic.hw.avanzar(ahora - self._t_prev)
            self._t_prev = ahora
            self.pic.tick()
            return self.pic.leer_lineas()

    def boton_paro(self):
        with self._lock_pic:
            self.pic.boton_paro()


class EnlaceProceso(EnlaceBase):
    """Habla con el firmware compilado en la PC (pruebas/firmware_host)."""

    def __init__(self, ejecutable: str):
        super().__init__()
        self.ejecutable = ejecutable
        self.proc = None
        self.hw_log: list[tuple[float, int, int, int]] = []

    def _abrir(self):
        self.proc = subprocess.Popen([self.ejecutable], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, bufsize=0)
        threading.Thread(target=self._leer_hw, daemon=True).start()

    def _leer_hw(self):
        for ln in iter(self.proc.stderr.readline, b""):
            p = ln.decode().strip().split(",")
            if p[0] == "HW":
                self.hw_log.append((time.monotonic(), int(p[1]), int(p[2]), int(p[3])))

    def _cerrar(self):
        if self.proc:
            try:
                self.proc.stdin.close()
                self.proc.wait(timeout=2)
            except Exception:
                self.proc.kill()

    def _escribir(self, datos: str):
        self.proc.stdin.write(datos.encode("ascii"))

    def boton_paro(self):
        self.proc.stdin.write(b"\x01")

    def _leer_lineas(self) -> list[str]:
        ln = self.proc.stdout.readline()
        if not ln:
            raise EOFError("el proceso termino")
        return [ln.decode("ascii", errors="replace").strip()]
