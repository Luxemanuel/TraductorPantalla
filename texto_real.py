# -*- coding: utf-8 -*-
"""
Texto real de las ventanas (navegadores, programas), sin leer la imagen.

Windows tiene una función de accesibilidad, UI Automation, que usan los lectores de pantalla
para ciegos: cualquier programa puede pedirle a otro el texto que muestra y dónde está. Si la
ventana lo ofrece (navegadores, Word, Discord, el Bloc de notas, menús…), el texto llega exacto
y al instante; si no (casi todos los juegos), se sigue leyendo la imagen como siempre.

Se usa con llamadas COM directas (ctypes), sin paquetes nuevos: así llega con la actualización
ligera. Todas las llamadas se hacen en un hilo propio con un tiempo máximo: un programa que
tarda en contestar no frena nada.
"""
import os
import queue
import sys
import threading
import time

from nucleo import JP_RE, log

ES_WINDOWS = sys.platform.startswith("win")

# tipos de control (UIA_*ControlTypeId) cuyo nombre es texto a la vista
_BUTTON, _CHECKBOX, _COMBOBOX, _EDIT, _HYPERLINK, _IMAGE, _LISTITEM = 50000, 50002, 50003, 50004, 50005, 50006, 50007
_MENUITEM, _RADIO, _TABITEM, _TEXT, _TREEITEM, _GROUP, _DATAITEM = 50011, 50013, 50019, 50020, 50024, 50026, 50029
_DOCUMENT, _SPLITBUTTON, _HEADERITEM, _TOOLTIP = 50030, 50031, 50035, 50022
CON_NOMBRE = {_BUTTON, _CHECKBOX, _HYPERLINK, _LISTITEM, _MENUITEM, _RADIO, _TABITEM, _TEXT, _TREEITEM,
              _DATAITEM, _SPLITBUTTON, _HEADERITEM, _TOOLTIP, _GROUP}

_P_RECT, _P_TIPO, _P_NOMBRE, _P_FUERA, _P_TEXTO_DISP = 30001, 30003, 30005, 30022, 30040
_PATRON_TEXTO = 10014
_DESCENDIENTES = 4
_LINEA = 3
_INICIO, _FIN = 0, 1

MAX_LINEAS = 400
MAX_ELEMENTOS = 1500


def _kana(t):
    k = sum(1 for c in t if "぀" <= c <= "ヿ")
    cjk = sum(1 for c in t if JP_RE.match(c))
    return k / max(1, cjk)


_VINETA = ("•", "◦", "▪", "‣", "●", "■", "◆", "・")


def fila(t, x0, y0, x1, y1):
    """Un renglón con el formato de los lectores de imagen. La viñeta de una lista (que la
    página dibuja fuera del texto) no va en la traducción, pero el renglón empieza párrafo."""
    vineta = t.startswith(_VINETA)
    if vineta:
        t = t.lstrip("".join(_VINETA) + " ")
    jp = bool(JP_RE.search(t))
    idi = ("ja" if _kana(t) >= 0.02 else "zh") if jp else "en"
    return {"x0": x0, "y0": y0, "x1": x1, "y1": y1, "t": t, "jp": jp, "idi": idi, "vineta": vineta}


