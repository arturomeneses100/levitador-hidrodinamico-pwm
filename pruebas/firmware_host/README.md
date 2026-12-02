# Firmware en la PC (solo pruebas)

`ccs_host.h` permite compilar **el mismo** `firmware/levitador_pwm.c` con gcc,
definiendo `HOST_TEST`. Reemplaza las funciones de CCS:

| CCS | En la PC |
|---|---|
| UART (`fgetc`, `fprintf`) | stdin / stdout |
| `set_pwm1_duty`, `output_high(EN)` | se reportan por stderr como `HW,duty,en,divisor` |
| `read_adc()` | modelo del buck XL4016 (R1=10k, R2=1.1k, Rinj=4.9k) y de la bomba |
| `INT0` (botón de paro) | el byte `0x01` |
| Timer1 | reloj monotónico de la PC |

En el PIC **no se usa** este archivo: las líneas `#ifdef HOST_TEST` no
cambian nada al compilar con CCS.

```bash
gcc -DHOST_TEST -Ipruebas/firmware_host -o levitador_fw_host firmware/levitador_pwm.c
python pruebas/test_firmware_vs_simulado.py      # lo compila y lo prueba solo
```

En Windows se puede usar gcc de MSYS2/MinGW o WSL. Si no hay gcc, la prueba se omite.
