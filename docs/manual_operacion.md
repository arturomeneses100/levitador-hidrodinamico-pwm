# Manual de instalación y operación

## 1. Instalación (Windows, Linux o macOS)

Requiere **Python 3.10 o más reciente**.

```powershell
git clone https://github.com/arturomeneses100/levitador-hidrodinamico-pwm.git
cd levitador-hidrodinamico-pwm
python -m venv .venv
.venv\Scripts\activate              # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
cd app
python main.py
```

**Firmware:** abre `firmware/levitador_pwm.c` en CCS PIC C Compiler (PCH 5.x), compila (F9) y graba el `.hex` con PICkit o MPLAB IPE. **Se graba una sola vez**: ambas modalidades y todos los parámetros funcionan con el mismo `.hex`.

## 2. Primera vez: probar sin hardware

1. Marca **Simulación** → **Conectar** → **ARMAR**.
2. Mueve la altura objetivo: el **voltaje y el PWM estimados** cambian al instante, sin enviar nada.
3. Pulsa **CONFIRMAR ALTURA** y observa la rampa en la gráfica de PWM.
4. Cambia a la **modalidad B**: se abre una cámara simulada y aparece la altura real.

## 3. Primera vez con hardware

1. Verifica la etapa de potencia **sin bomba**: [`etapa_potencia.md`](etapa_potencia.md#5-puesta-en-marcha-sin-la-bomba-conectada).
2. Conecta el USB-serial. Elige el **Puerto PIC** → **Conectar**. La aplicación:
   - identifica el PIC (`ID`);
   - lo deja en **PARO**;
   - envía **todos los parámetros** (`config.json` → firmware) y los confirma uno por uno;
   - lee la configuración del PIC.
3. Revisa *Hardware y seguridad*. Debe haber `SV=1` si instalaste el divisor y `IV=1` si usas el buck.
4. *Calibración → Etapa → Autocalibrar*.
5. Conecta la bomba (con agua). **ARMAR**, elige 12 cm y **CONFIRMAR**.

## 4. Operación

```
 ┌───────────┐  ARMAR   ┌──────────┐  CONFIRMAR ALTURA   ┌──────────────────┐
 │   PARO    │ ───────► │  ACTIVO  │ ──────────────────► │ rampa hasta el   │
 └───────────┘          │ (PWM 0)  │                     │ PWM objetivo     │
      ▲                 └──────────┘                     └──────────────────┘
      │ PARO / Espacio / botón / falla      DETENER → rampa de bajada hasta 0
```

| Control | Qué hace |
|---|---|
| **Altura objetivo** (10–30 cm) | Calcula **al instante** el voltaje y el PWM estimados, la validez y la duración de la rampa. **No envía nada** |
| **CONFIRMAR ALTURA** | Envía `HT` (altura) y `PW` (y `VT` en el lazo de voltaje) al PIC. Pide confirmación si la altura no está validada |
| **ARMAR** | Pone el PIC en ACTIVO con PWM 0 |
| **DETENER (rampa)** | Baja la bomba gradualmente hasta apagarla |
| **PARO (Espacio)** | Paro inmediato: bomba deshabilitada al instante |
| **Rampas** | Subida y bajada en PWM por paso, más el intervalo. Se aplican al momento, incluso durante una transición. Junto a cada valor se muestran PWM/s y V/s |
| **Grabar CSV** | Guarda en `app/registros/` las columnas t, modalidad, altura objetivo, V estimado, PWM objetivo y aplicado, V estimado aplicado, **V medido**, corriente, **altura real**, estado y error |

**Panel "Estado actual": qué es cálculo y qué es medición**

| Indicador | Tipo |
|---|---|
| V objetivo (estimado) | **Cálculo** de la curva |
| PWM objetivo / PWM aplicado | Reportados por el PIC |
| V aplicado (estimado por PWM) | **Cálculo**: PWM aplicado → curva de la etapa |
| V MEDIDO (sensor) | **Medición** física en AN0. Dice "sin sensor" si `SV=0` |
| Altura real (cámara) | **Medición** por visión (solo en la modalidad B) |

## 5. Modalidad B (con cámara)

- **Montaje:** fondo negro mate, pelota naranja fluorescente de 50 mm y boquilla forrada de negro, como en la versión 1.
- **Marcadores:** con `python generar_marcadores.py` (desde `app/`) se imprimen al 100 % y se enmican mate.
  - **ID 0:** centro a la altura de la salida de la boquilla.
  - **ID 1:** centro **400 mm** arriba.
  - El poste va a un lado del chorro, a la misma distancia de la cámara.
- **Cámara:** a unos 0.8 m, girada 90° (en la aplicación, Rotación = 90).
- **Ajustes:** Abrir cámara → quita la exposición automática → **Calibrar color** (clic sobre la pelota) → verifica con *Ver máscara*.
- **Gráficas:** altura objetivo contra altura real, PWM y voltaje.
- **Corrección automática:** en *Hardware y seguridad* está la **corrección automática (experimental)**, apagada por defecto. Cuando se activa, ajusta el voltaje en ±1 V como máximo alrededor del estimado, solo cuando la rampa terminó y la visión es confiable.

Al volver a la modalidad A, la cámara se cierra.

## 6. Seguridad

| Condición | Detección | Respuesta |
|---|---|---|
| Paro de emergencia | Botón **PARO** / Espacio / botón RB0 / hongo NC | Bomba deshabilitada al instante (el hongo corta la energía) |
| Aplicación congelada o cable desconectado | El PIC no recibe `KA` en `TO` ms (500) | **FALLA 1**: bomba apagada; hay que re-armar a propósito |
| El PIC no responde | La PC no recibe telemetría en 1 s | Indicador "SIN RESPUESTA" |
| Sobrevoltaje | AN0 > `VX` durante 30 ms | **FALLA 2** |
| Sobrecorriente | AN1 > `IX` durante 30 ms | **FALLA 3** |
| Límites de voltaje y PWM | `v_max` del perfil, `LX`, **techo de hardware de 15.16 V** | No se envían referencias fuera de límite |
| Altura no alcanzable | Estimación > `v_max` o > PWM máximo | Botón desactivado |
| Altura no validada | Fuera del rango medido | Confirmación explícita |
| Falla de visión (modalidad B) | La pelota no se ve durante 1.5 s con la bomba encendida | Aviso; opcionalmente **detener** con rampa |
| Reset del PIC | — | EN con pull-down → bomba apagada; el PIC arranca en PARO |

## 7. Solución de problemas

| Síntoma | Revisión |
|---|---|
| "El PIC no respondió a ID" | Puerto equivocado, TX/RX cruzados, falta tierra común o 115200 bps |
| FALLA 1 al poco tiempo | Cable USB flojo, PC saturada, `TO` muy bajo |
| V medido muy distinto del estimado | Autocalibra la etapa; revisa `RV` (divisor) y que el 5 V del PIC sea estable |
| La bomba no gira a PWM bajo | Está bajo el voltaje de arranque: usa `LN` (PWM de arranque) o sube la altura mínima |
| La altura real no coincide con la objetivo | Normal al principio: agrega puntos a la curva (ver [`calibracion.md`](calibracion.md)) |
| FALLA 2 sin razón | `SV=1` sin divisor conectado (lectura flotante), o `VX` demasiado bajo |
| No se puede cambiar `IV` / `FQ` | Solo se cambian en PARO (ER 3) |

## 8. Pruebas automáticas

```powershell
python pruebas\test_calibracion_protocolo.py
python pruebas\test_nucleo.py
python pruebas\test_firmware_vs_simulado.py      # requiere gcc (Linux, WSL o MSYS2)
```
