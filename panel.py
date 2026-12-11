"""Panel lateral de Katphi AdBlock."""

from __future__ import annotations

import time

from adblock_i18n import tr
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QGroupBox, QHBoxLayout, QInputDialog, QLabel,
                               QListWidget, QPlainTextEdit, QScrollArea, QVBoxLayout,
                               QWidget)

from base_panel import BasePanel
from core import FILTER_LISTS


class AdBlockPanel(BasePanel):

    def __init__(self, plugin, parent=None):
        self._plugin = plugin
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setInterval(1500)
        self._timer.timeout.connect(self._refresh_counts)
        self._timer.start()
        core = plugin.core
        core.lists_updated.connect(self._on_lists_updated)

    # ── BasePanel ──

    def setup_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        title = QLabel(tr("BLOQUEADOR DE ANUNCIOS"))
        title.setStyleSheet("QWidget { font-size: 11px; font-weight: 600; letter-spacing: 0.8px; "
                            "background: transparent; }")
        layout.addWidget(title)

        self.active_check = QCheckBox(tr("Bloquear anuncios y rastreadores"))
        self.active_check.toggled.connect(self._on_active_toggled)
        layout.addWidget(self.active_check)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.page_label = QLabel()
        self.page_label.setWordWrap(True)
        layout.addWidget(self.page_label)

        # Sitio actual
        site_row = QHBoxLayout()
        self.site_label = QLabel()
        self.site_label.setWordWrap(True)
        site_row.addWidget(self.site_label, 1)
        self.site_btn = self.create_icon_button("shield", "", self._toggle_current_site, size=30, icon_size=16)
        site_row.addWidget(self.site_btn)
        layout.addLayout(site_row)

        # Listas
        lists_box = QGroupBox(tr("Listas de filtros"))
        lists_layout = QVBoxLayout(lists_box)
        self.list_checks = {}
        for lid, name, _url, _fname, _default in FILTER_LISTS:
            cb = QCheckBox(name)
            cb.toggled.connect(lambda on, l=lid: self._plugin.core.set_list_enabled(l, on))
            self.list_checks[lid] = cb
            lists_layout.addWidget(cb)
        upd_row = QHBoxLayout()
        self.update_label = QLabel()
        self.update_label.setWordWrap(True)
        upd_row.addWidget(self.update_label, 1)
        self.update_btn = self.create_icon_button("refresh", tr("Actualizar las listas ahora"),
                                                  self._update_now, size=30, icon_size=16)
        upd_row.addWidget(self.update_btn)
        lists_layout.addLayout(upd_row)
        credit = QLabel(tr("Listas de EasyList (easylist.to) y uBlock Origin (uAssets), "
                           "con licencia GPLv3 / CC BY-SA."))
        credit.setWordWrap(True)
        credit.setStyleSheet("QLabel { font-size: 10px; background: transparent; }")
        lists_layout.addWidget(credit)
        layout.addWidget(lists_box)

        # Sitios permitidos
        allow_box = QGroupBox(tr("Sitios sin bloqueo"))
        allow_layout = QVBoxLayout(allow_box)
        self.allow_list = QListWidget()
        self.allow_list.setMaximumHeight(120)
        allow_layout.addWidget(self.allow_list)
        allow_btns = self.create_icon_button_row([
            ("plus", tr("Añadir sitio"), self._add_allowed),
            ("ide_trash", tr("Quitar el sitio seleccionado"), self._remove_allowed),
        ]) if hasattr(self, "create_icon_button_row") else None
        if allow_btns is not None:
            allow_layout.addLayout(allow_btns)
        layout.addWidget(allow_box)

        # Filtros propios
        custom_box = QGroupBox(tr("Mis filtros"))
        custom_layout = QVBoxLayout(custom_box)
        hint = QLabel(tr("Una regla por línea, con la sintaxis de Adblock Plus / uBlock "
                         "(p. ej. ||anuncios.ejemplo.com^ o ejemplo.com##.banner)."))
        hint.setWordWrap(True)
        custom_layout.addWidget(hint)
        self.custom_edit = QPlainTextEdit()
        self.custom_edit.setMinimumHeight(110)
        self.custom_edit.setPlainText(self._plugin.core.custom_filters())
        custom_layout.addWidget(self.custom_edit)
        save_row = QHBoxLayout()
        self.custom_status = QLabel()
        save_row.addWidget(self.custom_status, 1)
        save_row.addWidget(self.create_icon_button("check", tr("Guardar y aplicar mis filtros"),
                                                   self._save_custom, size=30, icon_size=16))
        custom_layout.addLayout(save_row)
        layout.addWidget(custom_box)
        layout.addStretch(1)

    # ── estado ──

    def refresh(self):
        core = self._plugin.core
        self.active_check.blockSignals(True)
        self.active_check.setChecked(core.active)
        self.active_check.blockSignals(False)
        enabled = set(core.enabled_lists())
        for lid, cb in self.list_checks.items():
            cb.blockSignals(True)
            cb.setChecked(lid in enabled)
            cb.blockSignals(False)
        eng = core.engine
        if not core.active:
            self.status_label.setText(tr("Desactivado. Los anuncios se muestran."))
        elif eng is None:
            self.status_label.setText(tr("Cargando listas de filtros..."))
        else:
            st = eng.stats
            self.status_label.setText(tr(
                "Activo: {net} reglas de red, {cos} de elementos y {js} scriptlets.",
                net=f"{st['network']:,}".replace(",", "."),
                cos=f"{st['cosmetic']:,}".replace(",", "."),
                js=f"{st['scriptlets']:,}".replace(",", ".")))
        ts = core.last_update()
        if ts:
            self.update_label.setText(tr("Listas actualizadas el {date}",
                                         date=time.strftime("%d/%m/%Y %H:%M", time.localtime(ts))))
        else:
            self.update_label.setText(tr("Listas incluidas con Katphi (se actualizan solas cada 4 días)"))
        self.allow_list.clear()
        for h in core.allowlist():
            self.allow_list.addItem(h)
        self._refresh_counts()

    def _refresh_counts(self):
        if not self.isVisible():
            return
        core = self._plugin.core
        view = self._plugin.current_view()
        host = ""
        if view is not None:
            try:
                host = view.url().host().lower()
            except RuntimeError:
                host = ""
        n_page = core.blocked_by_page.get(host, 0) if host else 0
        self.page_label.setText(tr("Bloqueado en esta página: {n} · En esta sesión: {t}",
                                   n=n_page, t=core.total_blocked))
        if host:
            allowed = core.is_allowlisted(host)
            self.site_label.setText(
                tr("{host}: bloqueador desactivado en este sitio", host=host) if allowed
                else tr("{host}: bloqueando anuncios", host=host))
            self.site_btn.setToolTip(tr("Activar en este sitio") if allowed
                                     else tr("Desactivar en este sitio"))
            self.site_btn.setEnabled(True)
        else:
            self.site_label.setText("")
            self.site_btn.setEnabled(False)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    # ── acciones ──

    def _on_active_toggled(self, on):
        self._plugin.set_active(on)
        self.refresh()

    def _toggle_current_site(self):
        view = self._plugin.current_view()
        if view is None:
            return
        host = view.url().host().lower()
        if not host:
            return
        self._plugin.set_site_allowed(host, not self._plugin.core.is_allowlisted(host), view)
        self.refresh()

    def _add_allowed(self):
        host, ok = QInputDialog.getText(self, tr("Sitio sin bloqueo"),
                                        tr("Dominio (p. ej. ejemplo.com):"))
        host = (host or "").strip().lower()
        for prefix in ("https://", "http://"):
            if host.startswith(prefix):
                host = host[len(prefix):]
        host = host.split("/")[0]
        if ok and host:
            self._plugin.set_site_allowed(host, True)
            self.refresh()

    def _remove_allowed(self):
        item = self.allow_list.currentItem()
        if item is None:
            return
        self._plugin.set_site_allowed(item.text(), False)
        self.refresh()

    def _update_now(self):
        self.update_label.setText(tr("Descargando listas..."))
        self._plugin.core.update_lists()

    def _on_lists_updated(self, ok, msg):
        self.refresh()
        if not ok:
            self.update_label.setText(msg)

    def _save_custom(self):
        self._plugin.core.save_custom_filters(self.custom_edit.toPlainText())
        self.custom_status.setText(tr("Guardado. Se aplica en las páginas que cargues ahora."))
