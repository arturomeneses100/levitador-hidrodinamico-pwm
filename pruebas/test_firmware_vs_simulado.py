"""
Verifica el FIRMWARE REAL (firmware/levitador_pwm.c compilado con gcc) y el
PIC SIMULADO de Python con el mismo escenario, usando el mismo enlace Python.

    python pruebas/test_firmware_vs_simulado.py      (requiere gcc)

Comprueba: identificacion, confirmaciones y limites, checksum, rampas de
subida/bajada, PWM de arranque, lazo de voltaje, perdida de enlace,
sobrevoltaje, sobrecorriente, boton de paro y paro desde la PC.
"""
import os, subprocess, sys, time
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RAIZ, "app"))
from levitador.enlace import EnlaceProceso, EnlaceSimulado
from levitador.pic_simulado import PICSimulado, HardwareSimulado

EXE = os.path.join("/tmp" if os.name != "nt" else os.environ.get("TEMP", "."), "levitador_fw_host")


def compilar():
    src = os.path.join(RAIZ, "firmware", "levitador_pwm.c")
    inc = os.path.join(RAIZ, "pruebas", "firmware_host")
    subprocess.run(["gcc", "-DHOST_TEST", f"-I{inc}", "-O1", "-w", "-o", EXE, src], check=True)


def telem(en, timeout=1.0, cond=lambda t: True):
    """Espera una telemetria que cumpla cond."""
    lim = time.monotonic() + timeout
    while time.monotonic() < lim:
        for r in en.respuestas():
            if r.tipo == "T":
                c = [int(x) for x in r.campos[1:11]]
                if cond(c):
                    return c
        time.sleep(0.005)
    return None


def escenario(en, nombre, env_hw=None):
    res = {}
    ok = lambda cmd, v=None: en.enviar_y_confirmar(cmd, v, 0.5)
    r = ok("ID"); time.sleep(0.05)
    ids = [x for x in en.respuestas() if x.tipo == "I"]
    res["id"] = ids[-1].campos[1:] if ids else None
    # parametros y confirmaciones (con valores fuera de rango -> limitados)
    res["pw_paro"] = ok("PW", 500).campos            # no permitido en PARO
    res["ru"] = ok("RU", 10).campos
    res["rd"] = ok("RD", 20).campos
    res["rt"] = ok("RT", 20).campos
    res["lx"] = ok("LX", 900).campos
    res["sv"] = ok("SV", 1).campos
    res["si"] = ok("SI", 1).campos
    res["md_sin_armar"] = ok("MD", 0).campos
    # checksum malo
    en._escribir("RU5*00\n")
    time.sleep(0.1)
    res["cs_malo"] = [x.campos for x in en.respuestas() if x.tipo == "ER"][-1]
    # armar y rampa de subida 0 -> 800 a 10 cuentas / 20 ms = 500 c/s -> 1.6 s
    res["ar"] = ok("AR").campos
    t0 = time.monotonic()
    res["pw"] = ok("PW", 950).campos                 # limitado a LX=900
    c = telem(en, 4, lambda c: c[3] >= 900)
    res["t_subida"] = round(time.monotonic() - t0, 2)
    time.sleep(0.6)                                  # deja asentar el filtro del ADC
    en.respuestas()                                  # descarta telemetria vieja
    c = telem(en, 1)
    res["v_900"] = c[4] if c else None
    res["en_activo"] = c[9] if c else None
    # bajada 900 -> 100 a 20 c / 20 ms -> 0.8 s
    t0 = time.monotonic()
    ok("PW", 100)
    c = telem(en, 3, lambda c: c[3] <= 100)
    res["t_bajada"] = round(time.monotonic() - t0, 2)
    # lazo de voltaje: objetivo 12.000 V
    ok("KV", 3.0); ok("MD", 1); ok("VT", 12000)
    c = telem(en, 6, lambda c: abs(c[4] - 12000) < 60 and c[7] == 1)
    res["lazo_v"] = c[4] if c else None
    ok("MD", 0)
    # detener con rampa
    ok("DE")
    c = telem(en, 3, lambda c: c[3] == 0)
    res["detener"] = (c[0], c[3], c[9]) if c else None
    # PWM de arranque
    ok("LN", 400); ok("RU", 1); ok("PW", 600)
    c = telem(en, 1, lambda c: c[3] > 0)
    res["arranque"] = c[3] if c else None
    ok("LN", 0)
    # sobrevoltaje: limite por debajo del voltaje actual
    ok("RU", 50); ok("PW", 900); telem(en, 2, lambda c: c[3] >= 900)
    ok("VX", 9000)
    c = telem(en, 1, lambda c: c[0] == 2)
    res["sobrevoltaje"] = (c[0], c[1], c[3], c[9]) if c else None
    ok("VX", 15500)
    # sobrecorriente
    ok("AR"); ok("PW", 900); telem(en, 2, lambda c: c[3] >= 900)
    ok("IX", 500)
    c = telem(en, 1, lambda c: c[0] == 2)
    res["sobrecorriente"] = (c[0], c[1], c[3]) if c else None
    ok("IX", 2500)
    # boton de paro
    ok("AR"); ok("PW", 300); time.sleep(0.3)
    en.boton_paro()
    c = telem(en, 1, lambda c: c[0] == 0)
    res["boton"] = (c[0], c[1], c[3], c[9]) if c else None
    # perdida de enlace: se detiene el latido
    ok("AR"); ok("PW", 300); time.sleep(0.3)
    en.periodo_latido = 10.0
    t0 = time.monotonic()
    c = telem(en, 2, lambda c: c[0] == 2)
    res["sin_enlace"] = (c[0], c[1], c[3], c[9]) if c else None
    res["t_sin_enlace"] = round(time.monotonic() - t0, 1)
    en.periodo_latido = 0.1
    time.sleep(0.15)
    res["pa"] = ok("PA").campos
    return res


