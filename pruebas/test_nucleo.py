"""
Prueba de punta a punta del nucleo (sin GUI):
  - modalidad A con el PIC simulado y con el FIRMWARE C compilado
  - modalidad B con medicion simulada de la camara
  - autocalibracion de la etapa, corrector opcional, seguridad
    python pruebas/test_nucleo.py
"""
import os, sys, tempfile, time, shutil
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RAIZ, "app"))
sys.path.insert(0, os.path.join(RAIZ, "pruebas"))
from levitador.nucleo import Nucleo, AutoCalEtapa
from levitador.enlace import EnlaceProceso

fallas = 0
def check(cond, texto):
    global fallas
    print(("  OK   " if cond else "  FALLA ") + texto)
    fallas += not cond

def esperar(n, seg, cond=lambda: False):
    lim = time.monotonic() + seg
    while time.monotonic() < lim:
        n.procesar()
        if cond():
            return True
        time.sleep(0.02)
    return False

def nuevo_nucleo():
    d = tempfile.mkdtemp()
    n = Nucleo(os.path.join(d, "config.json"))
    # trabajar sobre una copia del perfil para no modificar el del repo
    shutil.copy(n.perfil.archivo, os.path.join(d, "perfil.json"))
    n.cambiar_perfil(os.path.join(d, "perfil.json"))
    n.cfg["rampas"] = {"RU": 8, "RD": 16, "RT": 20}   # rampas rapidas para la prueba
    return n

def modalidad_a(n, nombre):
    print(f"\n== Modalidad A ({nombre})")
    e = n.seleccionar_altura(20.0)
    check(e.v_est is not None and 13.3 < e.v_est < 13.6, f"estimacion inmediata 20 cm -> {e.v_est:.2f} V, PWM {e.pwm_est}")
    ok, msg = n.confirmar_altura()
    check(not ok and "ARMAR" in msg, "no envia sin armar")
    ok, _ = n.armar(); esperar(n, 0.4)
    check(ok and n.tel and n.tel.estado == 1, "armado")
    ok, msg = n.confirmar_altura()
    check(ok, f"referencia confirmada ({msg})")
    pwm_ini = n.tel.pwm_apl
    esperar(n, 0.3)
    check(0 < n.tel.pwm_apl < e.pwm_est, f"rampa en curso: PWM aplicado {n.tel.pwm_apl} < objetivo {n.tel.pwm_obj}")
    llego = esperar(n, 3.5, lambda: n.tel.pwm_apl == e.pwm_est)
    check(llego, f"rampa termina en PWM {n.tel.pwm_apl}")
    esperar(n, 0.5)
    vm = n.tel.v_medido
    check(vm is not None and abs(vm - e.v_est) < 0.15, f"voltaje MEDIDO {vm} V vs estimado {e.v_est:.2f} V")
    # altura fuera del rango validado
    e2 = n.seleccionar_altura(28.0)
    ok, msg = n.confirmar_altura()
    check(not ok and msg == "NO_VALIDADO", f"28 cm pide confirmacion extra (avisos: {len(e2.avisos)})")
    ok, _ = n.confirmar_altura(aceptar_no_validado=True)
    check(ok, f"28 cm aceptado explicitamente -> {e2.v_est:.2f} V")
    e3 = n.seleccionar_altura(32.0)
    ok, msg = n.confirmar_altura(aceptar_no_validado=True)
    check(not ok and not e3.enviable, f"32 cm rechazado: {msg[:70]}...")
    # bajada con rampa
    n.detener()
    check(esperar(n, 4, lambda: n.tel.pwm_apl == 0 and n.tel.en == 0), "detener: rampa de bajada hasta 0 y bomba deshabilitada")
    n.paro(); esperar(n, 0.3)
    check(n.tel.estado == 0, "paro de emergencia -> PARO")

