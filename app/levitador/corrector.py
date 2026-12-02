"""
corrector.py - Correccion automatica OPCIONAL de la altura (modalidad B).

Arquitectura preparada, APAGADA por defecto. Cuando se habilita:
    V_enviado = V_estimado(curva) + correccion
    correccion = Kp*e + Ki*integral(e)      e = altura_objetivo - altura_medida [mm]
- La correccion queda limitada a +/- max_corr_v alrededor del voltaje estimado:
  la curva de calibracion sigue mandando; la camara solo afina.
- Solo actua cuando la rampa termino, la vision es confiable y el error sale
  de una banda muerta. Si la vision falla, la correccion se congela.
- El resultado se convierte a PWM con la curva de la etapa y se envia al PIC
  con el mismo protocolo (las rampas del firmware siguen aplicando).
"""
from __future__ import annotations


class CorrectorAltura:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.integral = 0.0
        self.correccion = 0.0

    @property
    def habilitado(self) -> bool:
        return bool(self.cfg.get("habilitado", False))

    def reiniciar(self):
        self.integral = 0.0
        self.correccion = 0.0

    def paso(self, h_obj_mm: float, h_med_mm: float, dt: float) -> float:
        """Regresa la correccion de voltaje [V]."""
        e = h_obj_mm - h_med_mm
        lim = float(self.cfg.get("max_corr_v", 1.0))
        if abs(e) <= float(self.cfg.get("banda_mm", 5.0)):
            e_int = 0.0
        else:
            e_int = e
        kp, ki = float(self.cfg.get("kp", 0.01)), float(self.cfg.get("ki", 0.004))
        nuevo_i = self.integral + ki * e_int * dt
        u = kp * e_int + nuevo_i
        if -lim < u < lim:            # anti-windup: no integrar si esta saturado
            self.integral = nuevo_i
        self.correccion = max(-lim, min(lim, kp * e_int + self.integral))
        return self.correccion
