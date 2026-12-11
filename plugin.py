#!/usr/bin/env python3
"""
Katphi AdBlock - bloqueador de anuncios y rastreadores.

- Red: cada petición pasa por el motor (engine.py) desde el interceptor de
  Privacidad (privacy.set_external_ad_decider). Qt solo admite un
  interceptor por perfil y ese ya lo gestiona Privacidad (User-Agent, DNT),
  así que el plugin no instala otro: le pasa su función de decisión.
- Elementos: un script por perfil oculta los anuncios genéricos y, antes de
  cada navegación, la página recibe los selectores y scriptlets de su sitio.
- YouTube: los anuncios se quitan de las respuestas del reproductor.

El interruptor general es el de Privacidad ("Bloquear anuncios"): el panel
del plugin usa el mismo ajuste.
"""

try:
    from adblock_i18n import tr
except ImportError:  # carpeta del plugin aún fuera de sys.path
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
    from adblock_i18n import tr

import os
import sys

_PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
if _PLUGIN_DIR not in sys.path:
    sys.path.insert(0, _PLUGIN_DIR)

from PySide6.QtCore import QTimer
from PySide6.QtGui import QAction

from plugins.plugin_base import PluginBase, PluginMetadata

PLUGIN_ID = "adblock"
VERSION = "1.0.1"