if ES_WINDOWS:
    import ctypes
    import ctypes.wintypes as wt
    from ctypes import HRESULT, POINTER, byref, c_double, c_int, c_long, c_ulong, c_void_p

    _ole32 = ctypes.OleDLL("ole32")
    _oleaut = ctypes.WinDLL("oleaut32")
    _u32 = ctypes.WinDLL("user32", use_last_error=True)
    _oleaut.SysStringLen.restype = ctypes.c_uint
    _oleaut.SysStringLen.argtypes = [c_void_p]
    _oleaut.SysFreeString.argtypes = [c_void_p]
    _oleaut.SafeArrayGetUBound.argtypes = [c_void_p, ctypes.c_uint, POINTER(c_long)]
    _oleaut.SafeArrayGetLBound.argtypes = [c_void_p, ctypes.c_uint, POINTER(c_long)]
    _oleaut.SafeArrayAccessData.argtypes = [c_void_p, POINTER(c_void_p)]
    _oleaut.SafeArrayUnaccessData.argtypes = [c_void_p]
    _oleaut.SafeArrayDestroy.argtypes = [c_void_p]
    _u32.WindowFromPoint.restype = wt.HWND
    _u32.WindowFromPoint.argtypes = [wt.POINT]
    _u32.GetAncestor.restype = wt.HWND
    _u32.GetAncestor.argtypes = [wt.HWND, ctypes.c_uint]
    _u32.GetWindowThreadProcessId.argtypes = [wt.HWND, POINTER(wt.DWORD)]
    _u32.GetWindowRect.argtypes = [wt.HWND, POINTER(wt.RECT)]

    class GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16),
                    ("d", ctypes.c_ubyte * 8)]

    def _guid(s):
        g = GUID()
        _ole32.CLSIDFromString(ctypes.c_wchar_p(s), byref(g))
        return g

    class VARIANT(ctypes.Structure):
        _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort),
                    ("r3", ctypes.c_ushort), ("v", ctypes.c_longlong), ("v2", ctypes.c_longlong)]

    def _var_i4(n):
        return VARIANT(3, 0, 0, 0, n, 0)

    def _var_bool(b):
        return VARIANT(11, 0, 0, 0, 0xFFFF if b else 0, 0)

    CLSID_CUIAutomation = _guid("{ff48dba4-60ef-4201-aa87-54103eef594e}")
    IID_IUIAutomation = _guid("{30cbe57d-d9d0-452a-ab13-7ac5ac4825ee}")
    IID_TextPattern = _guid("{32eba289-3583-42c9-9c59-3b6d9a1e9b6a}")

    _protos = {}

    def _m(obj, idx, *args, argtypes=()):
        """Llama al método 'idx' de la tabla virtual del objeto COM 'obj' (c_void_p)."""
        clave = (idx, argtypes)
        f = _protos.get(clave)
        if f is None:
            f = _protos[clave] = ctypes.WINFUNCTYPE(HRESULT, c_void_p, *argtypes)
        vt = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
        return f(vt[idx])(obj, *args)

    _release_t = ctypes.WINFUNCTYPE(c_ulong, c_void_p)

    def _soltar(obj):
        if obj:
            vt = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
            _release_t(vt[2])(obj)

    def _sacar(obj, idx, *args, argtypes=()):
        """Método que devuelve un objeto COM (último parámetro de salida)."""
        out = c_void_p()
        _m(obj, idx, *args, byref(out), argtypes=argtypes + (POINTER(c_void_p),))
        return out

    def _bstr(obj, idx, *args, argtypes=()):
        out = c_void_p()
        _m(obj, idx, *args, byref(out), argtypes=argtypes + (POINTER(c_void_p),))
        if not out.value:
            return ""
        try:
            return ctypes.wstring_at(out.value, _oleaut.SysStringLen(out))
        finally:
            _oleaut.SysFreeString(out)

    def _rects(rango):
        """GetBoundingRectangles: [(x0, y0, x1, y1)] en píxeles de pantalla."""
        sa = c_void_p()
        _m(rango, 10, byref(sa), argtypes=(POINTER(c_void_p),))
        if not sa.value:
            return []
        try:
            lo, hi = c_long(), c_long()
            _oleaut.SafeArrayGetLBound(sa, 1, byref(lo))
            _oleaut.SafeArrayGetUBound(sa, 1, byref(hi))
            n = hi.value - lo.value + 1
            if n < 4:
                return []
            p = c_void_p()
            _oleaut.SafeArrayAccessData(sa, byref(p))
            try:
                v = (c_double * n).from_address(p.value)
                return [(v[i], v[i + 1], v[i] + v[i + 2], v[i + 1] + v[i + 3]) for i in range(0, n - 3, 4)]
            finally:
                _oleaut.SafeArrayUnaccessData(sa)
        finally:
            _oleaut.SafeArrayDestroy(sa)

    def _raiz(hwnd):
        return _u32.GetAncestor(hwnd, 2) if hwnd else None          # GA_ROOT

    def ventana_en(x, y):
        return _raiz(_u32.WindowFromPoint(wt.POINT(int(x), int(y))))

    def _de_este_programa(hwnd):
        pid = wt.DWORD()
        _u32.GetWindowThreadProcessId(hwnd, byref(pid))
        return pid.value == os.getpid()


