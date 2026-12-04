import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import traductor_pantalla as tp
import nucleo
m = tp.Motor(avisar=print, cfg=nucleo.cargar_config()); m.cargar()
for i in range(2):
    lineas = []
    ok = tp.autoprueba_natural(m, lineas)
    print("\n".join(lineas)); print("RESULTADO:", "OK" if ok else "FALLO")
