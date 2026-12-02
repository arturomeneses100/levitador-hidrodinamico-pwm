"""
Levitador hidrodinamico v2 - Control PWM de potencia.

    python main.py

Modalidad A (sin camara) o B (con camara), mismo firmware y protocolo.
Ver README.md y docs/manual_operacion.md
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtWidgets import QApplication  # noqa: E402

from gui.ventana import Ventana  # noqa: E402
from levitador.nucleo import Nucleo  # noqa: E402


def main():
    app = QApplication(sys.argv)
    nucleo = Nucleo()
    v = Ventana(nucleo)
    v.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
