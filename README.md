# Levitador hidrodinámico v2 — Control PWM de potencia

Una pelota de unicel sostenida por un **chorro de agua vertical**. Desde una interfaz gráfica se **elige la altura (10 a 30 cm)**, la aplicación **calcula y muestra al instante el voltaje estimado** que necesita la bomba, y un **PIC18F4550** regula la **potencia de la bomba con PWM y rampas graduales**, a través de una etapa de potencia con convertidor buck.

Hay **dos modalidades** que usan el mismo firmware, el mismo protocolo y el mismo hardware:

- **A — sin cámara:** altura → curva de calibración → voltaje → PWM → bomba.
- **B — con cámara:** lo mismo, y además la cámara (OpenCV + ArUco) **mide la altura real** y grafica objetivo contra real.

> Es la **versión 2** del proyecto y vive en un repositorio independiente. La versión 1 (control PID de altura con cámara) sigue en `levitador-hidrodinamico-interfaz` y `levitador-hidrodinamico-pic`.

---

## 1. Contexto de la práctica

**Unidad:** Desarrollo de aplicaciones de control de procesos utilizando sistemas embebidos.

**Por qué una versión 2.** En las pruebas físicas, la bomba (QWORK DC40, 12 V, 800 L/h) solo elevaba la pelota de 20 a 25 cm con PWM directo. Con una **fuente regulable** se obtuvo:

| Voltaje | Altura aproximada |
|---|---|
| 11.5 V | 10 cm |
| 14–14.5 V | 25 cm |

Es decir, la altura **sí se puede fijar con el voltaje DC**, pero picar la alimentación de una bomba brushless con PWM no reproduce ese comportamiento. Esta versión cambia el enfoque: **el PWM del PIC fija el voltaje de un convertidor buck**, y la bomba recibe DC limpia, igual que con la fuente de laboratorio. Los detalles están en [`docs/etapa_potencia.md`](docs/etapa_potencia.md).

**Qué se aprende:**

- Diferencia entre **regular potencia con PWM directo** y **regular voltaje con un convertidor** (etapa de potencia, filtro RC, inyección en el pin de realimentación).
- **Control en lazo abierto con modelo**: curva de calibración experimental, modelo físico h = a(V − V0)², interpolación monótona y rango validado contra extrapolado.
- **Rampas de potencia** (limitación de la velocidad de cambio) y su efecto en una planta hidráulica.
- **Instrumentación**: diferencia entre un valor **estimado** (calculado) y uno **medido** (ADC o cámara).
- **Sistemas embebidos seguros**: watchdog de comunicación, fallas enclavadas, límites por hardware, protocolo con checksum y confirmación.
- **Visión artificial como instrumento de medición**, y la base para cerrar el lazo después (corrector opcional).

**Prácticas sugeridas:**

1. **Etapa de potencia:** medir PWM contra voltaje con multímetro y autocalibrar. Comparar con la fórmula teórica.
2. **Curva de la bomba:** registrar de 5 a 8 puntos voltaje–altura subiendo y bajando, y comparar el modelo cuadrático con una recta.
3. **Rampas:** misma altura con rampas rápidas y lentas. Observar el sobrepaso de la pelota (modalidad B) y el esfuerzo de la bomba.
4. **Estimado contra medido:** en la modalidad B, comparar la altura objetivo contra la real y explicar las diferencias.
5. **Lazo abierto contra corrección:** activar el corrector experimental y comparar el error.
6. **PWM directo contra buck** (`IV=0`): el mismo firmware maneja la bomba como en la versión 1. Comparar ruido, temperatura y repetibilidad.

---

## 2. Arquitectura

```
                     ┌────────────────────────── PC (Python) ─────────────────────────┐
 Webcam (solo B) ──► │ vision.py ─► altura real ─┐                                    │
                     │                           ▼                                    │
  GUI (PySide6) ───► │ nucleo.py: altura ─► CurvaAltura ─► V estimado ─► CurvaEtapa   │
                     │            ─► PWM objetivo ─► enlace.py (KA c/100 ms, OK/ER)   │
                     └──────────────────────────────────┬─────────────────────────────┘
                                                        │ 115200 bps, ASCII + checksum
                     ┌─────────────── PIC18F4550 (mismo firmware para A y B) ─────────┐
                     │ comandos ─► PWM objetivo ─► RAMPA (RU/RD cada RT ms)           │
                     │ ─► PWM aplicado ─► CCP1 ─► filtro RC ─► FB del buck            │
                     │ AN0 = V medido, AN1 = I medida, RC0 = EN bomba                 │
                     │ watchdog, sobre-V, sobre-I, botón de paro ─► estado seguro     │
                     └──────────────────────────────────┬─────────────────────────────┘
                                                        ▼
                       24 V ─► buck XL4016 (5–15.2 V) ─► bomba ─► MOSFET EN ─► GND
```

**Decisiones clave:**

- El **PIC no sabe si hay cámara**: recibe una referencia de potencia y aplica rampas y protecciones. Por eso cambiar de modalidad no requiere recompilar ni regrabar.
- **La calibración vive en Python**, en perfiles JSON por bomba: es fácil de editar, graficar y versionar.
- **Dos curvas separadas**: *altura ↔ voltaje* (bomba) y *voltaje ↔ PWM* (etapa). Si cambias la bomba, no recalibras la etapa, y al revés.
- **El voltaje máximo lo limita el hardware** (15.16 V por las resistencias del buck), además del firmware (`VX`) y el perfil (`v_max`).

---

## 3. Inicio rápido

```powershell
git clone https://github.com/arturomeneses100/levitador-hidrodinamico-pwm.git
cd levitador-hidrodinamico-pwm
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
cd app
python main.py
```

