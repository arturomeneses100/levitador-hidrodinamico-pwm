# Etapa de potencia

## 1. El problema

En las pruebas con **fuente regulable** la bomba subió la pelota a unos 10 cm con 11.5 V y a unos 25 cm con 14–14.5 V. La meta es reproducir eso desde el PIC: **variar el voltaje DC de la bomba**.

Aplicar PWM directamente a la alimentación **no equivale a regular el voltaje**:

| Efecto de cortar la alimentación miles de veces por segundo | Consecuencia en la QWORK DC40 (brushless con driver interno) |
|---|---|
| El driver interno pierde alimentación en cada ciclo apagado | Se reinicia, pierde la sincronía del motor, zumba o se traba |
| Sus capacitores de entrada se cargan de golpe en cada flanco | Picos de corriente, calentamiento y desgaste del driver |
| El voltaje "promedio" depende de esos capacitores y de la carga | La relación PWM → velocidad es no lineal e irrepetible |
| No se parece a la prueba con la fuente regulable | La calibración voltaje–altura no sirve |

## 2. Opciones evaluadas

| Opción | Ventajas | Desventajas | Veredicto |
|---|---|---|---|
| PWM directo al MOSFET (versión 1) | Simple | Problemas de la tabla anterior | Solo para comparar (`IV=0`) |
| Buck "propio" conmutado por el PIC (MOSFET + bobina + diodo) | PWM = conmutación real | Driver de compuerta de lado alto, bobina, pérdidas; el PIC tendría que regular el voltaje él solo | Mucho riesgo para una práctica |
| Módulo de fuente programable por UART (tipo DPS) | Preciso | Caro; ya no es "PWM"; protocolo propietario | No |
| **Buck XL4016 + PWM filtrado inyectado en FB** | DC limpia, regulada y protegida; el PIC fija el voltaje con PWM; límite máximo por hardware | Hay que cambiar dos resistencias del módulo | **Elegida** |

## 3. Cómo funciona la solución elegida

```
 Fuente 24 V ──► Módulo buck XL4016 ──► (+) BOMBA (−) ──► MOSFET EN (RC0) ──► GND
                      ▲ FB                     │
                      │                        └──► divisor 33k/10k ──► AN0 (voltaje medido)
   RC2 (PWM 19.5 kHz) ─[2.2k]─┬─[2.7k]─────────┘ (al nodo FB)
                              ═ 2.2 µF
                              GND
```

El XL4016 regula para que su pin FB quede en **Vref = 1.25 V**. Normalmente lo hace con el divisor R1 (salida → FB) y R2 (FB → GND). Al inyectar corriente en FB desde el PWM filtrado (Vc = 0…5 V) a través de Rinj, la salida queda en:

```
Vout = Vref + R1 · ( Vref/R2 + (Vref − Vc)/Rinj )
```

Con **R1 = 10 kΩ, R2 = 1.1 kΩ, Rinj = 2.2 kΩ + 2.7 kΩ = 4.9 kΩ**:

| Situación | Vc | Vout |
|---|---|---|
| PWM del PIC al 100 % (`potencia 0`) | 5 V | **4.96 V** (mínimo) |
| PWM al 0 % (`potencia 1023`) | 0 V | **15.16 V** (máximo por hardware) |
| PIC en reset (RC2 en alta impedancia) | — | 1.25 · (1 + R1/R2) = **12.6 V**, pero la bomba está deshabilitada por EN |

La relación es inversa: más PWM en el pin da menos voltaje. El firmware la invierte (`IV=1`), así que en la aplicación **más "PWM de potencia" siempre significa más voltaje**: potencia = 1023 − duty.

- **Linealidad:** Vout ≈ 4.96 V + 0.00997 V × potencia (unos 10 mV por cuenta).
- **Ventajas de seguridad:**
  - El **techo de 15.16 V lo fija el hardware**: ninguna falla de firmware o de comunicación puede pasarlo.
  - El MOSFET de habilitación (RC0, con resistencia de 10 kΩ a GND) mantiene la bomba **apagada** durante el reset, la programación y cualquier falla.
  - El buck aporta su propio límite de corriente y su protección térmica.
- **Filtro RC:** 2.2 kΩ con 2.2 µF da una constante de unos 5 ms. El rizado en la salida queda por debajo de 50 mV, y las rampas del firmware son mucho más lentas que ese filtro.

## 4. Materiales de la etapa

