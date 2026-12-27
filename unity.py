# -*- coding: utf-8 -*-
"""
Traducir DENTRO de un juego Unity: instala XUnity.AutoTranslator (con BepInEx) en la carpeta del
juego. El juego traduce su propio texto (exacto, sin leer la pantalla) con Google, al idioma
elegido. Es lo que usa mucha gente para jugar juegos de Unity sin traducir; aquí se hace con un
clic y se quita igual (se apunta qué archivos se añadieron).

Solo juegos Unity «Mono» (la mayoría de los indies y muchos japoneses). Los «IL2CPP» necesitan
BepInEx 6, aún en pruebas: en ellos se sigue usando la traducción de la pantalla.
No usar en juegos en línea: modificar el juego puede considerarse trampa.
"""
import io
import json
import os
import re
import shutil
import struct
import zipfile

from nucleo import log

API_BEPINEX = "https://api.github.com/repos/BepInEx/BepInEx/releases?per_page=20"
API_XUNITY = "https://api.github.com/repos/bbepis/XUnity.AutoTranslator/releases?per_page=10"
MANIFIESTO = "traductor_pantalla_unity.json"
# códigos de XUnity (los de Google)
CODIGOS = {"zh": "zh-CN", "zh-TW": "zh-TW", "ja": "ja", "en": "en", "es": "es", "pt": "pt", "fr": "fr",
           "de": "de", "it": "it", "ko": "ko", "ru": "ru"}


def _arquitectura(exe):
    """'x64' o 'x86' según la cabecera PE del .exe."""
    with open(exe, "rb") as f:
        f.seek(0x3C)
        pe = struct.unpack("<I", f.read(4))[0]
        f.seek(pe + 4)
        maquina = struct.unpack("<H", f.read(2))[0]
    return {0x8664: "x64", 0x14C: "x86"}.get(maquina)


def detectar(exe):
    """Qué es el juego de ese .exe. dict con 'unity' (bool), 'tipo' ('mono', 'il2cpp' o None),
    'arq', 'carpeta', 'instalado' (por nosotros u otro) y 'motivo' si no se puede."""
    carpeta = os.path.dirname(os.path.abspath(exe))
    datos = os.path.join(carpeta, os.path.splitext(os.path.basename(exe))[0] + "_Data")
    info = {"carpeta": carpeta, "exe": exe, "unity": False, "tipo": None, "arq": None,
            "instalado": False, "nuestro": False, "motivo": ""}
    if not os.path.isdir(datos):
        cands = [d for d in os.listdir(carpeta) if d.endswith("_Data") and os.path.isdir(os.path.join(carpeta, d))]
        datos = os.path.join(carpeta, cands[0]) if cands else datos
    unity = os.path.isfile(os.path.join(carpeta, "UnityPlayer.dll")) or \
        os.path.isfile(os.path.join(datos, "Managed", "UnityEngine.dll")) or \
        os.path.isfile(os.path.join(datos, "globalgamemanagers"))
    if not unity:
        info["motivo"] = "No es un juego Unity."
        return info
    info["unity"] = True
    if os.path.isfile(os.path.join(carpeta, "GameAssembly.dll")) or os.path.isdir(os.path.join(datos, "il2cpp_data")):
        info["tipo"] = "il2cpp"
        info["motivo"] = ("Es un juego Unity «IL2CPP»: la traducción por dentro aún no es fiable en este tipo. "
                          "Se sigue traduciendo la pantalla.")
    elif os.path.isfile(os.path.join(datos, "Managed", "Assembly-CSharp.dll")) or \
            os.path.isdir(os.path.join(datos, "Managed")):
        info["tipo"] = "mono"
    else:
        info["motivo"] = "No se reconoce el tipo de juego Unity."
    try:
        info["arq"] = _arquitectura(exe)
    except Exception:
        info["arq"] = None
    info["instalado"] = os.path.isdir(os.path.join(carpeta, "BepInEx", "plugins", "XUnity.AutoTranslator"))
    info["nuestro"] = os.path.isfile(os.path.join(carpeta, MANIFIESTO))
    if os.path.isdir(os.path.join(carpeta, "BepInEx")) and not info["instalado"] and not info["nuestro"]:
        info["bepinex_propio"] = True          # el jugador ya tiene mods: se añade solo el traductor
    return info