print("== PIC simulado")
n = nuevo_nucleo()
problemas = n.conectar(simulacion=True)
check(not problemas, f"conexion y sincronizacion de {len(problemas) or 'todos los'} parametros")
esperar(n, 0.3)
check(n.config_pic.get("RU") == 8 and n.config_pic.get("SV") == 1, f"configuracion leida del PIC: RU={n.config_pic.get('RU')} SV={n.config_pic.get('SV')}")
modalidad_a(n, "PIC simulado")

print("\n== Modalidad B (camara simulada con la altura del modelo fisico)")
n.cfg["modalidad"] = "B"
hw = n.enlace.pic.hw
hw.a = 0.53            # la bomba "real" simulada sube mas que lo que dice la calibracion
n.armar(); n.seleccionar_altura(18.0); n.confirmar_altura()
def vision():
    n.medicion_vision(hw.altura_medida_mm())
esperar(n, 5, lambda: (vision(), n.tel.pwm_obj > 0 and n.tel.pwm_apl == n.tel.pwm_obj)[1])
def promedio(k=80):
    hs = []
    for _ in range(k):
        vision(); n.procesar(); time.sleep(0.02); hs.append(n.h_real_mm)
    return sum(hs[k // 2:]) / (k - k // 2) / 10
h_sin = promedio()
check(1.0 < h_sin - 18 < 4, f"sin corrector: objetivo 18.0 cm, medido {h_sin:.1f} cm (curva real != calibracion)")
n.cfg["corrector"]["habilitado"] = True
n.cfg["corrector"]["periodo_s"] = 0.2
for _ in range(300): vision(); n.procesar(); time.sleep(0.02)
h_con = promedio()
check(abs(h_con - 18) < abs(h_sin - 18) and abs(h_con - 18) < 0.8, f"con corrector opcional: medido {h_con:.1f} cm (corr {n.corrector.correccion:+.2f} V)")
n.cfg["corrector"]["habilitado"] = False
# falla de vision
avisos0 = len(n.avisos)
esperar(n, 2.0)
check(any("vision" in a.texto.lower() for a in list(n.avisos)[avisos0:]), "aviso de falla de vision al dejar de ver la pelota")
n.cfg["seguridad"]["detener_si_falla_vision"] = True
n._aviso_vision = False
check(esperar(n, 4, lambda: n.tel.pwm_obj == 0), "opcion 'detener si falla vision' baja la bomba")
n.cfg["modalidad"] = "A"
n.paro(); esperar(n, 0.2)

print("\n== Autocalibracion de la etapa (sensor de voltaje)")
ac = AutoCalEtapa(n, paso=128, espera_s=0.8)
ok, msg = ac.iniciar(); check(ok, msg)
check(esperar(n, 12, lambda: ac.estado != "midiendo"), f"barrido terminado: {ac.estado} - {ac.mensaje}")
check(len(ac.puntos) >= 8 and abs(n.etapa.v_para_pwm(900) - 13.94) < 0.15, f"curva medida: V(900) = {n.etapa.v_para_pwm(900):.2f} V")
esperar(n, 0.3)
check(n.config_pic.get("CE") in (0, None) and n.tel.estado == 0, "al terminar: CE=0 y PIC en PARO")
n.cerrar()

print("\n== FIRMWARE C compilado (mismo nucleo, misma modalidad A)")
import shutil
import test_firmware_vs_simulado as tf
if shutil.which("gcc") is None:
    print("  (gcc no disponible: se omite)")
    print("\nRESULTADO:", "TODO OK" if fallas == 0 else f"{fallas} FALLAS")
    sys.exit(1 if fallas else 0)
tf.compilar()
n2 = nuevo_nucleo()
problemas = n2.conectar(False, enlace=EnlaceProceso(tf.EXE))
check(not problemas, f"conexion con el firmware C: {problemas or 'sin problemas'}")
modalidad_a(n2, "firmware C")
n2.cerrar()

print("\nRESULTADO:", "TODO OK" if fallas == 0 else f"{fallas} FALLAS")
sys.exit(1 if fallas else 0)