class _Lector:
    """Hace las llamadas de UI Automation (en un hilo propio con COM iniciado)."""

    def __init__(self):
        _ole32.CoInitializeEx(None, 0)                       # COINIT_MULTITHREADED
        self.uia = c_void_p()
        _ole32.CoCreateInstance(byref(CLSID_CUIAutomation), None, 1 | 4, byref(IID_IUIAutomation),
                                byref(self.uia))
        u = self.uia
        self.cache = _sacar(u, 20)                            # CreateCacheRequest
        for prop in (_P_RECT, _P_TIPO, _P_NOMBRE, _P_FUERA):
            _m(self.cache, 3, prop, argtypes=(c_int,))        # AddProperty
        vista = _sacar(u, 18)                                 # get_ControlViewCondition
        es_doc = _sacar(u, 23, _P_TIPO, _var_i4(_DOCUMENT), argtypes=(c_int, VARIANT))
        es_edit = _sacar(u, 23, _P_TIPO, _var_i4(_EDIT), argtypes=(c_int, VARIANT))
        con_texto = _sacar(u, 23, _P_TEXTO_DISP, _var_bool(True), argtypes=(c_int, VARIANT))
        self.cond_doc = _sacar(u, 25, es_doc, con_texto, argtypes=(c_void_p, c_void_p))
        self.cond_edit = _sacar(u, 25, es_edit, con_texto, argtypes=(c_void_p, c_void_p))
        self.cond_vista = vista
        for c in (es_doc, es_edit, con_texto):
            _soltar(c)

    def _elementos(self, raiz, cond, limite):
        arr = _sacar(raiz, 8, _DESCENDIENTES, cond, self.cache,
                     argtypes=(c_int, c_void_p, c_void_p))     # FindAllBuildCache
        if not arr.value:
            return []
        try:
            n = c_int()
            _m(arr, 3, byref(n), argtypes=(POINTER(c_int),))
            out = []
            for i in range(min(n.value, limite)):
                out.append(_sacar(arr, 4, i, argtypes=(c_int,)))
            return out
        finally:
            _soltar(arr)

    @staticmethod
    def _datos(el):
        r = wt.RECT()
        _m(el, 75, byref(r), argtypes=(POINTER(wt.RECT),))            # get_CachedBoundingRectangle
        tipo, fuera = c_int(), c_int()
        _m(el, 53, byref(tipo), argtypes=(POINTER(c_int),))           # get_CachedControlType
        _m(el, 70, byref(fuera), argtypes=(POINTER(c_int),))          # get_CachedIsOffscreen
        return (r.left, r.top, r.right, r.bottom), tipo.value, bool(fuera.value)

    def _lineas_texto(self, el, region, hasta, salida):
        """Los renglones visibles de un documento o cuadro de texto (patrón de texto)."""
        tp = c_void_p()
        _m(el, 14, _PATRON_TEXTO, byref(IID_TextPattern), byref(tp),
           argtypes=(c_int, POINTER(GUID), POINTER(c_void_p)))        # GetCurrentPatternAs
        if not tp.value:
            return
        try:
            arr = _sacar(tp, 6)                                        # GetVisibleRanges
            if not arr.value:
                return
            try:
                n = c_int()
                _m(arr, 3, byref(n), argtypes=(POINTER(c_int),))
                for i in range(min(n.value, 50)):
                    r = _sacar(arr, 4, i, argtypes=(c_int,))
                    try:
                        self._recorrer(r, region, hasta, salida)
                    finally:
                        _soltar(r)
                    if time.perf_counter() > hasta or len(salida) >= MAX_LINEAS:
                        break
            finally:
                _soltar(arr)
        finally:
            _soltar(tp)

    def _recorrer(self, visible, region, hasta, salida):
        linea = _sacar(visible, 3)                                    # Clone
        try:
            _m(linea, 15, _FIN, linea, _INICIO, argtypes=(c_int, c_void_p, c_int))   # al principio
            movido, comp = c_int(), c_int()
            anterior = None
            for _ in range(MAX_LINEAS):
                _m(linea, 6, _LINEA, argtypes=(c_int,))               # ExpandToEnclosingUnit
                cajas = [c for c in _rects(linea) if c[2] - c[0] >= 2 and c[3] - c[1] >= 4]
                if cajas:
                    t = " ".join(_bstr(linea, 12, -1, argtypes=(c_int,)).split())     # GetText
                    caja = (min(c[0] for c in cajas), min(c[1] for c in cajas),
                            max(c[2] for c in cajas), max(c[3] for c in cajas))
                    if t and caja != anterior and _dentro(caja, region):
                        salida.append((t, caja))
                    anterior = caja
                _m(linea, 13, _LINEA, 1, byref(movido), argtypes=(c_int, c_int, POINTER(c_int)))   # Move
                if not movido.value or time.perf_counter() > hasta or len(salida) >= MAX_LINEAS:
                    break
                _m(linea, 5, _INICIO, visible, _FIN, byref(comp),
                   argtypes=(c_int, c_void_p, c_int, POINTER(c_int)))    # CompareEndpoints
                if comp.value >= 0:
                    break
        finally:
            _soltar(linea)

    def leer(self, hwnd, region, tiempo):
        """(renglones de documento, textos sueltos) dentro de 'region' (x0, y0, x1, y1), en
        coordenadas de pantalla."""
        hasta = time.perf_counter() + tiempo
        raiz = _sacar(self.uia, 6, hwnd, argtypes=(c_void_p,))       # ElementFromHandle
        if not raiz.value:
            return [], []
        lineas, sueltos = [], []
        try:
            docs = self._elementos(raiz, self.cond_doc, 20)
            if not docs:
                docs = self._elementos(raiz, self.cond_edit, 20)
            hubo_doc = False
            for el in docs:
                try:
                    caja, _, fuera = self._datos(el)
                    if fuera or not _cruza(caja, region) or time.perf_counter() > hasta:
                        continue
                    hubo_doc = True
                    self._lineas_texto(el, region, hasta, lineas)
                finally:
                    _soltar(el)
            if not hubo_doc and time.perf_counter() < hasta:
                # un programa sin documento: los textos de sus botones, etiquetas, menús, listas…
                for el in self._elementos(raiz, self.cond_vista, MAX_ELEMENTOS):
                    try:
                        if time.perf_counter() > hasta:
                            continue
                        caja, tipo, fuera = self._datos(el)
                        if fuera or tipo not in CON_NOMBRE or not _dentro(caja, region):
                            continue
                        t = " ".join(_bstr(el, 55).split())               # get_CachedName
                        if t and not _solo_icono(t, caja, tipo):
                            sueltos.append((t, caja, tipo))
                    finally:
                        _soltar(el)
        finally:
            _soltar(raiz)
        return lineas, _sin_repetidos(sueltos)


