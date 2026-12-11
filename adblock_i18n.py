"""
Textos del plugin adblock en el idioma del navegador (español / inglés).

Los módulos del plugin importan ``from adblock_i18n import tr``. Con un
navegador con i18n (3.6.2+) se registra este catálogo y tr() traduce; con un
navegador anterior tr() devuelve el texto en español tal cual.
EN = español -> inglés.
"""

EN = {
    'Activar el bloqueador de anuncios en {host}': 'Enable the ad blocker on {host}',
    'Activar en este sitio': 'Enable on this site',
    'Activo: {net} reglas de red, {cos} de elementos y {js} scriptlets.': 'Active: {net} network rules, {cos} element rules and {js} scriptlets.',
    'Actualizar las listas ahora': 'Update the lists now',
    'Añadir sitio': 'Add site',
    'BLOQUEADOR DE ANUNCIOS': 'AD BLOCKER',
    'Bloquea anuncios, rastreadores y anuncios de YouTube con EasyList, EasyPrivacy y uBlock filters': 'Blocks ads, trackers and YouTube ads with EasyList, EasyPrivacy and uBlock filters',
    'Bloqueado en esta página: {n} · En esta sesión: {t}': 'Blocked on this page: {n} · This session: {t}',
    'Bloqueador de anuncios': 'Ad blocker',
    'Katphi AdBlock necesita Katphi Browser 3.6.2 o posterior. Actualiza el navegador desde katphi.com.': 'Katphi AdBlock needs Katphi Browser 3.6.2 or later. Update the browser from katphi.com.',
    'Bloquear anuncios y rastreadores': 'Block ads and trackers',
    'Cargando listas de filtros...': 'Loading filter lists...',
    'Desactivado. Los anuncios se muestran.': 'Disabled. Ads are shown.',
    'Desactivar el bloqueador de anuncios en {host}': 'Disable the ad blocker on {host}',
    'Desactivar en este sitio': 'Disable on this site',
    'Descargando listas...': 'Downloading lists...',
    'Dominio (p. ej. ejemplo.com):': 'Domain (e.g. example.com):',
    'Errores: {e}': 'Errors: {e}',
    'Guardado. Se aplica en las páginas que cargues ahora.': 'Saved. It applies to the pages you load from now on.',
    'Guardar y aplicar mis filtros': 'Save and apply my filters',
    'Listas actualizadas el {date}': 'Lists updated on {date}',
    'Listas de EasyList (easylist.to) y uBlock Origin (uAssets), con licencia GPLv3 / CC BY-SA.': 'Lists by EasyList (easylist.to) and uBlock Origin (uAssets), licensed GPLv3 / CC BY-SA.',
    'Listas de filtros': 'Filter lists',
    'Listas incluidas con Katphi (se actualizan solas cada 4 días)': 'Lists bundled with Katphi (they update themselves every 4 days)',
    'Mis filtros': 'My filters',
    'Quitar el sitio seleccionado': 'Remove the selected site',
    'Sitio sin bloqueo': 'Site without blocking',
    'Sitios sin bloqueo': 'Sites without blocking',
    'Una regla por línea, con la sintaxis de Adblock Plus / uBlock (p. ej. ||anuncios.ejemplo.com^ o ejemplo.com##.banner).': 'One rule per line, in Adblock Plus / uBlock syntax (e.g. ||ads.example.com^ or example.com##.banner).',
    'no parece una lista de filtros': 'does not look like a filter list',
    '{host}: bloqueador desactivado en este sitio': '{host}: blocker disabled on this site',
    '{host}: bloqueando anuncios': '{host}: blocking ads',
    '{n} listas actualizadas': '{n} lists updated',
}

ES = {}

try:
    from i18n import register_catalog as _register, tr  # noqa: F401
except ImportError:  # navegador sin i18n
    def tr(text, **kw):
        if not kw:
            return text
        try:
            return text.format(**kw)
        except (KeyError, IndexError, ValueError):
            return text
else:
    _register(EN, "en")
    _register(ES, "es")