def correr(en, nombre):
    en.abrir()
    time.sleep(0.3)
    try:
        return escenario(en, nombre)
    finally:
        en.cerrar()


if __name__ == "__main__":
    import shutil
    if shutil.which("gcc") is None:
        print("gcc no esta instalado: se omite la prueba del firmware compilado "
              "(en Windows puedes usar MSYS2/MinGW o WSL).")
        sys.exit(0)
    compilar()
    fw = correr(EnlaceProceso(EXE), "firmware C")
    sim = correr(EnlaceSimulado(PICSimulado(HardwareSimulado(semilla=1))), "PIC simulado")
    fallas = 0
    print(f"{'prueba':16s} {'firmware C':34s} {'PIC simulado':34s}")
    for k in fw:
        a, b = fw[k], sim[k]
        if k in ("v_900", "lazo_v"):              # voltaje medido: filtro del ADC, tolerancia 150 mV
            igual = a is not None and b is not None and abs(a - b) <= 150
        elif k == "arranque":                     # salto a LN=400 y luego +1 por paso
            igual = a is not None and b is not None and 400 <= a <= 412 and 400 <= b <= 412
        else:
            igual = a == b or (isinstance(a, float) and abs(a - b) < 0.25)
        print(f"{k:16s} {str(a):34s} {str(b):34s} {'' if igual else '<-- DIFERENTE'}")
        fallas += not igual
    # verificaciones absolutas
    esperado = {
        "pw_paro": ["ER", "3", "PW"], "pw": ["OK", "PW", "900"], "cs_malo": ["ER", "2", "RU"],
        "detener": (1, 0, 0), "sobrevoltaje": (2, 2, 0, 0),
        "sobrecorriente": (2, 3, 0), "boton": (0, 4, 0, 0), "sin_enlace": (2, 1, 0, 0),
    }
    for k, v in esperado.items():
        for nombre, r in (("firmware", fw), ("simulado", sim)):
            if r[k] != v:
                print(f"FALLA {nombre} {k}: {r[k]} != {v}")
                fallas += 1
    for nombre, r in (("firmware", fw), ("simulado", sim)):
        if not (1.4 <= r["t_subida"] <= 2.1): print("FALLA rampa subida", nombre, r["t_subida"]); fallas += 1
        if not (0.6 <= r["t_bajada"] <= 1.1): print("FALLA rampa bajada", nombre, r["t_bajada"]); fallas += 1
        if r["lazo_v"] is None: print("FALLA lazo V", nombre); fallas += 1
        if not (0.4 <= r["t_sin_enlace"] <= 0.9): print("FALLA timeout", nombre, r["t_sin_enlace"]); fallas += 1
    print("\nRESULTADO:", "TODO OK" if fallas == 0 else f"{fallas} diferencias/fallas")
    sys.exit(1 if fallas else 0)