class AdBlockPlugin(PluginBase):

    def __init__(self):
        super().__init__()
        self.browser = None
        self.core = None
        self.panel = None
        self.sidebar_action = None
        self._ext = None
        self._update_timer = None

    def get_metadata(self) -> PluginMetadata:
        return PluginMetadata(
            id=PLUGIN_ID,
            name="Katphi AdBlock",
            version=VERSION,
            author="Katphi Team",
            description=tr("Bloquea anuncios, rastreadores y anuncios de YouTube con "
                           "EasyList, EasyPrivacy y uBlock filters"),
            permissions=["network", "ui_modification"],
            tags=["adblock", "privacy", "ads", "anuncios", "youtube"],
        )

    # ------------------------------------------------------------------

    def initialize(self, browser_instance) -> bool:
        # Navegadores anteriores a 3.6.2 no tienen el punto de enganche en
        # Privacidad: el plugin no puede bloquear nada y no debe romper.
        import privacy
        if not hasattr(privacy, "set_external_ad_decider"):
            import logging
            logging.getLogger(__name__).warning(
                "Katphi AdBlock necesita Katphi Browser 3.6.2 o posterior")
            try:
                from PySide6.QtWidgets import QMessageBox
                QTimer.singleShot(1500, lambda: QMessageBox.information(
                    browser_instance, tr("Bloqueador de anuncios"),
                    tr("Katphi AdBlock necesita Katphi Browser 3.6.2 o posterior. "
                       "Actualiza el navegador desde katphi.com.")))
            except Exception:
                pass
            return False

        from core import AdBlockCore
        from panel import AdBlockPanel

        self.browser = browser_instance
        self.core = AdBlockCore()
        self.core.active = self._block_ads_setting()
        self.core.engine_ready.connect(self._on_engine_ready)

        # Interceptor de Privacidad -> decisión del plugin
        import privacy
        privacy.set_external_ad_decider(self.core.should_block)

        pm = getattr(browser_instance, "privacy_manager", None)
        if pm is not None and hasattr(pm, "settings_changed"):
            pm.settings_changed.connect(self._on_privacy_changed)

        tm = getattr(browser_instance, "tab_manager", None)
        self._ext = getattr(tm, "extensions", None)
        if self._ext is not None:
            self._ext.register("tab_setup_hook", self._on_tab_setup)
            self._ext.register("navigation_filter", self._on_navigation)
            self._ext.register("page_menu_provider", self._on_page_menu)

        self.panel = AdBlockPanel(self)
        if hasattr(browser_instance, "_make_strip_action"):
            self.sidebar_action = browser_instance._make_strip_action(
                "shield", tr("Bloqueador de anuncios"), self.toggle_panel)

        self.core.rebuild()
        # Actualización de listas en segundo plano (cada 4 días)
        self._update_timer = QTimer()
        self._update_timer.setInterval(6 * 3600 * 1000)
        self._update_timer.timeout.connect(self.core.maybe_update)
        self._update_timer.start()
        QTimer.singleShot(60 * 1000, self.core.maybe_update)
        return True

    def shutdown(self) -> bool:
        try:
            import privacy
            privacy.set_external_ad_decider(None)
        except Exception:
            pass
        if self._update_timer is not None:
            self._update_timer.stop()
        pm = getattr(self.browser, "privacy_manager", None)
        if pm is not None:
            try:
                pm.settings_changed.disconnect(self._on_privacy_changed)
            except (RuntimeError, TypeError):
                pass
        if self._ext is not None:
            for kind, cb in (("tab_setup_hook", self._on_tab_setup),
                             ("navigation_filter", self._on_navigation),
                             ("page_menu_provider", self._on_page_menu)):
                self._ext.unregister(kind, cb)
        if self.core is not None:
            self.core.remove_all()
        return True

    # ------------------------------------------------------------------
    # Panel
    # ------------------------------------------------------------------

    def get_panel(self):
        return self.panel

    def get_sidebar_action(self):
        return self.sidebar_action

    # ------------------------------------------------------------------
    # Asistente y control por voz
    # ------------------------------------------------------------------

    def get_assistant_tools(self):
        """«Desactiva el bloqueador en esta web», «¿cuántos anuncios has bloqueado?»..."""
        if self.core is None:
            return []
        page = r"(?: (?:en|para) (?:esta|la) (?:pagina|web))"
        blocker = r"(?:el )?(?:bloqueador(?: de anuncios)?|adblock|bloqueo de anuncios)"
        return [{
            "tag": "adblock",
            "name": "Katphi AdBlock",
            "prompt": ("Katphi AdBlock plugin (blocks ads and trackers):\n"
                       "- <adblock>status</adblock> says whether it is on and how many ads it blocked on this page.\n"
                       "- <adblock>site off</adblock> stops blocking on the current site (when a page breaks); "
                       "<adblock>site on</adblock> blocks there again.\n"
                       "- <adblock>on</adblock> / <adblock>off</adblock> turn it on or off everywhere."),
            "run": self._assistant_run,
            "direct_llm": False,
            "direct": [
                (rf"(?:desactiva|quita|apaga|para|pausa) {blocker}{page}", "site off"),
                (rf"(?:activa|pon|enciende|vuelve a activar) {blocker}{page}", "site on"),
                (rf"(?:desactiva|quita|apaga) {blocker}(?: en todas partes| del todo)?", "off"),
                (rf"(?:activa|pon|enciende) {blocker}(?: en todas partes)?", "on"),
                (r"(?:cuantos )?anuncios (?:has )?bloquead[oa]s?(?: en esta pagina)?|"
                 rf"(?:esta|estado del?) {blocker}(?: activado)?", "status"),
            ],
        }]

    def _assistant_run(self, arg, done):
        arg = (arg or "status").strip().lower()
        view = self.current_view()
        host = ""
        try:
            url = view.url() if view is not None else None
            if url is not None and url.scheme() in ("http", "https"):
                host = url.host().lower()
        except RuntimeError:
            pass
        if arg in ("on", "off"):
            self.set_active(arg == "on")
            done(True, tr("Bloqueador de anuncios activado.") if arg == "on"
                 else tr("Bloqueador de anuncios desactivado en todas partes."), "")
            return
        if arg in ("site off", "site on"):
            if not host:
                done(False, tr("Abre una página web para cambiar el bloqueo en ese sitio."), "")
                return
            allow = arg == "site off"
            self.set_site_allowed(host, allow, view)
            done(True, tr("No bloquearé anuncios en {host}; recargando la página.", host=host) if allow
                 else tr("Vuelvo a bloquear anuncios en {host}.", host=host), "")
            return
        if arg == "status":
            if not self.core.active:
                done(True, tr("El bloqueador de anuncios está desactivado."), "")
                return
            if host and self.core.is_allowlisted(host):
                done(True, tr("El bloqueador está activo, pero no en {host}.", host=host), "")
                return
            n = self.core.blocked_by_page.get(host, 0) if host else 0
            done(True, tr("Bloqueador activo: {n} anuncios y rastreadores bloqueados en esta página.", n=n)
                 if host else tr("Bloqueador activo."), "")
            return
        done(False, tr("Orden no válida para el bloqueador: {arg}", arg=arg),
             "[Browser] Unknown <adblock> command. Use status, on, off, site on or site off.")

    def get_settings_widget(self):
        return self.panel

    def toggle_panel(self):
        main = self.browser
        stack = getattr(main, "advanced_panel_stack", None)
        if stack is None or self.panel is None:
            return
        if stack.currentWidget() is self.panel and stack.isVisible():
            main.hide_advanced_panel()
        else:
            self.panel.refresh()
            main.show_advanced_panel(self.panel)

    # ------------------------------------------------------------------
    # Ajuste "Bloquear anuncios" (Privacidad)
    # ------------------------------------------------------------------

    def _block_ads_setting(self) -> bool:
        pm = getattr(self.browser, "privacy_manager", None)
        try:
            return bool(pm.settings.get_setting("block_ads")) if pm is not None else True
        except Exception:
            return True

    def set_active(self, active: bool):
        """Activa o desactiva el bloqueo (mismo ajuste que Privacidad)."""
        active = bool(active)
        pm = getattr(self.browser, "privacy_manager", None)
        box = getattr(pm, "feature_checks", {}).get("block_ads") if pm is not None else None
        if box is not None:
            if box.isChecked() != active:
                # Privacidad guarda el ajuste, reinstala el interceptor y
                # emite settings_changed (que llega a _on_privacy_changed)
                box.setChecked(active)
        elif pm is not None:
            pm.settings.set_setting("block_ads", active)
            pm.settings_changed.emit()
        self._apply_active(active)

    def _on_privacy_changed(self):
        self._apply_active(self._block_ads_setting())

    def _apply_active(self, active: bool):
        if self.core is None or self.core.active == active:
            return
        self.core.active = active
        self._refresh_all()
        if self.panel is not None:
            self.panel.refresh()

    # ------------------------------------------------------------------
    # Pestañas
    # ------------------------------------------------------------------

    def _views(self):
        tm = getattr(self.browser, "tab_manager", None)
        tabs = getattr(tm, "tabs", None)
        if tabs is None:
            return []
        out = []
        for i in range(tabs.count()):
            w = tabs.widget(i)
            if w is not None and hasattr(w, "page"):
                out.append(w)
        return out

    def current_view(self):
        tm = getattr(self.browser, "tab_manager", None)
        try:
            w = tm.tabs.currentWidget()
        except Exception:
            return None
        return w if w is not None and hasattr(w, "page") else None

    def _on_engine_ready(self):
        self._refresh_all()
        if self.panel is not None:
            self.panel.refresh()

    def _refresh_all(self):
        """Reinstala los scripts en todos los perfiles conocidos."""
        core = self.core
        try:
            from PySide6.QtWebEngineCore import QWebEngineProfile
            core.install_profile(QWebEngineProfile.defaultProfile())
        except Exception:
            pass
        for view in self._views():
            try:
                core.install_profile(view.page().profile())
            except RuntimeError:
                continue
        core.refresh_profiles()

    def _on_tab_setup(self, browser, profile):
        if self.core is not None:
            self.core.install_profile(profile)

    def _on_navigation(self, browser, url, nav_type):
        """Navegación del marco principal: reinicia el contador de la página."""
        if self.core is not None:
            try:
                if url.host().lower() != (browser.url().host() or "").lower():
                    self.core.reset_page_count(url.host())
            except RuntimeError:
                pass
        return False  # nunca cancela la navegación

    def _on_page_menu(self, menu, browser, link_url):
        if self.core is None:
            return
        try:
            url = browser.url()
        except RuntimeError:
            return
        host = url.host().lower()
        if not host or url.scheme() not in ("http", "https"):
            return
        menu.addSeparator()
        if self.core.is_allowlisted(host):
            act = QAction(tr("Activar el bloqueador de anuncios en {host}", host=host), menu)
            act.triggered.connect(lambda: self.set_site_allowed(host, False, browser))
        else:
            act = QAction(tr("Desactivar el bloqueador de anuncios en {host}", host=host), menu)
            act.triggered.connect(lambda: self.set_site_allowed(host, True, browser))
        menu.addAction(act)

    def set_site_allowed(self, host, allowed, browser=None):
        """allowed=True: el sitio queda en la lista blanca (sin bloqueo)."""
        host = host.lower()
        if host.startswith("www."):
            host = host[4:]
        items = set(self.core.allowlist())
        if allowed:
            items.add(host)
        else:
            items = {h for h in items if not (host == h or host.endswith("." + h) or h.endswith("." + host))}
        self.core.set_allowlist(items)  # reinstala los scripts de los perfiles
        for view in self._views():
            try:
                vhost = view.url().host().lower()
            except RuntimeError:
                continue
            if vhost == host or vhost.endswith("." + host):
                view.reload()
        if self.panel is not None:
            self.panel.refresh()


# ============================================================================
# Interfaz del módulo para UnifiedPluginManager
# ============================================================================

_plugin_instance = None


def initialize_plugin():
    global _plugin_instance
    if _plugin_instance is None:
        _plugin_instance = AdBlockPlugin()
    return True


def get_plugin_instance():
    return _plugin_instance


def shutdown_plugin():
    global _plugin_instance
    if _plugin_instance is not None:
        _plugin_instance.shutdown()
        _plugin_instance = None
    return True


shutdown = shutdown_plugin
