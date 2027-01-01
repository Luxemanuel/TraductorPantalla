"""Repite la prueba de «rótulos que salen en la captura» (después de la prueba en vivo) para ver
por qué a veces no se detecta."""
import sys
import nucleo
import traductor_pantalla as tp

m = tp.Motor(avisar=print, cfg=nucleo.cargar_config())
m.cargar()
res = []
for k in range(int(sys.argv[1])):
    lineas = []
    if "--con-vivo" in sys.argv:
        tp.autoprueba_vivo(m, lineas)
    ok = tp.autoprueba_fuga(m, lineas)
    res.append(ok)
    print(f"=== vuelta {k}: {'OK' if ok else 'FALLO'}")
    print("\n".join(l for l in lineas if "nota" in l or "diagn" in l or "Se lee" in l), flush=True)
print("RESUMEN", res, flush=True)
