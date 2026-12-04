# -*- coding: utf-8 -*-
"""
Lector propio de chino y japonés (también lee inglés), para cuando Windows no tiene sus lectores
de esos idiomas instalados. Usa los modelos PP-OCRv6 (los de PaddleOCR/RapidOCR: detectar dónde
hay texto + reconocerlo; leen chino, japonés con kana e inglés) con onnxruntime, que el programa
ya lleva para la voz. Los modelos (unos 30 MB) se descargan una vez.

Todo con numpy y PIL (sin OpenCV): el texto de los juegos es horizontal (o vertical en japonés),
así que bastan cajas rectas.
"""
import hashlib
import math
import os
import threading
import zipfile

import numpy as np
from PIL import Image

from nucleo import ESP_ENTRE_JP, JP_RE, RUTA_MODELOS, log

CARPETA = os.path.join(RUTA_MODELOS, "lector_cjk")
DET, REC = "PP-OCRv6_det_small.onnx", "PP-OCRv6_rec_small.onnx"
HUELLAS = {DET: "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
           REC: "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884"}
URL = "https://github.com/Luxemanuel/TraductorPantalla/releases/latest/download/lector_cjk.zip"
TAM_MB = 30

LADO_DET = 960          # el lado mayor de la imagen al buscar texto (más = letra pequeña, más lento)
UMBRAL, CAJA_MIN, AMPLIAR = 0.3, 0.5, 1.6
CONFIANZA = 0.5


def instalado(carpeta=CARPETA):
    return all(os.path.isfile(os.path.join(carpeta, f)) for f in HUELLAS)