def _ultima(api, patron, prerelease=False):
    import requests
    cab = {"Accept": "application/vnd.github+json"}
    if os.environ.get("GITHUB_TOKEN"):                 # (pruebas: sin límite de consultas)
        cab["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    r = requests.get(api, timeout=20, headers=cab)
    r.raise_for_status()
    for rel in r.json():
        if rel.get("draft") or (rel.get("prerelease") and not prerelease):
            continue
        for a in rel.get("assets", []):
            if re.fullmatch(patron, a["name"]):
                return a["name"], a["browser_download_url"]
    raise RuntimeError(f"No se encontró la descarga ({patron})")


def _bajar(url):
    import requests
    r = requests.get(url, timeout=120)
    r.raise_for_status()
    return r.content


def _extraer(datos_zip, carpeta, creados, no_pisar=()):
    """Extrae un .zip en la carpeta del juego apuntando lo nuevo (para poder quitarlo)."""
    with zipfile.ZipFile(io.BytesIO(datos_zip)) as z:
        for n in z.namelist():
            if n.endswith("/"):
                continue
            destino = os.path.normpath(os.path.join(carpeta, n))
            if not destino.startswith(os.path.normpath(carpeta) + os.sep):
                continue                                         # nada fuera de la carpeta
            if os.path.exists(destino):
                rel = n.replace("\\", "/")
                if any(rel.startswith(p) for p in no_pisar):
                    continue
                if not rel.startswith("BepInEx/"):
                    # archivos del propio juego (p. ej. su changelog.txt o un winhttp.dll de otro
                    # mod): no se pisan, porque al quitar la traducción no se podrían recuperar
                    log.warning("Unity: %s ya existe en el juego, no se reemplaza", rel)
                    continue
            else:
                creados.append(os.path.relpath(destino, carpeta))
            os.makedirs(os.path.dirname(destino), exist_ok=True)
            with z.open(n) as s, open(destino, "wb") as d:
                shutil.copyfileobj(s, d)


def config_xunity(origen, destino):
    o = CODIGOS.get(origen, origen)
    d = CODIGOS.get(destino, destino)
    return ("[Service]\nEndpoint=GoogleTranslateV2\nFallbackEndpoint=GoogleTranslate\n\n"
            f"[General]\nLanguage={d}\nFromLanguage={o}\n\n"
            "[Behaviour]\nMaxCharactersPerTranslation=400\nIgnoreWhitespaceInDialogue=True\n"
            "EnableUIResizing=True\nForceUIResizing=True\n")


def instalar(info, origen, destino, avisar=print):
    """Instala BepInEx 5 (si hace falta) y XUnity.AutoTranslator. Devuelve la lista de archivos
    añadidos."""
    if info.get("tipo") != "mono":
        raise RuntimeError(info.get("motivo") or "Este juego no admite la traducción por dentro.")
    carpeta = info["carpeta"]
    arq = info.get("arq") or "x64"
    creados = []
    prueba = os.path.join(carpeta, ".traductor_prueba")
    try:
        with open(prueba, "w") as f:
            f.write("ok")
        os.remove(prueba)
    except OSError:
        raise RuntimeError("No hay permiso para escribir en la carpeta del juego. Abre el traductor como "
                           "administrador o mueve el juego a otra carpeta.")
    bepinex_nuestro = not os.path.isdir(os.path.join(carpeta, "BepInEx", "core"))
    if bepinex_nuestro:
        nombre, url = _ultima(API_BEPINEX, rf"BepInEx_(win_)?{arq}_5\.[\d.]+\.zip")
        avisar(f"Descargando {nombre}…")
        _extraer(_bajar(url), carpeta, creados)
    nombre, url = _ultima(API_XUNITY, r"XUnity\.AutoTranslator-BepInEx-[\d.]+\.zip")
    avisar(f"Descargando {nombre}…")
    _extraer(_bajar(url), carpeta, creados, no_pisar=("BepInEx/config/",))
    cfg = os.path.join(carpeta, "BepInEx", "config", "AutoTranslatorConfig.ini")
    os.makedirs(os.path.dirname(cfg), exist_ok=True)
    if not os.path.exists(cfg):
        creados.append(os.path.relpath(cfg, carpeta))
    with open(cfg, "w", encoding="utf-8") as f:
        f.write(config_xunity(origen, destino))
    previo = _leer_manifiesto(carpeta)
    todos = sorted(set(previo.get("archivos", [])) | set(creados))
    with open(os.path.join(carpeta, MANIFIESTO), "w", encoding="utf-8") as f:
        json.dump({"archivos": todos, "origen": origen, "destino": destino,
                   "bepinex_nuestro": previo.get("bepinex_nuestro", bepinex_nuestro)}, f, ensure_ascii=False, indent=1)
    log.info("Traducción por dentro instalada en %s (%d archivos)", carpeta, len(creados))
    return creados


def cambiar_idiomas(carpeta, origen, destino):
    cfg = os.path.join(carpeta, "BepInEx", "config", "AutoTranslatorConfig.ini")
    texto = open(cfg, encoding="utf-8").read() if os.path.exists(cfg) else config_xunity(origen, destino)
    texto = re.sub(r"(?m)^Language=.*$", f"Language={CODIGOS.get(destino, destino)}", texto)
    texto = re.sub(r"(?m)^FromLanguage=.*$", f"FromLanguage={CODIGOS.get(origen, origen)}", texto)
    with open(cfg, "w", encoding="utf-8") as f:
        f.write(texto)


def _leer_manifiesto(carpeta):
    try:
        with open(os.path.join(carpeta, MANIFIESTO), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def desinstalar(carpeta):
    """Quita solo lo que se añadió (y las carpetas que quedaron vacías). Las traducciones que
    guardó XUnity también se van si están dentro de lo añadido."""
    m = _leer_manifiesto(carpeta)
    if not m:
        raise RuntimeError("En este juego no se instaló la traducción por dentro desde aquí.")
    for rel in m.get("archivos", []):
        ruta = os.path.normpath(os.path.join(carpeta, rel))
        if ruta.startswith(os.path.normpath(carpeta) + os.sep) and os.path.isfile(ruta):
            try:
                os.remove(ruta)
            except OSError:
                log.warning("No se pudo quitar %s", ruta)
    # lo que XUnity creó al jugar (traducciones guardadas, registros) dentro de BepInEx
    nuestro = m.get("bepinex_nuestro", True)
    for sub in ("BepInEx/Translation",) + (("BepInEx/cache", "BepInEx/LogOutput.log", "BepInEx/config")
                                            if nuestro else ()):
        ruta = os.path.join(carpeta, sub)
        if os.path.isdir(ruta):
            shutil.rmtree(ruta, ignore_errors=True)
        elif os.path.isfile(ruta):
            os.remove(ruta)
    for raiz, dirs, archivos in sorted(os.walk(carpeta), key=lambda x: -len(x[0])):
        if raiz != carpeta and not os.listdir(raiz) and "BepInEx" in raiz:
            try:
                os.rmdir(raiz)
            except OSError:
                pass
    os.remove(os.path.join(carpeta, MANIFIESTO))
