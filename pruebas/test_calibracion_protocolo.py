"""
Pruebas unitarias de calibracion y protocolo (sin hardware).
    python pruebas/test_calibracion_protocolo.py
"""
import os, sys, tempfile
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RAIZ, "app"))
import numpy as np
from levitador.calibracion import (CurvaAltura, CurvaEtapa, PerfilBomba, Punto, buck_teorico,
                                   estimar, pchip)
from levitador.protocolo import armar_comando, checksum, interpretar, verificar

fallas = 0
def check(c, t):
    global fallas
    print(("  OK   " if c else "  FALLA ") + t); fallas += not c

print("== Protocolo")
check(checksum("PW600") == format(ord("P") ^ ord("W") ^ ord("6") ^ ord("0") ^ ord("0"), "02X"), "checksum XOR")
check(armar_comando("PW", 2000).startswith("PW1023*"), "PW se limita a 1023")
check(armar_comando("KV", 2.5).startswith("KV2.500*"), "KV con decimales")
check(verificar("OK,PW,600*" + checksum("OK,PW,600")) == ("OK,PW,600", True), "verifica checksum correcto")
check(verificar("OK,PW,600*00")[1] is False, "detecta checksum incorrecto")
r = interpretar("T,1,0,800,640,12345,-1,200,0,0,1*" + checksum("T,1,0,800,640,12345,-1,200,0,0,1"))
check(r.tipo == "T" and r.checksum_ok, "interpreta telemetria")
try:
    armar_comando("XX", 1); check(False, "rechaza comando desconocido")
except ValueError:
    check(True, "rechaza comando desconocido")

print("== Curva voltaje-altura")
c = CurvaAltura([Punto(11.5, 10), Punto(14.25, 25)])
check(c.metodo_efectivo == "modelo" and abs(c.v0 - 6.77) < 0.02, f"2 puntos -> modelo fisico (V0 = {c.v0:.2f} V)")
check(abs(c.voltaje_para(10)[0] - 11.5) < 1e-6 and abs(c.voltaje_para(25)[0] - 14.25) < 1e-6, "pasa exactamente por las mediciones")
check(c.voltaje_para(20)[1] and not c.voltaje_para(30)[1], "20 cm validado, 30 cm extrapolado")
check(abs(c.altura_para(c.voltaje_para(18)[0]) - 18) < 1e-6, "altura_para es la inversa")
c.agregar(12.6, 14.0); c.agregar(13.6, 20.5); c.agregar(13.62, 20.7)   # el ultimo es repeticion
hs = np.linspace(10, 25, 200)
vs = [c.voltaje_para(h)[0] for h in hs]
check(c.metodo_efectivo == "interpolacion" and np.all(np.diff(vs) > 0), "5 puntos -> PCHIP monotona creciente")
v_borde, _ = c.voltaje_para(25.0); v_ext, val = c.voltaje_para(25.01)
check(abs(v_ext - v_borde) < 0.01 and not val, "extrapolacion continua en el borde del rango")
x = np.array([0, 1, 2, 3, 4.0]); y = np.array([0, 1, 1, 2, 5.0])
check(np.all(np.diff(pchip(x, y, np.linspace(0, 4, 100))) >= -1e-12), "PCHIP no oscila (datos con meseta)")

print("== Etapa de potencia")
e = CurvaEtapa()
check(abs(e.v_min - buck_teorico(0)) < 1e-9 and abs(e.v_max() - 15.164) < 0.01, f"buck teorico {e.v_min:.2f}-{e.v_max():.2f} V")
check(abs(e.v_para_pwm(e.pwm_para_v(12.0)) - 12.0) < 1e-9, "pwm_para_v es la inversa")
d = CurvaEtapa(tipo="directo", v_entrada=15)
check(not d.regulada and abs(d.v_para_pwm(1023) - 15) < 1e-9, "etapa directa = promedio (no regulada)")

print("== Estimacion y perfiles")
p = PerfilBomba(puntos=[vars(Punto(11.5, 10)), vars(Punto(14.25, 25))])
cv = p.curva()
r = estimar(20, p, cv, e)
check(r.enviable and r.validado and r.pwm_est == round(e.pwm_para_v(r.v_est)), f"20 cm -> {r.v_est:.2f} V, PWM {r.pwm_est}")
r = estimar(30, p, cv, e)
check(r.enviable and not r.validado and any("validado" in a for a in r.avisos), "30 cm: enviable pero con aviso de no validado")
p.v_max = 14.5
r = estimar(30, p, cv, e)
check(not r.enviable, "30 cm bloqueado si supera el voltaje maximo del perfil")
check(not estimar(28, p, cv, e, pwm_max=900).enviable, "bloqueado si la etapa no alcanza con el PWM maximo")
ruta = os.path.join(tempfile.mkdtemp(), "perfil.json")
p.guardar(ruta)
q = PerfilBomba.cargar(ruta)
check(q.v_max == 14.5 and len(q.puntos) == 2 and abs(q.curva().voltaje_para(20)[0] - cv.voltaje_para(20)[0]) < 1e-9,
      "perfil se guarda y se carga igual")
perfil_repo = os.path.join(RAIZ, "app", "perfiles", "qwork_dc40_12v.json")
check(len(PerfilBomba.cargar(perfil_repo).puntos) == 2, "perfil incluido en el repo es valido")

print("\nRESULTADO:", "TODO OK" if fallas == 0 else f"{fallas} FALLAS")
sys.exit(1 if fallas else 0)