En la ventana: marca **Simulación** → **Conectar** → **ARMAR** → mueve la **altura** (el voltaje estimado aparece al instante) → **CONFIRMAR ALTURA**. Cambia a la **modalidad B** para ver la cámara simulada.

Con hardware: graba `firmware/levitador_pwm.c` (CCS C, una sola vez) y sigue el [manual de operación](docs/manual_operacion.md).

---

## 4. Documentación

| Documento | Contenido |
|---|---|
| [`docs/etapa_potencia.md`](docs/etapa_potencia.md) | Por qué no PWM directo, opciones evaluadas, diseño del buck con inyección en FB, cálculos, materiales y puesta en marcha |
| [`docs/conexiones.md`](docs/conexiones.md) | Pines del PIC18F4550 y diagrama completo |
| [`docs/calibracion.md`](docs/calibracion.md) | Modelo h = a(V − V0)², PCHIP, rango validado, procedimiento para agregar puntos, perfiles |
| [`docs/protocolo.md`](docs/protocolo.md) | Comandos, respuestas, checksum, estados, errores y rampa |
| [`docs/manual_operacion.md`](docs/manual_operacion.md) | Instalación, operación de las dos modalidades, seguridad y solución de problemas |

---

## 5. Estructura

```
levitador-hidrodinamico-pwm/
├── firmware/
│   └── levitador_pwm.c         PIC18F4550 @ 20 MHz, CCS C: PWM, rampas, protocolo, ADC, protecciones
├── app/
│   ├── main.py                 aplicación (python main.py)
│   ├── generar_marcadores.py   PDF de los ArUco ID0 / ID1 (400 mm)
│   ├── levitador/              lógica sin interfaz (probada sin Qt)
│   │   ├── nucleo.py           modalidades A/B, referencias, seguridad, CSV, autocalibración
│   │   ├── calibracion.py      CurvaAltura (modelo + PCHIP), CurvaEtapa, PerfilBomba, estimar()
│   │   ├── protocolo.py        comandos, checksum, telemetría
│   │   ├── enlace.py           serie / PIC simulado / firmware compilado + latido
│   │   ├── pic_simulado.py     réplica del firmware + modelo físico (modo simulación)
│   │   ├── vision.py           ArUco + color HSV (reutilizado de la v1, escala de 400 mm)
│   │   ├── camara_simulada.py  webcam sintética
│   │   ├── corrector.py        corrección opcional por error de altura (apagada)
│   │   └── config.py           config.json (parámetros del firmware, rampas, seguridad)
│   ├── gui/                    ventana, panel de cámara, diálogos de calibración y hardware
│   ├── perfiles/               qwork_dc40_12v.json (curva inicial con tus mediciones)
│   └── marcadores/             aruco_id0.pdf, aruco_id1.pdf
├── docs/
├── pruebas/
│   ├── test_calibracion_protocolo.py
│   ├── test_nucleo.py              modalidades A/B, autocalibración, corrector, seguridad
│   ├── test_firmware_vs_simulado.py  el firmware C real compilado con gcc contra Python
│   └── firmware_host/ccs_host.h    adaptador para compilar el firmware en la PC
├── requirements.txt
└── LICENSE (MIT)
```

---

## 6. Qué se reutilizó de la versión 1

| De la v1 | En la v2 |
|---|---|
| Visión ArUco + HSV, calibración de color con un clic, filtros | `vision.py`, con la escala ajustada a 400 mm |
| Cámara simulada, modo simulación, CSV | Rehechos para el nuevo modelo físico |
| PIC18F4550 + CCS, UART con buffer circular, Timer1 de 1 ms, watchdog, botón de paro | Ampliados: protocolo con checksum, ACK, ADC y fallas enclavadas |
| PySide6 + pyqtgraph, paro con Espacio, estados con color | Nueva ventana con modalidades A/B |
| **No se reutilizó:** el PID de altura en el PIC | Reemplazado por la regulación de potencia con rampas y la curva de calibración en Python |

---

## 7. Verificación

Las pruebas de `pruebas/` se ejecutaron con estos resultados:

- **Firmware C real** (compilado con gcc mediante `ccs_host.h`) contra la **réplica en Python**, con el mismo escenario: identificación, OK/ER, límites, checksum incorrecto, rampas de subida y bajada, PWM de arranque, lazo de voltaje (12.000 V → 11.975 V medidos), detener con rampa, sobrevoltaje, sobrecorriente, botón de paro y pérdida de enlace (falla a los 0.5 s). **Respuestas idénticas.**
- **Núcleo de punta a punta** con el firmware C y con el simulado:
  - modalidad A: 20 cm → 13.46 V estimados, medidos 13.41 V con el firmware C;
  - rampa hasta PWM 852;
  - 28 cm pide confirmación y 32 cm se bloquea;
  - modalidad B con cámara simulada; el corrector opcional reduce el error de 1.8 a 0.6 cm;
  - falla de visión;
  - autocalibración de la etapa.
- **Visión**: error menor a 1 mm entre 0 y 35 cm con la cámara simulada.
- **PCHIP** propio idéntico al de scipy (diferencia < 1e-14), sin depender de scipy.

> **Pendiente de prueba física:** la compilación en CCS PIC C (se verificó la sintaxis C y la lógica con gcc), la interfaz con PySide6 real (se probó con stubs de Qt), y la etapa de potencia y la bomba reales. Las ganancias del lazo de voltaje y los valores de rampa son puntos de partida.

---

## 8. Licencia

[MIT](LICENSE) © 2026 Arturo Elfego Meneses Flores — DUAL ARD / UTHH.
