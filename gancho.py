# -*- coding: utf-8 -*-
"""
Leer el texto de la memoria del juego («hook»), para novelas visuales y juegos de texto.

Usa TextractorCLI (de Textractor, GPL-3, se descarga una vez desde su página oficial): se
inyecta en el juego y avisa de cada frase que el juego dibuja, exacta. El traductor sigue leyendo
la pantalla para saber DÓNDE está cada texto, pero cambia lo leído por la frase exacta que llegó
de la memoria (como con el guion de los juegos Ren'Py). Si el gancho no saca nada útil, todo
sigue como siempre.

Es opcional: algunos antivirus avisan de este tipo de programas y los antitrampas de los
juegos en línea los bloquean. Solo para juegos sin conexión.
"""
import collections
import ctypes
import difflib
import io
import os
import re
import subprocess
import threading
import time
import zipfile

from nucleo import RUTA_MODELOS, log

CARPETA = os.path.join(RUTA_MODELOS, "textractor")
API = "https://api.github.com/repos/Artikash/Textractor/releases?per_page=5"
_LINEA = re.compile(r"^\[([0-9A-Fa-f]+):([0-9A-Fa-f]+):([0-9A-Fa-f]+):([0-9A-Fa-f]+):([0-9A-Fa-f]+):([^:\]]*):([^\]]*)\] ?(.*)$")
_CJK = re.compile(r"[぀-ヿ㐀-鿿가-힯]")
_IGNORAR = {"Console", "Clipboard"}


def ruta_cli(arq):
    return os.path.join(CARPETA, arq, "TextractorCLI.exe")


def instalado():
    return all(os.path.isfile(ruta_cli(a)) and os.path.isfile(os.path.join(CARPETA, a, "texthook.dll"))
               for a in ("x86", "x64"))


def descargar(avisar=print):
    """Baja Textractor (su versión .zip oficial) y guarda solo lo necesario: TextractorCLI.exe y
    texthook.dll de 32 y 64 bits."""
    if instalado():
        return True
    import requests
    cab = {"Accept": "application/vnd.github+json"}
    if os.environ.get("GITHUB_TOKEN"):
        cab["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    r = requests.get(API, timeout=20, headers=cab)
    r.raise_for_status()                       # p. ej. límite de consultas de GitHub
    rels = r.json() if isinstance(r.json(), list) else []
    url = None
    for rel in rels:
        zips = [a for a in rel.get("assets", []) if a["name"].lower().endswith(".zip")]
        zips.sort(key=lambda a: ("english" not in a["name"].lower(), a["size"]))
        if zips:
            url, nombre = zips[0]["browser_download_url"], zips[0]["name"]
            break
    if not url:
        raise RuntimeError("No se encontró la descarga de Textractor")
    avisar(f"Descargando {nombre} (solo esta vez)…")
    r = requests.get(url, timeout=120)
    r.raise_for_status()
    datos = r.content
    with zipfile.ZipFile(io.BytesIO(datos)) as z:
        for n in z.namelist():
            partes = n.replace("\\", "/").split("/")
            if len(partes) >= 2 and partes[-2] in ("x86", "x64") and partes[-1] in ("TextractorCLI.exe", "texthook.dll"):
                destino = os.path.join(CARPETA, partes[-2], partes[-1])
                os.makedirs(os.path.dirname(destino), exist_ok=True)
                with z.open(n) as s, open(destino, "wb") as d:
                    d.write(s.read())
    if not instalado():
        raise RuntimeError("La descarga de Textractor no trae TextractorCLI")
    return True


def es_32_bits(pid):
    """¿El proceso es de 32 bits (en Windows de 64)?"""
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(0x1000, False, pid)
    if not h:
        return False
    try:
        wow = ctypes.c_int(0)
        k32.IsWow64Process(ctypes.c_void_p(h), ctypes.byref(wow))
        return bool(wow.value)
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))