| Cant. | Componente | Nota |
|---|---|---|
| 1 | Fuente **24 V DC, 3 A** o más | Basta con al menos 18 V (el buck necesita unos 2–3 V por encima de la salida) |
| 1 | Módulo **XL4016** (buck 8 A, 4–40 V) | Con disipador. Otros buck con FB accesible sirven: ver la sección 6 |
| 1 | Resistencia 10 kΩ 1 % (R1) | Reemplaza al trimmer de ajuste del módulo |
| 1 | Resistencia 1.1 kΩ 1 % (R2) | |
| 1 | Resistencia 2.2 kΩ + 1 de 2.7 kΩ (Rinj) | |
| 1 | Capacitor 2.2 µF cerámico o tantalio | Filtro del PWM |
| 1 | MOSFET de nivel lógico **IRLZ44N, IRL540N o IRLB8721** | Habilitación de la bomba, lado bajo, conexión directa al PIC |
| 1 | 100 Ω + 10 kΩ | Compuerta del MOSFET y su pull-down |
| (alt.) | **IRFZ44N** + optoacoplador **PC817** (o LTV-817, EL817, TLP521-1, 4N25/4N35) + 330 Ω + 10 kΩ + 10 kΩ | Si solo tienes MOSFET de compuerta estándar: ver [`conexiones.md`](conexiones.md#mosfet-de-habilitación-opciones) |
| 1 | Diodo Schottky 1N5822 | En antiparalelo con la bomba |
| 1 | Divisor 33 kΩ + 10 kΩ con 100 nF | Medición del voltaje (AN0) |
| 1 | ACS712-5A (opcional) | Medición de corriente (AN1) |
| 1 | Fusible 3 A + **paro de emergencia NC** | En el +24 V |

## 5. Puesta en marcha (SIN la bomba conectada)

1. **Ajusta el módulo:** identifica el pin FB del chip y el trimmer de ajuste (consulta la hoja de datos de tu módulo). Retira el trimmer y coloca **R1 entre la salida y FB, R2 entre FB y GND**. Antes de conectar el PIC, alimenta con 24 V: la salida debe medir unos **12.6 V**.
2. **Conecta la inyección:** RC2 → 2.2 kΩ → nodo (2.2 µF a GND) → 2.7 kΩ → FB. Une las tierras.
3. **Mide con multímetro**, usando la app en *Simulación = no* o un monitor serie:
   - `PA`, `CE1`, `AR`, `PW0` → unos **4.96 V**
   - `PW512` → unos **10.1 V**
   - `PW1023` → unos **15.2 V**
   - `PA`

   Con `CE1` la bomba queda deshabilitada aunque haya potencia.
4. **Autocalibra la etapa** desde *Calibración → Etapa de potencia → Autocalibrar* (necesita el divisor en AN0). Así la aplicación usa la curva PWM → V real de tu módulo.
5. Conecta la bomba y continúa con [`calibracion.md`](calibracion.md).

## 6. Otro buck, otra bomba u otro voltaje máximo

- **Vref distinto** (por ejemplo, LM2596 = 1.23 V): recalcula con la fórmula o con `levitador.calibracion.buck_teorico(pwm, r1, r2, rinj, vref)`.
- **Bomba de 24 V:** aumenta R1/R2 para subir el techo. Con R2 = 560 Ω, el techo queda en unos 26 V con fuente de 30 V. Ajusta también `VX` y el `v_max` del perfil.
- **Regla de diseño:** Vout(Vc = 0) **= el voltaje máximo que soporta tu bomba**. Así el límite lo pone el hardware.

## 7. Modo directo (comparación con la versión 1)

Con `IV=0` y `FQ=2` (1.22 kHz) el mismo firmware maneja la bomba con PWM directo al MOSFET, como en la versión 1. En la calibración se elige la etapa "directo": el voltaje mostrado es **el promedio Vin·PWM/1023, no un voltaje regulado**, y la aplicación lo indica. Sirve para que los alumnos comparen los dos enfoques.

## 8. Nota sobre el voltaje de la bomba

La QWORK es de **12 V nominales**. En las pruebas se llevó a 14.5 V (+20 %), y 30 cm requieren unos 15 V según el modelo.

- El perfil limita el voltaje a 15.0 V y la aplicación advierte cada vez que se pasa de 12 V.
- Vigila la temperatura y no la mantengas mucho tiempo arriba de 14 V.
- Si necesitas más altura de forma continua, conviene una bomba de 24 V. También ayuda revisar la hidráulica (boquilla de 4–5 mm, manguera corta y recta, bomba sumergida, sin fugas ni aire), porque la altura obtenida (≈ 25 cm) está muy por debajo de lo que la curva de 5 m de la bomba permitiría.
