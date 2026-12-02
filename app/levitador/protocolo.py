"""
protocolo.py - Protocolo serie PC <-> PIC18F4550 (levitador PWM v2).

Linea ASCII terminada en \\n.  Formato de comando:  XX<valor>*HH
    XX  = dos letras (PW, RU, AR, ...)
    HH  = checksum: XOR de todos los caracteres antes de '*', en hexadecimal.
El PIC responde con lineas que tambien llevan *HH:
    OK,XX,<valor aplicado>      confirmacion (el valor puede venir limitado)
    ER,<codigo>,XX              error
    T,...                       telemetria periodica
    C,... / S,...               configuracion
    E,<evento>                  eventos
    I,LEVITADOR-PWM,<version>   identificacion
Detalle completo: docs/protocolo.md
"""
from __future__ import annotations

from dataclasses import dataclass

ESTADOS = {0: "PARO", 1: "ACTIVO", 2: "FALLA"}
ERRORES = {
    0: "Sin error",
    1: "Perdida de comunicacion",
    2: "Sobrevoltaje",
    3: "Sobrecorriente",
    4: "Paro por boton",
    5: "Paro desde la PC",
}
ERRORES_RESPUESTA = {1: "comando desconocido", 2: "checksum incorrecto", 3: "no permitido en este estado"}

# Comandos: (minimo, maximo, descripcion). None = sin valor.
COMANDOS = {
    "KA": (None, None, "latido (refresca el watchdog)"),
    "AR": (None, None, "armar (limpia fallas, PWM objetivo = 0)"),
    "PA": (None, None, "paro inmediato"),
    "DE": (None, None, "detener con rampa (objetivo = 0)"),
    "PW": (0, 1023, "PWM objetivo (potencia)"),
    "VT": (0, 30000, "voltaje objetivo [mV] (lazo de voltaje)"),
    "HT": (0, 2000, "altura objetivo [mm] (informativa)"),
    "RU": (1, 1023, "rampa de subida [cuentas por paso]"),
    "RD": (1, 1023, "rampa de bajada [cuentas por paso]"),
    "RT": (5, 1000, "intervalo de la rampa [ms]"),
    "LX": (0, 1023, "PWM maximo"),
    "LN": (0, 1023, "PWM de arranque"),
    "IV": (0, 1, "invertir salida (1 = buck por FB)"),
    "FQ": (0, 2, "frecuencia PWM 0=19.5k 1=4.88k 2=1.22k Hz"),
    "TO": (100, 5000, "timeout de enlace [ms]"),
    "TP": (20, 2000, "periodo de telemetria [ms]"),
    "MD": (0, 1, "modo de potencia 0=PWM 1=lazo de voltaje"),
    "KV": (0.0, 50.0, "ganancia del lazo de voltaje"),
    "SV": (0, 1, "sensor de voltaje instalado"),
    "RV": (1000, 20000, "relacion del divisor x1000"),
    "VX": (1000, 30000, "sobrevoltaje [mV]"),
    "SI": (0, 1, "sensor de corriente instalado"),
    "IO": (0, 1023, "offset ADC del sensor de corriente"),
    "IS": (10, 2000, "sensibilidad [mV/A]"),
    "IX": (100, 10000, "sobrecorriente [mA]"),
    "CE": (0, 1, "calibrar etapa (bomba deshabilitada)"),
    "CF": (None, None, "pedir configuracion"),
    "ST": (None, None, "pedir telemetria"),
    "ID": (None, None, "identificacion"),
}


def checksum(texto: str) -> str:
    cs = 0
    for ch in texto:
        cs ^= ord(ch)
    return f"{cs:02X}"


def armar_comando(cmd: str, valor=None) -> str:
    """'PW', 600 -> 'PW600*HH'  (valida nombre y rango)."""
    cmd = cmd.upper()
    if cmd not in COMANDOS:
        raise ValueError(f"Comando desconocido: {cmd}")
    vmin, vmax, _ = COMANDOS[cmd]
    if vmin is None:
        cuerpo = cmd
    else:
        if valor is None:
            raise ValueError(f"{cmd} requiere un valor")
        if isinstance(vmin, float):
            v = min(vmax, max(vmin, float(valor)))
            cuerpo = f"{cmd}{v:.3f}"
        else:
            v = int(round(float(valor)))
            v = min(vmax, max(vmin, v))
            cuerpo = f"{cmd}{v}"
    return f"{cuerpo}*{checksum(cuerpo)}"


def verificar(linea: str) -> tuple[str | None, bool]:
    """Separa y valida el checksum. Regresa (texto, ok). Sin '*' -> ok=True."""
    linea = linea.strip()
    if not linea:
        return None, False
    if "*" in linea:
        texto, cs = linea.rsplit("*", 1)
        return texto, cs.strip().upper() == checksum(texto)
    return linea, True


@dataclass
class Telemetria:
    t: float
    estado: int
    error: int
    pwm_obj: int
    pwm_apl: int
    v_mv: int          # -1 = sin sensor
    i_ma: int          # -1 = sin sensor
    h_obj_mm: int
    modo: int
    v_obj_mv: int
    en: int

    @property
    def v_medido(self) -> float | None:
        return None if self.v_mv < 0 else self.v_mv / 1000.0

    @property
    def i_medida(self) -> float | None:
        return None if self.i_ma < 0 else self.i_ma / 1000.0

    @classmethod
    def de_campos(cls, campos: list[str], t: float) -> "Telemetria":
        v = [int(x) for x in campos[1:11]]
        return cls(t, *v)


@dataclass
class Respuesta:
    tipo: str            # 'T', 'OK', 'ER', 'C', 'S', 'E', 'I', '?'
    campos: list
    crudo: str
    checksum_ok: bool


def interpretar(linea: str) -> Respuesta | None:
    texto, ok = verificar(linea)
    if texto is None:
        return None
    campos = texto.split(",")
    tipo = campos[0] if campos[0] in ("T", "OK", "ER", "C", "S", "E", "I") else "?"
    return Respuesta(tipo, campos, linea.strip(), ok)


def config_de_lineas(c: list[str], s: list[str]) -> dict:
    """Convierte las lineas C y S en un diccionario de parametros."""
    d = {}
    if c:
        nombres = ["RU", "RD", "RT", "LX", "LN", "IV", "FQ", "TO", "TP", "MD"]
        for n, v in zip(nombres, c[1:11]):
            d[n] = int(v)
        if len(c) > 11:
            d["KV"] = float(c[11])
    if s:
        nombres = ["SV", "RV", "VX", "SI", "IO", "IS", "IX", "CE"]
        for n, v in zip(nombres, s[1:9]):
            d[n] = int(v)
    return d
