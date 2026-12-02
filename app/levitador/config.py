"""
config.py - Configuracion de la aplicacion (app/config.json).

Se crea con valores por defecto la primera vez y se guarda al cerrar.
Los parametros del firmware se envian al PIC al conectar (no hay que recompilar).
"""
from __future__ import annotations

import copy
import json
import os

DEFECTO = {
    "modalidad": "A",                    # "A" sin camara, "B" con camara
    "simulacion": False,
    "puerto": "",
    "perfil": "qwork_dc40_12v.json",     # archivo en app/perfiles/
    "h_inicial_cm": 15.0,
    # Etapa de potencia: curva PWM -> V (teorica hasta autocalibrar)
    "etapa": {"tipo": "buck", "v_entrada": 24.0, "origen": "teorica (R1=10k, R2=1.1k, Rinj=4.9k)",
              "puntos": [[0, 4.961], [1023, 15.164]]},
    # Parametros del firmware (se envian al conectar)
    "firmware": {
        "IV": 1,        # 1 = buck por FB (recomendado), 0 = PWM directo al MOSFET
        "FQ": 0,        # 0 = 19.5 kHz (buck), 2 = 1.22 kHz (directo)
        "LX": 1023,     # PWM maximo
        "LN": 0,        # PWM de arranque
        "TO": 500,      # ms sin mensajes -> falla
        "TP": 100,      # ms entre telemetrias
        "SV": 1,        # sensor de voltaje (divisor 33k/10k en AN0)
        "RV": 4300,     # relacion del divisor x1000
        "VX": 15500,    # sobrevoltaje mV
        "SI": 0,        # sensor de corriente ACS712 en AN1
        "IO": 512, "IS": 185, "IX": 2500,
        "MD": 0,        # 0 = PWM con rampa, 1 = lazo de voltaje
        "KV": 2.0,
    },
    "rampas": {"RU": 2, "RD": 4, "RT": 20},
    "seguridad": {
        "t_sin_respuesta_s": 1.0,        # PC: sin telemetria -> aviso
        "t_falla_vision_s": 1.5,         # B: pelota no vista con bomba encendida
        "detener_si_falla_vision": False,
        "pedir_confirmacion_no_validado": True,
    },
    "camara": {"indice": 0, "ancho": 640, "alto": 480, "fps": 30, "exposicion_auto": False, "exposicion": -6},
    "vision": {},                         # ConfigVision (se completa con sus valores por defecto)
    "corrector": {"habilitado": False, "kp": 0.010, "ki": 0.004, "max_corr_v": 1.0,
                  "periodo_s": 0.5, "banda_mm": 5.0},
}


def _mezclar(base: dict, extra: dict) -> dict:
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _mezclar(base[k], v)
        else:
            base[k] = v
    return base


def cargar(ruta: str) -> dict:
    cfg = copy.deepcopy(DEFECTO)
    try:
        with open(ruta, encoding="utf-8") as f:
            _mezclar(cfg, json.load(f))
    except (OSError, json.JSONDecodeError):
        pass
    return cfg


def guardar(cfg: dict, ruta: str):
    tmp = ruta + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    os.replace(tmp, ruta)
