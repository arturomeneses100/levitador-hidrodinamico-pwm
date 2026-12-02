# Calibración voltaje–altura

El sistema usa **dos curvas independientes**:

| Curva | Relaciona | Depende de | Dónde se guarda |
|---|---|---|---|
| **Altura** | voltaje en la bomba ↔ altura de la pelota | bomba, boquilla, hidráulica, pelota | `app/perfiles/<bomba>.json` |
| **Etapa** | PWM (potencia) ↔ voltaje de salida | buck, resistencias, 5 V del PIC | `app/config.json` |

**Flujo:** altura elegida → *curva de altura* → **voltaje estimado** → *curva de etapa* → **PWM objetivo** → PIC.

## 1. Modelo inicial

La altura de un chorro vertical es proporcional al cuadrado de la velocidad del agua (h = v²/2g), y la velocidad de la bomba crece aproximadamente con el voltaje por encima del voltaje en el que empieza a girar. Por eso el modelo físico es:

```
h = a · (V − V0)²        para V > V0
```

Con las mediciones iniciales (prueba manual con fuente regulable):

| V | h |
|---|---|
| 11.5 V | 10 cm |
| 14.25 V (14–14.5) | 25 cm |

resulta **a = 0.447 cm/V², V0 = 6.77 V**, y por lo tanto:

| Altura | 10 | 15 | 20 | 25 | 30 cm |
|---|---|---|---|---|---|
| Voltaje estimado | 11.50 | 12.56 | 13.46 | 14.25 | **14.96 V (extrapolado)** |

**No se asume linealidad.** Con estos dos puntos, una recta daría 12.88 V a 17.5 cm, y el modelo da 13.03 V.

## 2. Cómo se calcula con más puntos

| Puntos | Dentro del rango medido | Fuera del rango medido |
|---|---|---|
| 2 | modelo físico ajustado | modelo físico (**no validado**) |
| 3 o más | **interpolación PCHIP** (curva suave y monótona que pasa por las mediciones, sin oscilar) | modelo físico desplazado para empatar con el borde (**no validado**) |

- Las mediciones repetidas (mismo voltaje o misma altura) se promedian.
- El modelo se reajusta por mínimos cuadrados con todos los puntos, regresando sqrt(h) contra V.
- El diálogo de calibración muestra a, V0, el error RMS del modelo y si los datos son monótonos.
- Se puede forzar el método: `auto`, `modelo` o `interpolacion`.

## 3. Validaciones al elegir una altura

| Condición | Resultado |
|---|---|
| Dentro del rango medido | **VALIDADO** (verde) |
| Fuera del rango medido | **EXTRAPOLADO** (naranja); al confirmar, se pide aprobación explícita |
| V estimado > `v_max` del perfil | **NO ALCANZABLE**: el botón se desactiva y no se envía |
| PWM necesario > PWM máximo de la etapa | **NO ALCANZABLE** |
| V < voltaje de arranque | Aviso: la bomba puede no girar |
| V > voltaje nominal | Aviso de temperatura y vida útil |

La interfaz siempre ofrece de 10 a 30 cm, pero **no garantiza** alturas fuera de lo medido.

## 4. Procedimiento para agregar mediciones

1. Conecta, arma y confirma una altura (por ejemplo, 15 cm).
2. Espera a que la rampa termine y la pelota se estabilice (unos 5 s).
3. Mide la altura real:
   - **Modalidad B:** la cámara la muestra (base de la pelota sobre la boquilla).
   - **Modalidad A:** usa regla o flexómetro desde la boquilla hasta la base de la pelota.
4. *Calibración → Agregar punto*. Se prellenan:
   - el **voltaje MEDIDO**, si hay sensor (`SV1`); si no, el estimado, marcado como "estimado";
   - la altura de la cámara, en la modalidad B.

   Corrige los valores si hace falta y agrega una nota (por ejemplo, "boquilla 5 mm, agua fría").
5. Repite con unos 5 puntos repartidos entre 10 y 30 cm. Se recomienda medir **subiendo y bajando**: si hay diferencias, existe histéresis y conviene promediar.
6. El perfil se guarda solo. Con *Guardar como nuevo perfil* creas uno para otra bomba.

> Para que la curva sea útil, el voltaje del punto debe ser el **real en la bomba**. Con el sensor de AN0 se registra automáticamente; sin sensor, mídelo con multímetro y escríbelo.

## 5. Calibración de la etapa (PWM → V)

- **Teórica:** sale de las resistencias (4.96 V a 15.16 V, lineal).
- **Autocalibración:** necesita el sensor en AN0. Pone `CE1` (bomba deshabilitada), barre el PWM de 0 al máximo en escalones de 64, promedia el voltaje medido de cada escalón y reemplaza la curva. Revisa la gráfica y pulsa *Guardar*.
- **Lazo de voltaje (`MD1`, opcional):** el PIC corrige solo el PWM para que el voltaje medido iguale al objetivo. Útil si la fuente de 24 V varía con la carga.

## 6. Perfiles

`app/perfiles/qwork_dc40_12v.json`:

```json
{
  "nombre": "QWORK DC40 12V 800 L/h 5 m",
  "v_nominal": 12.0, "v_max": 15.0, "v_arranque": 7.5,
  "h_min_ui": 10.0, "h_max_ui": 30.0, "metodo": "auto",
  "rampa_sub": 2, "rampa_baj": 4, "rampa_t": 20,
  "puntos": [ {"v": 11.5, "h_cm": 10.0, ...}, {"v": 14.25, "h_cm": 25.0, ...} ]
}
```

Cada perfil guarda su curva, sus límites de voltaje y las rampas sugeridas para esa bomba y ese flujo.
