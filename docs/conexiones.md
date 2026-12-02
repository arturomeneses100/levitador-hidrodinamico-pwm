# Conexiones (PIC18F4550, encapsulado DIP-40)

## Tabla de pines

| Pin | Señal | Conexión |
|---|---|---|
| 1 | MCLR | 10 kΩ a +5 V (botón de reset a GND opcional) |
| 2 | RA0/AN0 | **Voltaje medido**: punto medio del divisor 33 kΩ (a la salida del buck) / 10 kΩ (a GND), con 100 nF a GND |
| 3 | RA1/AN1 | **Corriente** (opcional): salida del ACS712-5A, con 100 nF a GND |
| 11, 32 | VDD | +5 V regulados (7805 o buck de 5 V) + 100 nF en cada par |
| 12, 31 | VSS | GND común |
| 13, 14 | OSC1/OSC2 | Cristal de 20 MHz + 2 × 22 pF |
| 15 | RC0 | **EN_BOMBA** → 100 Ω → compuerta del MOSFET de nivel lógico (10 kΩ de compuerta a GND). Con IRFZ44N, ver la [sección de MOSFET](#mosfet-de-habilitación-opciones) |
| 17 | RC2/CCP1 | **PWM** → 2.2 kΩ → nodo con 2.2 µF a GND → 2.7 kΩ → **FB del buck** |
| 25 | RC6/TX | → RX del adaptador USB-serial TTL de 5 V |
| 26 | RC7/RX | ← TX del adaptador USB-serial |
| 33 | RB0/INT0 | Botón de paro NA a GND (pull-up interno activado) |
| 19 | RD0 | LED verde + 330 Ω (parpadea rápido = ACTIVO) |
| 20 | RD1 | LED rojo + 330 Ω (encendido = PARO o FALLA) |
| 18 | VUSB | Sin conectar |

## Diagrama

```
                       +24 V ──[fusible 3 A]──[PARO hongo NC]──┬──────────────┐
                                                               │              │
                                                         ┌─────┴─────┐        │
                                                         │  XL4016   │        │
                                     R1 10k   ┌──────────┤ OUT    IN ├────────┘
                    ┌────────────────/\/\/────┤          │           │
                    │                         │   FB ────┤ FB    GND ├───┐
                    │       R2 1.1k           │          └───────────┘   │
                    │    ┌──/\/\/──┐          │                          │
                    │    │         │          │                          │
 RC2 ─[2.2k]─┬─[2.7k]────┘ (FB)   GND         ├──► 33k ─┬─ 10k ─ GND     │
             ═ 2.2µF                          │         └──► AN0 (100nF) │
            GND                               │                          │
                                              ├──────── (+) BOMBA        │
                                              │             (−)          │
                                    1N5822 ▲  │              │           │
                                 (cátodo a +) └──────────────┤           │
                                                           DRAIN         │
 RC0 ─[100Ω]──┬── GATE  IRLZ44N (o IRL540N, IRLB8721)                    │
            [10k]       SOURCE ──────────────────────────────────────────┤
              │                                                          │
 GND ─────────┴──── GND común: PIC, 7805, USB-serial, buck, fuente ──────┘
```

- **Tierra común** entre la fuente, el buck, el PIC y el adaptador USB-serial. La corriente de la bomba vuelve directo al buck y a la fuente, no por las pistas del PIC: conexión en estrella.
- El divisor de AN0 mide la **salida del buck**. Por eso con `CE1` se puede calibrar la etapa con la bomba deshabilitada.
- El ACS712 va en serie con el (+) de la bomba, si se usa.
- No conectes el pin de 5 V del adaptador USB-serial si el PIC ya tiene su 7805.

## MOSFET de habilitación: opciones

### Opción 1 (diseño original): MOSFET de nivel lógico, conexión directa

Con cualquiera de estos **no cambia nada**: conexiones, resistencias y firmware quedan iguales.

| MOSFET | Voltaje máx. | Resistencia de encendido con 4.5–5 V en la compuerta | Nota |
|---|---|---|---|
| **IRLZ44N** | 55 V | ≈ 25 mΩ | Referencia del diseño |
| **IRL540N** | 100 V | ≈ 53 mΩ | Disipa ≈ 0.1 W con 1.5 A |
| **IRLB8721** | 30 V | ≈ 16 mΩ | El MOSFET ve como máximo unos 15 V |

Los tres vienen en TO-220 con el mismo orden de patas: **compuerta, drenador, fuente** (de izquierda a derecha, con la cara impresa hacia ti). Con la corriente de la bomba no necesitan disipador.

### Opción 2: IRFZ44N (compuerta estándar) con optoacoplador

El **IRFZ44N** solo tiene garantizada su resistencia de encendido con **10 V** en la compuerta, y su voltaje de umbral es de 2 a 4 V. Con los 5 V del PIC puede quedar medio encendido: se calienta, le quita voltaje a la bomba y esa caída **no aparece** en el "V medido", porque el divisor mide antes del MOSFET. La solución es darle unos 12 V en la compuerta con un optoacoplador. Lo mismo aplica a otros MOSFET de compuerta estándar (IRF540N, IRF3205, IRFZ46N…).

```
                   +24 V
                     │
               4 C ──┘
 RC0 ─330Ω─ 1 A  ┌────────┐
            2 K  │ PC817  │ 3 E ──10k──┬──── GATE  IRFZ44N
 GND ─────────── └────────┘            │
                                     10k        (zener 12 V de compuerta a GND, opcional)
                                       │
 GND ──────────────────────────────────┴──── SOURCE
```

| Ajuste | Valor | Por qué |
|---|---|---|
| LED del optoacoplador | RC0 → **330 Ω** → ánodo; cátodo a GND | ≈ 11 mA; el pin del PIC soporta 25 mA |
| Colector | a **+24 V** | Fuente para cargar la compuerta |
| Divisor de compuerta | **10 kΩ** (emisor → compuerta) + **10 kΩ** (compuerta → GND) | Compuerta ≈ **12 V**: el IRFZ44N enciende por completo. **Nunca 24 V directos**: la compuerta soporta máximo ±20 V |
| Zener de 12 V (opcional) | Entre compuerta (cátodo) y fuente | Protección si cambias de fuente |
| Resistencia de 100 Ω de la compuerta | **Se quita** | El divisor ya limita la corriente |
| Firmware y aplicación | **Sin cambios** | La lógica no se invierte: RC0 en alto = bomba habilitada |
| Seguridad | **Se conserva** | En reset o con RC0 en bajo, el optoacoplador no conduce y la resistencia de 10 kΩ a GND apaga el MOSFET |

**Divisor según el voltaje de la fuente** (compuerta entre 10 y 15 V):

| Fuente | Emisor → compuerta | Compuerta → GND | Compuerta resultante |
|---|---|---|---|
| 12 V | 100 Ω | 10 kΩ | ≈ 11.8 V |
| 19 V (eliminador de laptop) | 4.7 kΩ | 10 kΩ | ≈ 12.8 V |
| **24 V** | **10 kΩ** | **10 kΩ** | **≈ 12 V** |
| 30 V | 15 kΩ | 10 kΩ | ≈ 12 V |

**Optoacopladores que funcionan igual:**

| Optoacoplador | Encapsulado y patas | Ganancia mínima de corriente | Voltaje máx. | Nota |
|---|---|---|---|---|
| **PC817** | DIP-4: 1 ánodo, 2 cátodo, 3 emisor, 4 colector | 50 % | 35 V | El más común |
| **LTV-817 / EL817** | DIP-4, igual que el PC817 | 50 % | 35 V | Equivalentes directos |
| **TLP521-1 / TLP621** | DIP-4, igual que el PC817 | 50 % | 55 V | |
| **4N25 / 4N35** | DIP-6: 1 ánodo, 2 cátodo, **4 emisor, 5 colector**, 6 base (sin conectar) | 20 % / 100 % | 30 V | Cuida el orden de patas distinto |

El divisor de compuerta consume unos 1.2 mA, y hasta el 4N25 (11 mA × 20 % = 2.2 mA) los entrega con margen.

**Modo directo** (`IV=0`, PWM en la compuerta del MOSFET): con el optoacoplador usa **solo `FQ=2` (1.22 kHz)**. El optoacoplador y el divisor tardan unos 20–30 µs en cada flanco, lo cual es aceptable en un periodo de 820 µs pero no a 19.5 kHz. Para ese modo es mejor un MOSFET de nivel lógico.

**Comprobación** (para cualquier opción): con la bomba encendida a unos 14 V, mide el voltaje entre drenador y fuente. Debe ser **menor a 0.1 V**. Si pasa de 0.3 V o el MOSFET se calienta, no está encendiendo por completo.

## Fuente de 5 V para el PIC

Usa un 7805 alimentado desde los 24 V, con disipador (disipa unos 19 V × 30 mA ≈ 0.6 W), o mejor un mini buck de 5 V. La precisión del 5 V afecta la escala del ADC y la del PWM inyectado; la autocalibración de la etapa compensa ambas.

## Compatibilidad con el montaje de la versión 1

Si conservas la placa de la versión 1 (PWM directo de RC2 al MOSFET de la bomba), el mismo firmware funciona con `IV=0` y `FQ=2`. En ese caso RC0 no se usa, y en la calibración se elige la etapa "directo". Ver [`etapa_potencia.md`](etapa_potencia.md#7-modo-directo-comparación-con-la-versión-1).