def limpiar(t):
    """El texto del gancho tal como se ve: sin códigos de control y sin letras repetidas (muchos
    juegos dibujan cada letra dos o tres veces: «ここここ» → «ここ»)."""
    t = re.sub(r"[\x00-\x1f​]", "", t.replace("\r", "").replace("\n", " "))
    t = re.sub(r"\\[nrt]", " ", t)
    for k in (3, 2):
        if len(t) >= 2 * k and len(t) % k == 0 and all(len(set(t[i:i + k])) == 1 for i in range(0, len(t), k)):
            t = t[::k]
            break
    return " ".join(t.split())


def _norm(t):
    return re.sub(r"[\s「」『』（）()\"'“”‘’…・.,、。!?！？~〜ー-]", "", t).lower()


class Gancho:
    """Conectado a un proceso: guarda las últimas frases que dibuja."""

    def __init__(self, pid, avisar=print):
        if not instalado():
            descargar(avisar)
        self.pid = pid
        arq = "x86" if es_32_bits(pid) else "x64"
        self.frases = collections.deque(maxlen=300)      # (hora, hilo, texto)
        self.hilos = collections.Counter()               # cuántas frases útiles dio cada hilo
        self.p = subprocess.Popen([ruta_cli(arq)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, cwd=os.path.dirname(ruta_cli(arq)),
                                  creationflags=0x08000000)         # CREATE_NO_WINDOW
        self.activo = True
        threading.Thread(target=self._leer, daemon=True).start()
        self._enviar(f"attach -P{pid}")
        log.info("Gancho de texto conectado al proceso %s (%s)", pid, arq)

    def _enviar(self, orden):
        try:
            self.p.stdin.write((orden + "\n").encode("utf-16-le"))
            self.p.stdin.flush()
        except OSError:
            self.activo = False

    def _leer(self):
        resto = b""
        anterior = None
        try:
            while self.activo:
                b = self.p.stdout.read1(65536) if hasattr(self.p.stdout, "read1") else self.p.stdout.read(2)
                if not b:
                    break
                resto += b
                n = len(resto) - len(resto) % 2
                texto, resto = resto[:n].decode("utf-16-le", "replace"), resto[n:]
                for linea in texto.replace("\r", "").split("\n"):
                    m = _LINEA.match(linea)
                    if m:
                        anterior = [m.group(6), m.group(8)]
                        self._guardar(anterior)
                    elif anterior is not None and linea:
                        anterior[1] += linea           # la frase tenía saltos de línea
                        self._guardar(anterior, sustituir=True)
        except Exception:
            log.exception("Leyendo el gancho de texto")
        self.activo = False

    def _guardar(self, par, sustituir=False):
        hilo, t = par
        if hilo in _IGNORAR:
            return
        t = limpiar(t)
        if len(_norm(t)) < 2:
            return
        if sustituir and self.frases and self.frases[-1][1] == hilo:
            self.frases.pop()
        self.frases.append((time.time(), hilo, t))

    def recientes(self, segundos=120):
        ahora = time.time()
        return [(h, t) for (x, h, t) in list(self.frases) if ahora - x < segundos]

    def corregir(self, parrafos):
        """Cambia el texto leído de la pantalla por la frase exacta del gancho que se le parezca."""
        cands = self.recientes()
        if not cands:
            return parrafos
        normas = [(_norm(t), h, t) for h, t in cands]
        for p in parrafos:
            n = _norm(p["t"])
            if len(n) < (3 if _CJK.search(n) else 8):
                continue
            mejor, puntos, hilo = None, 0.0, None
            for c, h, t in normas:
                if not c or not 0.6 <= len(c) / len(n) <= 1.7:
                    continue
                r = difflib.SequenceMatcher(None, n, c, autojunk=False).ratio()
                r += 0.02 * min(5, self.hilos[h])             # el hilo que ya acertó, un poco antes
                if r > puntos:
                    mejor, puntos, hilo = t, r, h
            if mejor and puntos >= 0.62 and mejor != p["t"]:
                p["t"] = mejor
                p["exacta"] = True
                self.hilos[hilo] += 1
        return parrafos

    def cerrar(self):
        if not self.activo:
            return
        self._enviar(f"detach -P{self.pid}")
        self.activo = False
        try:
            self.p.stdin.close()
        except OSError:
            pass
        try:
            self.p.wait(timeout=2)
        except Exception:
            self.p.kill()
