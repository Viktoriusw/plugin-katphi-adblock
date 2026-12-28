"""
Katphi AdBlock: listas, motor activo, decisión por petición y scripts.

No depende de la interfaz: plugin.py lo conecta con el navegador y
tests/ lo pueden usar con un QWebEngineProfile cualquiera.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QObject, QSettings, QUrl, Signal
from PySide6.QtWebEngineCore import QWebEngineScript, QWebEngineUrlRequestInfo

try:
    from adblock_i18n import tr
except ImportError:  # carpeta del plugin aún fuera de sys.path
    import sys as _sys
    _sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from adblock_i18n import tr

import engine as E
import scripts as JS

logger = logging.getLogger(__name__)

PLUGIN_DIR = Path(__file__).resolve().parent
BUNDLED_LISTS_DIR = PLUGIN_DIR / "lists"

# (id, nombre, url, fichero, activada por defecto)
FILTER_LISTS = (
    ("easylist", "EasyList", "https://easylist.to/easylist/easylist.txt",
     "easylist.txt", True),
    ("easyprivacy", "EasyPrivacy", "https://easylist.to/easylist/easyprivacy.txt",
     "easyprivacy.txt", True),
    ("easylist_es", "EasyList Spanish",
     "https://easylist-downloads.adblockplus.org/easylistspanish.txt",
     "easylistspanish.txt", True),
    ("ublock", "uBlock filters",
     "https://ublockorigin.github.io/uAssets/filters/filters.txt",
     "ublock-filters.txt", True),
    ("ublock_quick", "uBlock filters - Quick fixes",
     "https://ublockorigin.github.io/uAssets/filters/quick-fixes.txt",
     "ublock-quick-fixes.txt", True),
    # 1.0.2: oculta los avisos de cookies (no se aceptan: sin consentimiento, sin cookies opcionales)
    ("cookies", "EasyList Cookie (avisos de cookies)",
     "https://ublockorigin.github.io/uAssets/thirdparties/easylist-cookies.txt",
     "easylist-cookies.txt", True),
)
EXTRA_LIST = "katphi-extra.txt"  # reglas propias, siempre activas

UPDATE_INTERVAL = 4 * 24 * 3600
DOWNLOAD_TIMEOUT = (10, 60)

SETTINGS_ORG, SETTINGS_APP = "Katphi", "AdBlock"

SCRIPT_GENERIC = "katphi-adblock-generic"
SCRIPT_SPECIFIC = "katphi-adblock-specific"
SCRIPT_SCRIPTLETS = "katphi-adblock-scriptlets"
_ALL_SCRIPTS = (SCRIPT_GENERIC, SCRIPT_SPECIFIC, SCRIPT_SCRIPTLETS)

_APP_WORLD = int(QWebEngineScript.ScriptWorldId.ApplicationWorld)


def data_dir() -> Path:
    try:
        from plugin_paths import _user_data_dir
        base = Path(_user_data_dir())
    except Exception:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "Katphi"
    d = base / "adblock"
    try:
        (d / "lists").mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return d


def _qt_type_map():
    RT = QWebEngineUrlRequestInfo.ResourceType
    names = {
        "ResourceTypeMainFrame": E.T_DOCUMENT,
        "ResourceTypeNavigationPreloadMainFrame": E.T_DOCUMENT,
        "ResourceTypeSubFrame": E.T_SUBDOCUMENT,
        "ResourceTypeNavigationPreloadSubFrame": E.T_SUBDOCUMENT,
        "ResourceTypeStylesheet": E.T_STYLESHEET,
        "ResourceTypeScript": E.T_SCRIPT,
        "ResourceTypeJson": E.T_SCRIPT,
        "ResourceTypeImage": E.T_IMAGE,
        "ResourceTypeFavicon": E.T_IMAGE,
        "ResourceTypeFontResource": E.T_FONT,
        "ResourceTypeObject": E.T_OBJECT,
        "ResourceTypePluginResource": E.T_OBJECT,
        "ResourceTypeMedia": E.T_MEDIA,
        "ResourceTypeXhr": E.T_XHR,
        "ResourceTypePing": E.T_PING,
        "ResourceTypeCspReport": E.T_PING,
        "ResourceTypeWebSocket": E.T_WEBSOCKET,
        "ResourceTypeWorker": E.T_SCRIPT,
        "ResourceTypeSharedWorker": E.T_SCRIPT,
        "ResourceTypeServiceWorker": E.T_SCRIPT,
        "ResourceTypePrefetch": E.T_OTHER,
        "ResourceTypeSubResource": E.T_OTHER,
        "ResourceTypeUnknown": E.T_OTHER,
    }
    out = {}
    for name, bit in names.items():
        v = getattr(RT, name, None)
        if v is not None:
            out[v] = bit
    return out


def _make_script(name, source, world, subframes):
    s = QWebEngineScript()
    s.setName(name)
    s.setSourceCode(source)
    s.setInjectionPoint(QWebEngineScript.DocumentCreation)
    s.setWorldId(world)
    s.setRunsOnSubFrames(subframes)
    return s


def _remove_scripts(collection, name):
    try:
        for s in collection.find(name):
            collection.remove(s)
    except Exception:
        pass


class AdBlockCore(QObject):
    """Estado del bloqueador. Vive en el hilo de la interfaz."""

    engine_ready = Signal()          # motor nuevo publicado
    lists_updated = Signal(bool, str)  # (ok, mensaje)
    _built = Signal(object, str)     # interno: hilo de fondo -> interfaz

    def __init__(self, parent=None):
        super().__init__(parent)
        self.settings = QSettings(SETTINGS_ORG, SETTINGS_APP)
        self.engine = None
        self.active = True               # lo controla "Bloquear anuncios" de Privacidad
        self.total_blocked = 0
        self.blocked_by_page = {}
        self._types = _qt_type_map()
        self._profiles = []
        self._script_cache = OrderedDict()
        self._building = False
        self._rebuild_again = False
        self._updating = threading.Event()
        self._allow = set(self.allowlist())
        self._built.connect(self._on_built)

    # ------------------------------------------------------------------
    # Ajustes
    # ------------------------------------------------------------------

    def enabled_lists(self):
        out = []
        for lid, _name, _url, _fname, default in FILTER_LISTS:
            v = self.settings.value(f"lists/{lid}", default)
            if str(v).lower() in ("true", "1"):
                out.append(lid)
        return out

    def set_list_enabled(self, lid, enabled):
        self.settings.setValue(f"lists/{lid}", bool(enabled))
        self.rebuild()

    def allowlist(self):
        raw = self.settings.value("allowlist", "[]")
        try:
            items = json.loads(raw) if isinstance(raw, str) else list(raw or [])
        except ValueError:
            items = []
        return sorted({str(h).strip().lower() for h in items if str(h).strip()})

    def set_allowlist(self, hosts):
        hosts = sorted({h.strip().lower() for h in hosts if h and h.strip()})
        self.settings.setValue("allowlist", json.dumps(hosts))
        self._allow = set(hosts)
        self._script_cache.clear()
        self.refresh_profiles()

    def is_allowlisted(self, host: str) -> bool:
        if not host or not self._allow:
            return False
        host = host.lower()
        return any(s in self._allow for s in E.host_suffixes(host))

    def custom_filters_path(self) -> Path:
        return data_dir() / "custom.txt"

    def custom_filters(self) -> str:
        try:
            return self.custom_filters_path().read_text(encoding="utf-8")
        except OSError:
            return ""

    def save_custom_filters(self, text: str):
        p = self.custom_filters_path()
        tmp = p.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, p)
        self.rebuild()

    def last_update(self) -> float:
        try:
            return float(self.settings.value("last_update", 0) or 0)
        except (TypeError, ValueError):
            return 0.0

    # ------------------------------------------------------------------
    # Listas y motor
    # ------------------------------------------------------------------

    @staticmethod
    def list_path(fname: str) -> Path:
        """Copia descargada si existe; si no, la que viene con el plugin."""
        user = data_dir() / "lists" / fname
        if user.exists() and user.stat().st_size > 0:
            return user
        return BUNDLED_LISTS_DIR / fname

    def _read_lines(self):
        lines = []
        enabled = set(self.enabled_lists())
        files = [f for lid, _n, _u, f, _d in FILTER_LISTS if lid in enabled] + [EXTRA_LIST]
        for fname in files:
            try:
                with open(self.list_path(fname), "r", encoding="utf-8", errors="replace") as fh:
                    lines.extend(fh.read().splitlines())
            except OSError as e:
                logger.warning("AdBlock: no se pudo leer %s: %s", fname, e)
        lines.extend(self.custom_filters().splitlines())
        return lines

    def rebuild(self):
        """Compila las listas en segundo plano y publica el motor nuevo."""
        if self._building:
            self._rebuild_again = True
            return
        self._building = True

        def work():
            t0 = time.time()
            try:
                eng = E.Engine.from_lines(self._read_lines())
                msg = "%.1fs" % (time.time() - t0)
            except Exception as e:  # pragma: no cover
                logger.exception("AdBlock: error compilando listas")
                eng, msg = None, str(e)
            self._built.emit(eng, msg)

        threading.Thread(target=work, name="katphi-adblock-build", daemon=True).start()

    def _on_built(self, eng, msg):
        self._building = False
        if eng is not None:
            self.engine = eng
            self._script_cache.clear()
            st = eng.stats
            logger.info("AdBlock: %s reglas de red, %s cosméticas, %s scriptlets (%s)",
                        st["network"], st["cosmetic"], st["scriptlets"], msg)
            print(f"[AdBlock] Motor listo: {st['network']} reglas de red, "
                  f"{st['cosmetic']} cosméticas, {st['scriptlets']} scriptlets ({msg})")
            self.engine_ready.emit()
        if self._rebuild_again:
            self._rebuild_again = False
            self.rebuild()

    def maybe_update(self):
        if time.time() - self.last_update() > UPDATE_INTERVAL:
            self.update_lists()

    def update_lists(self):
        """Descarga las listas activas (hilo de fondo, por Tor si está activo)."""
        if self._updating.is_set():
            return
        self._updating.set()

        def work():
            ok_count, errors = 0, []
            try:
                import requests
                try:
                    from net_proxy import requests_proxies
                except ImportError:
                    def requests_proxies(_u=""):
                        return None
                enabled = set(self.enabled_lists())
                for lid, name, url, fname, _d in FILTER_LISTS:
                    if lid not in enabled:
                        continue
                    try:
                        r = requests.get(url, timeout=DOWNLOAD_TIMEOUT, proxies=requests_proxies(url),
                                         headers={"User-Agent": "KatphiAdBlock/1.0"})
                        r.raise_for_status()
                        text = r.text
                        head = text[:2000]
                        if text.count("\n") < 50 or not ("[Adblock" in head or "! Title" in head):
                            raise ValueError(tr("no parece una lista de filtros"))
                        dest = data_dir() / "lists" / fname
                        tmp = dest.with_suffix(".tmp")
                        tmp.write_text(text, encoding="utf-8")
                        os.replace(tmp, dest)
                        ok_count += 1
                    except Exception as e:
                        errors.append(f"{name}: {e}")
                        logger.warning("AdBlock: error descargando %s: %s", name, e)
            finally:
                self._updating.clear()
            if ok_count:
                self.settings.setValue("last_update", time.time())
            msg = tr("{n} listas actualizadas", n=ok_count)
            if errors:
                msg += ". " + tr("Errores: {e}", e="; ".join(errors))
            # Las señales emitidas desde este hilo las entrega Qt en el de la interfaz
            if ok_count:
                self.rebuild_from_thread()
            self.lists_updated.emit(ok_count > 0, msg)

        threading.Thread(target=work, name="katphi-adblock-update", daemon=True).start()

    def rebuild_from_thread(self):
        """rebuild() desde un hilo de fondo: compila aquí mismo y publica por señal."""
        try:
            eng = E.Engine.from_lines(self._read_lines())
        except Exception:
            logger.exception("AdBlock: error compilando listas")
            return
        self._built.emit(eng, "update")

    # ------------------------------------------------------------------
    # Decisión por petición (la llama el interceptor de Privacidad)
    # ------------------------------------------------------------------

    def should_block(self, info) -> bool:
        eng = self.engine
        if eng is None or not self.active:
            return False
        t = self._types.get(info.resourceType(), E.T_OTHER)
        if t & E.T_DOCUMENT:
            return False
        qurl = info.requestUrl()
        if qurl.scheme() not in ("http", "https", "ws", "wss"):
            return False
        fp = info.firstPartyUrl()
        page_host = fp.host().lower()
        if self.is_allowlisted(page_host):
            return False
        if page_host and eng.page_flags(fp.toString(), page_host) & E.PF_DOCUMENT:
            return False
        src_host = page_host
        try:
            ini = info.initiator()
            if ini.isValid() and ini.host():
                src_host = ini.host().lower()
        except Exception:
            pass
        try:
            method = bytes(info.requestMethod()).decode("ascii", "ignore")
        except Exception:
            method = "GET"
        decision, _f = eng.match(qurl.toString(), qurl.host(), src_host, t, method)
        if decision == "block":
            self.total_blocked += 1
            self.blocked_by_page[page_host] = self.blocked_by_page.get(page_host, 0) + 1
            return True
        return False

    def reset_page_count(self, host: str):
        self.blocked_by_page.pop((host or "").lower(), None)

    # ------------------------------------------------------------------
    # Scripts (del perfil: están desde el primer instante de cada documento,
    # sin depender de cambiarlos a tiempo antes de cada navegación)
    # ------------------------------------------------------------------

    def _sources(self):
        src = self._script_cache.get("__profile__")
        if src is None:
            eng = self.engine
            allow = sorted(self._allow)
            spec_b, js_b = E.cosmetic_buckets(eng)
            src = (JS.generic_script(eng.cosmetic.generic, allow),
                   JS.specific_script(spec_b, allow),
                   JS.scriptlets_script(js_b, allow))
            self._script_cache["__profile__"] = src
        return src

    def install_profile(self, profile):
        if profile is None:
            return
        if not any(p is profile for p in self._profiles):
            self._profiles.append(profile)
        try:
            col = profile.scripts()
        except RuntimeError:
            return
        for name in _ALL_SCRIPTS:
            _remove_scripts(col, name)
        if not self.active or self.engine is None:
            return
        generic, specific, scriptlets = self._sources()
        col.insert(_make_script(SCRIPT_GENERIC, generic, _APP_WORLD, True))
        col.insert(_make_script(SCRIPT_SPECIFIC, specific, _APP_WORLD, False))
        col.insert(_make_script(SCRIPT_SCRIPTLETS, scriptlets, QWebEngineScript.MainWorld, True))

    def refresh_profiles(self):
        alive = []
        for p in self._profiles:
            try:
                p.scripts()
            except RuntimeError:
                continue
            alive.append(p)
        self._profiles = []
        for p in alive:
            self.install_profile(p)

    def remove_all(self):
        for p in self._profiles:
            try:
                col = p.scripts()
            except RuntimeError:
                continue
            for name in _ALL_SCRIPTS:
                _remove_scripts(col, name)
