"""Recoge casos del banco de pruebas leídos por el lector de Windows (para ajustar comprobar.py).
Por tandas de 250, para que un corte por tiempo no pierda lo ya recogido."""
import os
import sys
import time

import banco
import nucleo
from traductor_pantalla import Motor

m = Motor(avisar=print, cfg=nucleo.cargar_config())
m.cargar()
print("lector", m.lector.nombre, getattr(m.lector, "etiquetas", "?"), "faltan", m.lector.faltan, flush=True)
inicio, n = int(sys.argv[1]), int(sys.argv[2])
t0 = time.time()
with open("banco_datos.jsonl", "w", encoding="utf-8") as todo:
    for desde in range(inicio, inicio + n, 250):
        banco.recolectar(m, n=250, inicio=desde, ruta="tanda.jsonl")
        todo.write(open("tanda.jsonl", encoding="utf-8").read())
        todo.flush()
        print(f"{desde + 250 - inicio} casos, {time.time() - t0:.0f} s", flush=True)