def _huella(ruta):
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def descargar(avisar=print, carpeta=CARPETA):
    """Baja los modelos (una vez) y comprueba sus huellas. True si quedan listos."""
    if instalado(carpeta):
        return True
    import io
    import requests
    avisar(f"Descargando el lector de chino y japonés ({TAM_MB} MB, solo esta vez)…")
    r = requests.get(URL, timeout=60)
    r.raise_for_status()
    os.makedirs(carpeta, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        for nombre in HUELLAS:
            datos = z.read(nombre)
            if hashlib.sha256(datos).hexdigest() != HUELLAS[nombre]:
                raise RuntimeError(f"{nombre}: la descarga no coincide con su huella")
            tmp = os.path.join(carpeta, nombre + ".tmp")
            with open(tmp, "wb") as f:
                f.write(datos)
            os.replace(tmp, os.path.join(carpeta, nombre))
    avisar("Lector de chino y japonés listo.")
    return True


# ---------------------------------------------------------------------------- zonas conectadas
def _componentes(mascara):
    """Cajas (x0, y0, x1, y1) de las zonas conectadas (8 vecinos) de una máscara booleana, por
    tramos de cada fila (rápido aunque la imagen sea grande: solo cuenta lo marcado)."""
    h, w = mascara.shape
    padre = []

    def raiz(i):
        while padre[i] != i:
            padre[i] = padre[padre[i]]
            i = padre[i]
        return i

    tramos_prev = []            # (x0, x1, id) de la fila anterior
    cajas = []
    m = np.zeros((h, w + 2), dtype=np.int8)
    m[:, 1:-1] = mascara
    d = np.diff(m, axis=1)
    for y in range(h):
        ini = np.flatnonzero(d[y] == 1)
        fin = np.flatnonzero(d[y] == -1)
        if not len(ini):
            tramos_prev = []
            continue
        actuales = []
        j = 0
        for a, b in zip(ini.tolist(), fin.tolist()):          # tramo [a, b)
            ident = len(padre)
            padre.append(ident)
            cajas.append([a, y, b, y + 1])
            while j < len(tramos_prev) and tramos_prev[j][1] < a:     # (8 vecinos: b_prev >= a)
                j += 1
            k = j
            while k < len(tramos_prev) and tramos_prev[k][0] <= b:
                ra, rb = raiz(tramos_prev[k][2]), raiz(ident)
                if ra != rb:
                    padre[rb] = ra
                k += 1
            actuales.append((a, b, ident))
        tramos_prev = actuales
    union = {}
    for i, c in enumerate(cajas):
        r = raiz(i)
        u = union.get(r)
        if u is None:
            union[r] = list(c)
        else:
            u[0], u[1], u[2], u[3] = min(u[0], c[0]), min(u[1], c[1]), max(u[2], c[2]), max(u[3], c[3])
    return list(union.values())


class LectorPropio:
    nombre = "propio (PP-OCRv6)"

    def __init__(self, carpeta=CARPETA, hilos=None):
        import onnxruntime as ort
        op = ort.SessionOptions()
        op.intra_op_num_threads = hilos or max(1, min(4, os.cpu_count() or 2))
        op.log_severity_level = 3
        prov = ["CPUExecutionProvider"]
        self.det = ort.InferenceSession(os.path.join(carpeta, DET), op, providers=prov)
        self.rec = ort.InferenceSession(os.path.join(carpeta, REC), op, providers=prov)
        meta = self.rec.get_modelmeta().custom_metadata_map
        self.letras = ["blank"] + meta["character"].splitlines() + [" "]
        self.cerrojo = threading.Lock()

    # ---------------------------------------------------------------- dónde hay texto
    def detectar(self, img):
        """img: PIL RGB. Cajas de texto [(x0, y0, x1, y1)] en píxeles de la imagen."""
        w, h = img.size
        f = min(1.0, LADO_DET / max(w, h))
        if min(w, h) * f < 32:
            f = 32 / min(w, h)
        rw, rh = max(32, int(round(w * f / 32)) * 32), max(32, int(round(h * f / 32)) * 32)
        a = np.asarray(img.resize((rw, rh), Image.BILINEAR), dtype=np.float32)[:, :, ::-1]   # BGR
        x = ((a / 255.0 - 0.5) / 0.5).transpose(2, 0, 1)[None]
        mapa = self.det.run(None, {self.det.get_inputs()[0].name: x})[0][0, 0]
        mascara = mapa > UMBRAL
        mascara[:, 1:] |= mascara[:, :-1]                       # dilatación 2×2 (como PaddleOCR)
        mascara[1:, :] |= mascara[:-1, :]
        sx, sy = w / rw, h / rh
        cajas = []
        for x0, y0, x1, y1 in _componentes(mascara):
            bw, bh = x1 - x0, y1 - y0
            if min(bw, bh) < 3:
                continue
            if float(mapa[y0:y1, x0:x1].mean()) < CAJA_MIN:
                continue
            d = bw * bh * AMPLIAR / (2 * (bw + bh))              # «unclip» de una caja recta
            cajas.append((max(0, (x0 - d) * sx), max(0, (y0 - d) * sy),
                          min(w, (x1 + d) * sx), min(h, (y1 + d) * sy)))
        return cajas

    # ---------------------------------------------------------------- qué dice
    def reconocer(self, img, cajas):
        """[(texto, confianza)] de cada caja."""
        if not cajas:
            return []
        trozos = []
        for x0, y0, x1, y1 in cajas:
            c = img.crop((int(x0), int(y0), int(math.ceil(x1)), int(math.ceil(y1))))
            if c.height >= 1.5 * c.width and c.height > 20:      # texto vertical: de arriba a abajo
                c = c.rotate(90, expand=True)
            trozos.append(c)
        orden = sorted(range(len(trozos)), key=lambda i: trozos[i].width / max(1, trozos[i].height))
        res = [("", 0.0)] * len(trozos)
        for ini in range(0, len(orden), 6):
            lote = orden[ini:ini + 6]
            prop = max(320 / 48, max(trozos[i].width / max(1, trozos[i].height) for i in lote))
            ancho = int(48 * prop)
            x = np.zeros((len(lote), 3, 48, ancho), dtype=np.float32)
            for n, i in enumerate(lote):
                t = trozos[i]
                rw = min(ancho, int(math.ceil(48 * t.width / max(1, t.height))))
                a = np.asarray(t.resize((max(1, rw), 48), Image.BILINEAR), dtype=np.float32)[:, :, ::-1]
                x[n, :, :, :rw] = ((a / 255.0 - 0.5) / 0.5).transpose(2, 0, 1)
            pred = self.rec.run(None, {self.rec.get_inputs()[0].name: x})[0]
            idx = pred.argmax(axis=2)
            prob = pred.max(axis=2)
            for n, i in enumerate(lote):
                letras, ps, ant = [], [], -1
                for k, p in zip(idx[n].tolist(), prob[n].tolist()):
                    if k != ant and k != 0:
                        letras.append(self.letras[k] if k < len(self.letras) else "")
                        ps.append(p)
                    ant = k
                res[i] = ("".join(letras), float(np.mean(ps)) if ps else 0.0)
        return res

    def leer(self, imagen, modo="auto", seguir=lambda: True, pista=None):
        """Renglones con el formato de los demás lectores (x0, y0, x1, y1, t, jp, idi)."""
        img = imagen.convert("RGB")
        if img.width < 8 or img.height < 8:
            return []
        with self.cerrojo:
            cajas = self.detectar(img)
            textos = self.reconocer(img, cajas)
        filas = []
        for (x0, y0, x1, y1), (t, p) in zip(cajas, textos):
            t = t.strip()
            if p < CONFIANZA or not t:
                continue
            jp = bool(JP_RE.search(t))
            if jp:
                t = ESP_ENTRE_JP.sub("", t)
            filas.append({"x0": x0, "y0": y0, "x1": x1, "y1": y1, "t": " ".join(t.split()), "jp": jp,
                          "conf": p})
        return filas


_UNICO = None
_ERROR = False


def obtener():
    """El lector propio si sus modelos están; si no, None."""
    global _UNICO, _ERROR
    if _UNICO is None and not _ERROR and instalado():
        try:
            _UNICO = LectorPropio()
        except Exception:
            _ERROR = True
            log.exception("Lector propio de chino/japonés")
    return _UNICO
