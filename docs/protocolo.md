# Protocolo serie PC ↔ PIC (levitador PWM v2)

- **Físico:** UART del PIC18F4550 (RC6/TX, RC7/RX), **115200 bps 8N1**.
- **Formato:** líneas ASCII terminadas en `\n` (se acepta también `\r`), de hasta 31 caracteres.
- **Checksum:** `*HH` al final, donde HH es el **XOR de todos los caracteres anteriores al `*`**, en hexadecimal con mayúsculas. Es opcional en los comandos (la aplicación siempre lo envía) y está siempre presente en las respuestas.
- **Confirmación:** cada comando de configuración se responde con `OK,<cmd>,<valor aplicado>` (el valor ya viene limitado al rango) o con `ER,<código>,<cmd>`.

```python
def checksum(t):            # "PW600" -> "31"
    cs = 0
    for c in t: cs ^= ord(c)
    return f"{cs:02X}"
```

## Comandos (PC → PIC)

| Cmd | Valor | Rango | Descripción |
|---|---|---|---|
| `KA` | — | | Latido. **No responde**; solo refresca el watchdog |
| `AR` | — | | **Armar**: pasa a ACTIVO, limpia fallas y pone el objetivo en 0 |
| `PA` | — | | **Paro inmediato**: bomba deshabilitada y PWM al mínimo |
| `DE` | — | | Detener **con rampa** (objetivo = 0) |
| `PW` | n | 0–LX | **PWM objetivo** (potencia). Solo en ACTIVO |
| `VT` | mV | 0–VX | Voltaje objetivo (modo `MD1`). Solo en ACTIVO |
| `HT` | mm | 0–2000 | Altura objetivo (informativa; aparece en la telemetría) |
| `RU` | n | 1–1023 | Rampa de **subida**: cuentas por paso |
| `RD` | n | 1–1023 | Rampa de **bajada**: cuentas por paso |
| `RT` | ms | 5–1000 | **Intervalo** entre pasos de rampa |
| `LX` | n | 0–1023 | PWM máximo |
| `LN` | n | 0–1023 | PWM de arranque: al salir de 0 salta a este valor |
| `IV` | 0/1 | | 1 = etapa buck por FB (invertida), 0 = PWM directo. Solo en PARO |
| `FQ` | 0–2 | | Frecuencia del PWM: 19.5 kHz / 4.88 kHz / 1.22 kHz. Solo en PARO |
| `TO` | ms | 100–5000 | Watchdog: sin mensajes durante este tiempo → FALLA |
| `TP` | ms | 20–2000 | Periodo de la telemetría |
| `MD` | 0/1 | | 0 = PWM con rampa, 1 = lazo de voltaje (requiere `SV1`) |
| `KV` | real | 0–50 | Ganancia del lazo de voltaje [cuentas/(V·paso)] |
| `SV` | 0/1 | | Sensor de voltaje instalado (AN0) |
| `RV` | n | 1000–20000 | Relación del divisor ×1000 (33k/10k → 4300) |
| `VX` | mV | 1000–30000 | Umbral de sobrevoltaje |
| `SI` | 0/1 | | Sensor de corriente instalado (AN1, ACS712) |
| `IO` | n | 0–1023 | Offset del ADC a 0 A |
| `IS` | mV/A | 10–2000 | Sensibilidad (ACS712-5A = 185) |
| `IX` | mA | 100–10000 | Umbral de sobrecorriente |
| `CE` | 0/1 | | Calibrar etapa: 1 = bomba deshabilitada aunque haya potencia |
| `CF` | — | | Pide la configuración (`C` y `S`) |
| `ST` | — | | Pide la telemetría inmediata |
| `ID` | — | | Identificación |

## Respuestas (PIC → PC)

| Línea | Campos |
|---|---|
| `T,est,err,pwm_obj,pwm_apl,v_mV,i_mA,h_mm,md,vt_mV,en` | **Telemetría** cada `TP` ms. `v_mV` / `i_mA` = −1 si no hay sensor. `en` = 1 si la bomba está habilitada |
| `OK,XX,valor` | Comando aceptado (valor aplicado) |
| `ER,código,XX` | 1 = desconocido, 2 = checksum incorrecto, 3 = no permitido en este estado |
| `C,RU,RD,RT,LX,LN,IV,FQ,TO,TP,MD,KV` | Configuración, parte 1 |
| `S,SV,RV,VX,SI,IO,IS,IX,CE` | Configuración, parte 2 |
| `E,texto` | Eventos: `FALLA_SIN_ENLACE`, `FALLA_SOBREVOLTAJE`, `FALLA_SOBRECORRIENTE`, `PARO_BOTON` |
| `I,LEVITADOR-PWM,2.0` | Identificación (al arrancar y con `ID`) |

## Estados y errores

| `est` | Estado | Bomba | Sale con |
|---|---|---|---|
| 0 | PARO | deshabilitada | `AR` |
| 1 | ACTIVO | aplica el PWM con rampas | `PA`, botón, falla |
| 2 | FALLA | deshabilitada (enclavada) | `AR` (se limpia y se re-arma a propósito) |

| `err` | Significado |
|---|---|
| 0 | Sin error |
| 1 | Pérdida de comunicación (no llegó ningún mensaje en `TO` ms) |
| 2 | Sobrevoltaje (3 lecturas seguidas > `VX`) |
| 3 | Sobrecorriente (3 lecturas seguidas > `IX`) |
| 4 | Paro por botón (RB0) |
| 5 | Paro desde la PC |

## Rampa

Cada `RT` ms, el PWM aplicado se acerca al objetivo:

- si `aplicado < objetivo`: avanza `RU` (o salta a `LN` cuando parte de 0);
- si `aplicado > objetivo`: retrocede `RD` (al ir a 0, por debajo de `LN` pasa directo a 0).

**Velocidad = RU / RT** (cuentas por segundo). Con el buck, 1 cuenta ≈ 10 mV. Los valores por defecto `RU=2, RD=4, RT=20 ms` equivalen a unos 1 V/s de subida y 2 V/s de bajada.

La **habilitación** (`en`) vale 1 solo si el estado es ACTIVO, el PWM aplicado es mayor que 0 y `CE` = 0.

## Ejemplo de sesión

```
PIC → I,LEVITADOR-PWM,2.0*58
PC  → PA*11                    PIC → OK,PA,0*25
PC  → SV1*34 ...               (parámetros, cada uno con OK)
PC  → AR*13                    PIC → OK,AR,1*26
PC  → HT200*2E                 PIC → OK,HT,200*2A
PC  → PW852*38                 PIC → OK,PW,852*3C
PIC → T,1,0,852,40,5361,-1,200,0,0,1*70      (rampa subiendo)
PIC → T,1,0,852,852,13455,-1,200,0,0,1*7C    (llegó al objetivo)
PC  → KA*0A (cada 100 ms)
PC  → DE*01                    PIC → OK,DE,0*35   (baja con rampa)
```