def _cruza(c, r):
    return min(c[2], r[2]) > max(c[0], r[0]) and min(c[3], r[3]) > max(c[1], r[1])


def _dentro(c, r):
    cx, cy = (c[0] + c[2]) / 2, (c[1] + c[3]) / 2
    return r[0] <= cx <= r[2] and r[1] <= cy <= r[3] and c[3] - c[1] >= 4


_BARRA_TITULO = {"system", "minimize", "maximize", "restore", "close", "line up", "line down", "page up",
                 "page down", "column left", "column right", "page left", "page right", "position"}


def _solo_icono(t, c, tipo):
    """Un botón con dibujo (sin letras) también tiene nombre, pero ese nombre no se ve en
    pantalla: si el nombre no cabe en el botón, es un icono."""
    if t.lower() in _BARRA_TITULO:
        return True
    if tipo == _TEXT:
        return False
    w, h = c[2] - c[0], c[3] - c[1]
    return len(t) * 0.42 * min(h, 22) > w + 2


def _sin_repetidos(sueltos):
    """Un botón y la etiqueta de dentro suelen decir lo mismo: se queda la caja más pequeña.
    Un grupo cuyo nombre repite sus partes tampoco cuenta."""
    sueltos = sorted(sueltos, key=lambda s: (s[1][2] - s[1][0]) * (s[1][3] - s[1][1]))
    out = []
    for t, c, tipo in sueltos:
        if any(t == u and _cruza(c, d) for u, d, _ in out):
            continue
        if tipo == _GROUP and any(_cruza(c, d) for _, d, _ in out):
            continue
        out.append((t, c, tipo))
    return out


