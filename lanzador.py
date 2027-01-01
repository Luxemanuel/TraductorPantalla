# -*- coding: utf-8 -*-
"""
Lanzador del Traductor de Pantalla (lo que se convierte en el .exe).

La "base" (este .exe + librerías + modelos) cambia poco. El código del programa vive en
la carpeta "app" junto al .exe: las actualizaciones ligeras solo reemplazan esa carpeta.
Si "app" no existe o su código no arranca, se prueba la copia anterior ("app_anterior") y,
si tampoco, la copia del código que viene dentro del .exe.
"""
import os
import sys
import traceback

VERSION_BASE = 6

if getattr(sys, "frozen", False):
    _base = os.path.dirname(sys.executable)
else:
    _base = os.path.dirname(os.path.abspath(__file__))
os.environ["TRADUCTOR_VERSION_BASE"] = str(VERSION_BASE)


def _olvidar(carpeta):
    """Quita de memoria lo que se cargó desde esa carpeta, para poder probar otra copia."""
    while carpeta in sys.path:
        sys.path.remove(carpeta)
    pref = os.path.normcase(os.path.abspath(carpeta)) + os.sep
    for nombre, mod in list(sys.modules.items()):
        ruta = getattr(mod, "__file__", None)
        if ruta and os.path.normcase(os.path.abspath(ruta)).startswith(pref):
            del sys.modules[nombre]


def _cargar():
    fallos = []
    for nombre in ("app", "app_anterior"):
        carpeta = os.path.join(_base, nombre)
        if not os.path.isfile(os.path.join(carpeta, "traductor_pantalla.py")):
            continue
        sys.path.insert(0, carpeta)
        try:
            import traductor_pantalla
            return traductor_pantalla, fallos
        except Exception:
            fallos.append(f"[{nombre}]\n{traceback.format_exc()}")
            _olvidar(carpeta)
    import traductor_pantalla                      # la copia de dentro del .exe
    return traductor_pantalla, fallos


traductor_pantalla, _fallos = _cargar()
if _fallos:
    try:
        with open(os.path.join(_base, "registro_arranque.txt"), "w", encoding="utf-8") as f:
            f.write("El código actualizado no arrancó; se usó otra copia.\n\n" + "\n".join(_fallos))
    except OSError:
        pass

if __name__ == "__main__":
    traductor_pantalla.main()