class TextoReal:
    """El texto real de la ventana que hay bajo una zona de la pantalla, o None si esa ventana
    no lo ofrece (y entonces hay que leer la imagen)."""

    TIEMPO = 0.6           # s como mucho por lectura
    REINTENTO = 20.0       # una ventana sin texto se vuelve a probar tras este tiempo

    def __init__(self):
        self._cola = queue.Queue()
        self._sin_texto = {}            # hwnd -> hora en que no dio texto
        self._conocidas = set()         # ventanas a las que ya se les pidió el texto
        self._calentando = {}           # hwnd -> Event mientras se despierta su accesibilidad
        self._cerrojo = threading.Lock()
        self.disponible = ES_WINDOWS
        self.ultimo = None              # (hwnd, segundos, renglones vistos, renglones) de la última lectura
        self.historial = []
        self._hilos = 0                 # hilos que atienden los pedidos
        self._libres = 0                # de ellos, los que esperan un pedido
        if ES_WINDOWS:
            self._nuevo_hilo()

    MAX_HILOS = 3

    def _nuevo_hilo(self):
        with self._cerrojo:
            if self._hilos >= self.MAX_HILOS:
                return
            self._hilos += 1
        threading.Thread(target=self._hilo, daemon=True, name="texto_real").start()

    def _hilo(self):
        try:
            lector = _Lector()
        except Exception:
            log.exception("UI Automation no disponible: se lee siempre la imagen")
            with self._cerrojo:
                self._hilos -= 1
                if self._hilos == 0:
                    self.disponible = False
            return
        while True:
            with self._cerrojo:
                self._libres += 1
            pedido = self._cola.get()
            with self._cerrojo:
                self._libres -= 1
            hwnd, region, res, listo = pedido
            try:
                res.append(lector.leer(hwnd, region, self.TIEMPO))
            except Exception as e:
                res.append(e)
            listo.set()

    def preparar(self, region):
        """Despierta la accesibilidad de la ventana de esa zona (sin esperar la respuesta)."""
        if self.disponible:
            threading.Thread(target=lambda: self.leer(region), daemon=True).start()

    def leer(self, region):
        """region: (x0, y0, x1, y1) de pantalla. Devuelve (renglones, sueltos) con
        renglones = [fila] y sueltos = [fila] (cada suelto es un párrafo aparte), o None."""
        if not self.disponible:
            return None
        cx, cy = (region[0] + region[2]) / 2, (region[1] + region[3]) / 2
        hwnd = ventana_en(cx, cy)
        if not hwnd or _de_este_programa(hwnd) or _cubre(hwnd, region) < 0.5:
            return None              # (si esa ventana es solo una parte de la zona, mejor la imagen)
        ahora = time.time()
        if ahora - self._sin_texto.get(hwnd, -1e9) < self.REINTENTO:
            return None
        t0 = time.perf_counter()
        # la primera vez, los navegadores aún no tienen la accesibilidad encendida (se enciende al
        # pedirla y tarda un momento): unos reintentos cortos solo con una ventana nueva. Si otra
        # lectura ya la está despertando, se espera a que termine.
        with self._cerrojo:
            nueva = hwnd not in self._conocidas
            if nueva:
                self._conocidas.add(hwnd)
                self._calentando[hwnd] = threading.Event()
            calentando = self._calentando.get(hwnd)
        if not nueva and calentando is not None:
            calentando.wait(3.0)
        try:
            r = self._pedir(hwnd, region, 5 if nueva else 1, ahora)
        finally:
            if nueva:
                calentando.set()
                self._calentando.pop(hwnd, None)
        if r is None:
            return None
        lineas, sueltos = r
        brutas = len(lineas) + len(sueltos)
        # lo que tapa otra ventana no se ve: fuera
        lineas = [fila(t, *c) for t, c in lineas if _visible(hwnd, c)]
        sueltos = [fila(t, *c) for t, c, _ in sueltos if _visible(hwnd, c)]
        self.ultimo = (hwnd, round(time.perf_counter() - t0, 3), len(lineas) + len(sueltos), brutas)
        self.historial.append(self.ultimo)
        del self.historial[:-30]
        if not lineas and not sueltos:
            # sin texto (un juego): se vuelve a probar dentro de un rato
            self._sin_texto[hwnd] = ahora
            return None
        return lineas, sueltos

    def _pedir(self, hwnd, region, intentos, ahora):
        r = None
        for i in range(intentos):
            res, listo = [], threading.Event()
            self._cola.put((hwnd, region, res, listo))
            if not listo.wait(self.TIEMPO + 1.0):
                self._sin_texto[hwnd] = ahora            # no contesta: imagen por un rato
                log.info("UI Automation tarda demasiado en esta ventana: se lee la imagen")
                with self._cerrojo:
                    atascados = self._libres == 0
                if atascados:
                    # el programa de esa ventana dejó colgada la llamada: otro hilo atiende a las
                    # demás ventanas mientras tanto (si no, todas esperarían a esta)
                    self._nuevo_hilo()
                return None
            r = res[0]
            if isinstance(r, Exception):
                self._sin_texto[hwnd] = ahora
                log.info("UI Automation falló en esta ventana (%s): se lee la imagen", r)
                return None
            if r[0] or r[1] or i == intentos - 1:
                break
            time.sleep(0.35)
        return r


def _cubre(hwnd, r):
    """Qué parte de la zona ocupa la ventana."""
    rc = wt.RECT()
    if not _u32.GetWindowRect(hwnd, byref(rc)):
        return 0.0
    ix = max(0, min(rc.right, r[2]) - max(rc.left, r[0]))
    iy = max(0, min(rc.bottom, r[3]) - max(rc.top, r[1]))
    return ix * iy / max(1, (r[2] - r[0]) * (r[3] - r[1]))


def _visible(hwnd, c):
    w = ventana_en((c[0] + c[2]) / 2, (c[1] + c[3]) / 2)
    return w == hwnd or (w is not None and _de_este_programa(w))


_UNICO = None


def obtener():
    global _UNICO
    if _UNICO is None:
        _UNICO = TextoReal()
    return _UNICO
