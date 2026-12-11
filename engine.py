"""
Motor de filtrado de Katphi AdBlock (Python puro, sin Qt).

Entiende la sintaxis de Adblock Plus / uBlock Origin que usan EasyList,
EasyPrivacy, EasyList Spanish y uBlock filters:

- Red: ``||host^``, ``|`` anclas, ``^`` separador, ``*``, ``/regex/`` y
  las opciones de tipo (script, image, xhr, subdocument...), ``~tipo``,
  third-party/1p/3p, domain=/from=, to=, denyallow=, method=, important,
  match-case, badfilter, redirect= (se trata como bloqueo) y las
  excepciones de página ($document, $elemhide, $generichide,
  $specifichide). Un filtro con una opción que no se sabe aplicar se
  descarta entero: es mejor no bloquear que romper una web.
- Cosmético: ``##`` genérico y por dominio, ``#@#`` excepciones, entidades
  ``ejemplo.*``, ``:style()``, ``:remove()`` y procedimentales sencillos
  (``:has-text()``, ``:-abp-contains()``, ``:upward()``, ``:-abp-has()``).
- Scriptlets de uBlock (``##+js(...)``), que ejecuta scripts.SCRIPTLETS_JS.

Búsqueda: cada filtro de red se indexa por un token (la palabra más rara de
su patrón) o por su host si es ``||host^``; para cada petición solo se
evalúan los filtros cuyo token aparece en la URL. Las regex se compilan la
primera vez que hacen falta.
"""

from __future__ import annotations

import re
from collections import OrderedDict

# --------------------------------------------------------------------------
# Tipos de recurso
# --------------------------------------------------------------------------

T_DOCUMENT = 1 << 0
T_SUBDOCUMENT = 1 << 1
T_STYLESHEET = 1 << 2
T_SCRIPT = 1 << 3
T_IMAGE = 1 << 4
T_FONT = 1 << 5
T_OBJECT = 1 << 6
T_XHR = 1 << 7
T_PING = 1 << 8
T_MEDIA = 1 << 9
T_WEBSOCKET = 1 << 10
T_OTHER = 1 << 11
T_POPUP = 1 << 12

T_ALL_REQUESTS = (T_SUBDOCUMENT | T_STYLESHEET | T_SCRIPT | T_IMAGE | T_FONT |
                  T_OBJECT | T_XHR | T_PING | T_MEDIA | T_WEBSOCKET | T_OTHER)

TYPE_OPTIONS = {
    "document": T_DOCUMENT, "doc": T_DOCUMENT,
    "subdocument": T_SUBDOCUMENT, "frame": T_SUBDOCUMENT,
    "stylesheet": T_STYLESHEET, "css": T_STYLESHEET,
    "script": T_SCRIPT,
    "image": T_IMAGE,
    "font": T_FONT,
    "object": T_OBJECT, "object-subrequest": T_OBJECT,
    "xmlhttprequest": T_XHR, "xhr": T_XHR,
    "ping": T_PING, "beacon": T_PING,
    "media": T_MEDIA,
    "websocket": T_WEBSOCKET,
    "other": T_OTHER,
    "popup": T_POPUP,
}

# Opciones de las que no hay nada que aplicar (se ignoran sin descartar)
_NOOP_OPTIONS = {"_", "__", "___", "____", "reason", "stealth", "ehide", "shide", "ghide"}

# Opciones que este motor no puede aplicar: el filtro se descarta
_UNSUPPORTED_OPTIONS = {
    "csp", "removeparam", "queryprune", "header", "permissions", "replace",
    "urlskip", "uritransform", "urltransform", "redirect-rule", "cname",
    "ipaddress", "responseheader", "inline-script", "inline-font", "webrtc",
    "genericblock", "rewrite", "jsonprune", "hls", "app", "network", "cookie",
    "referrerpolicy", "extension", "content", "jsinject", "urlblock",
    "specificblock", "empty", "mp4",
}

# Tokens demasiado comunes para indexar
_COMMON_TOKENS = {"http", "https", "www", "com", "js", "html", "net", "org", "php", "ws", "wss"}

_TOKEN_RE = re.compile(r"[a-z0-9%]{2,}")
_TOKEN_CHAR = frozenset("abcdefghijklmnopqrstuvwxyz0123456789%")


# --------------------------------------------------------------------------
# Dominios (eTLD+1 aproximado sin descargar la Public Suffix List)
# --------------------------------------------------------------------------

_MULTI_SUFFIXES = frozenset("""
co.uk org.uk ac.uk gov.uk me.uk ltd.uk plc.uk net.uk sch.uk
com.au net.au org.au edu.au gov.au id.au co.nz net.nz org.nz govt.nz
co.jp ne.jp or.jp ac.jp go.jp co.kr or.kr ne.kr com.cn net.cn org.cn gov.cn
com.hk com.tw com.sg com.my com.ph com.vn co.th co.id co.in net.in org.in firm.in
com.br net.br org.br gov.br com.ar com.mx org.mx gob.mx com.co com.pe com.ve com.uy
com.ec com.bo com.py com.do com.gt com.sv com.hn com.ni com.pa com.cu cr.com
gob.es org.es com.es nom.es edu.es com.pt com.tr com.ua com.ru com.pl com.gr co.za
co.il com.eg com.sa com.ng co.ke com.pk
blogspot.com github.io gitlab.io herokuapp.com appspot.com cloudfront.net
azurewebsites.net netlify.app vercel.app pages.dev workers.dev firebaseapp.com web.app
""".split())


def registrable_domain(host: str) -> str:
    """eTLD+1 aproximado: 'a.b.example.co.uk' -> 'example.co.uk'."""
    if not host:
        return ""
    if host[-1].isdigit() or ":" in host:  # IP
        return host
    parts = host.split(".")
    if len(parts) <= 2:
        return host
    if ".".join(parts[-2:]) in _MULTI_SUFFIXES:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def host_suffixes(host: str):
    """'a.b.c' -> ['a.b.c', 'b.c', 'c'] (sufijos en límite de etiqueta)."""
    out = [host]
    i = host.find(".")
    while i != -1:
        out.append(host[i + 1:])
        i = host.find(".", i + 1)
    return out


def _entity_names(host: str):
    """Nombres para filtros de entidad 'ejemplo.*': 'www.ejemplo.co.uk' -> ['www.ejemplo.*', 'ejemplo.*']."""
    reg = registrable_domain(host)
    if not reg or reg == host and "." not in host:
        return []
    label = reg.split(".")[0]
    suffix = reg[len(label):]  # '.co.uk'
    base = host[: len(host) - len(suffix)] if host.endswith(suffix) else host
    return [s + ".*" for s in host_suffixes(base)]


def _domain_in(host: str, domains) -> bool:
    if not host or not domains:
        return False
    for s in host_suffixes(host):
        if s in domains:
            return True
    for e in _entity_names(host):
        if e in domains:
            return True
    return False


def _parse_domain_list(value: str, sep: str):
    inc, exc = set(), set()
    for d in value.split(sep):
        d = d.strip().lower()
        if not d:
            continue
        if d.startswith("~"):
            exc.add(d[1:])
        else:
            inc.add(d)
    return (frozenset(inc) or None), (frozenset(exc) or None)


# --------------------------------------------------------------------------
# Filtros de red
# --------------------------------------------------------------------------

class NetFilter:
    __slots__ = ("text", "exception", "important", "types", "party", "dom_inc",
                 "dom_exc", "to_inc", "to_exc", "denyallow", "methods", "match_case",
                 "kind", "data", "host", "_rx", "page_flags", "toks")

    # kind: 'host' (||host^ sin ruta), 'plain' (subcadena), 'regex'
    def __init__(self):
        self.text = ""
        self.exception = False
        self.important = False
        self.types = T_ALL_REQUESTS
        self.party = None          # True: solo terceros; False: solo propios
        self.dom_inc = self.dom_exc = None
        self.to_inc = self.to_exc = None
        self.denyallow = None
        self.methods = None
        self.match_case = False
        self.kind = "regex"
        self.data = ""
        self.host = None
        self._rx = None
        self.page_flags = 0        # excepciones de página ($document, $elemhide...)
        self.toks = ()

    def regex(self):
        rx = self._rx
        if rx is None:
            flags = 0 if self.match_case else re.IGNORECASE
            try:
                rx = re.compile(self.data, flags)
            except re.error:
                rx = re.compile(r"(?!x)x")  # nunca coincide
            self._rx = rx
        return rx

    def __getstate__(self):
        return {k: getattr(self, k) for k in self.__slots__ if k != "_rx"}

    def __setstate__(self, st):
        for k in self.__slots__:
            setattr(self, k, st.get(k))


# Excepciones de página
PF_DOCUMENT = 1
PF_ELEMHIDE = 2
PF_GENERICHIDE = 4
PF_SPECIFICHIDE = 8

_PAGE_FLAG_OPTIONS = {
    "document": PF_DOCUMENT, "doc": PF_DOCUMENT,
    "elemhide": PF_ELEMHIDE, "ehide": PF_ELEMHIDE,
    "generichide": PF_GENERICHIDE, "ghide": PF_GENERICHIDE,
    "specifichide": PF_SPECIFICHIDE, "shide": PF_SPECIFICHIDE,
}

_HOST_ONLY_RE = re.compile(r"^\|\|([a-z0-9.\-_]+)\^\|?$")
_SEP_RX = r"(?:[^\w.%-]|$)"
_HOST_ANCHOR_RX = r"^[a-z][a-z0-9+.-]*:(?://)?(?:[^/?#]*\.)?"


def _pattern_to_regex(p: str) -> str:
    left = ""
    if p.startswith("||"):
        left = _HOST_ANCHOR_RX
        p = p[2:]
    elif p.startswith("|"):
        left = "^"
        p = p[1:]
    right = ""
    if p.endswith("|") and not p.endswith("\\|"):
        right = "$"
        p = p[:-1]
    out = []
    for ch in p:
        if ch == "*":
            out.append(".*")
        elif ch == "^":
            out.append(_SEP_RX)
        else:
            out.append(re.escape(ch))
    body = "".join(out)
    # Comodines en los extremos no aportan nada y ralentizan
    while body.startswith(".*"):
        body = body[2:]
        if left == "^":
            left = ""
    while body.endswith(".*"):
        body = body[:-2]
        right = ""
    return left + body + right


def _pattern_tokens(p: str):
    """Tokens del patrón que aparecerán enteros en cualquier URL que coincida."""
    host_anchor = p.startswith("||")
    left_anchor = host_anchor or p.startswith("|")
    s = p.lstrip("|")
    if s.endswith("|"):
        s = s[:-1]
        right_anchor = True
    else:
        right_anchor = False
    s = s.lower()
    tokens = []
    n = len(s)
    i = 0
    while i < n:
        if s[i] in _TOKEN_CHAR:
            j = i
            while j < n and s[j] in _TOKEN_CHAR:
                j += 1
            before = s[i - 1] if i > 0 else None
            after = s[j] if j < n else None
            ok_left = (before is not None and before != "*") or (before is None and left_anchor)
            ok_right = (after is not None and after != "*") or (after is None and right_anchor)
            if ok_left and ok_right and j - i >= 2:
                tokens.append(s[i:j])
            i = j
        else:
            i += 1
    return tokens


def parse_network_filter(line: str):
    """Devuelve NetFilter, o None si la línea no es un filtro de red aplicable.

    Para $badfilter devuelve ('badfilter', texto_normalizado).
    """
    f = NetFilter()
    f.text = line
    if line.startswith("@@"):
        f.exception = True
        line = line[2:]

    pattern, options = line, ""
    if line.startswith("/") and line.rfind("/") > 0:
        # Regex: las opciones van después de la barra final
        end = line.rfind("/")
        dollar = line.find("$", end)
        if dollar != -1:
            pattern, options = line[:dollar], line[dollar + 1:]
    else:
        dollar = line.rfind("$")
        if dollar > 0 and re.match(r"[~a-z0-9_]", line[dollar + 1:dollar + 2] or " ", re.I):
            pattern, options = line[:dollar], line[dollar + 1:]

    types_pos = 0
    types_neg = 0
    badfilter = False
    redirect = False
    for raw in (options.split(",") if options else ()):
        opt = raw.strip()
        if not opt:
            continue
        name, _, value = opt.partition("=")
        name = name.lower()
        neg = name.startswith("~")
        if neg:
            name = name[1:]
        if name in TYPE_OPTIONS:
            if f.exception and not neg and name in _PAGE_FLAG_OPTIONS:
                f.page_flags |= _PAGE_FLAG_OPTIONS[name]
                continue
            if neg:
                types_neg |= TYPE_OPTIONS[name]
            else:
                types_pos |= TYPE_OPTIONS[name]
        elif name in ("elemhide", "generichide", "specifichide"):
            if not f.exception:
                return None
            f.page_flags |= _PAGE_FLAG_OPTIONS[name]
        elif name in ("third-party", "3p", "strict3p"):
            f.party = not neg
        elif name in ("first-party", "1p", "strict1p"):
            f.party = neg
        elif name in ("domain", "from"):
            f.dom_inc, f.dom_exc = _parse_domain_list(value, "|")
        elif name == "to":
            f.to_inc, f.to_exc = _parse_domain_list(value, "|")
        elif name == "denyallow":
            f.denyallow = _parse_domain_list(value, "|")[0]
        elif name == "method":
            f.methods = frozenset(m.strip().upper() for m in value.split("|")
                                  if m.strip() and not m.startswith("~")) or None
        elif name == "important":
            f.important = True
        elif name == "match-case":
            f.match_case = True
        elif name == "all":
            types_pos |= T_ALL_REQUESTS
        elif name == "badfilter":
            badfilter = True
        elif name == "redirect":
            redirect = True
        elif name in _NOOP_OPTIONS:
            continue
        elif name in _UNSUPPORTED_OPTIONS or name.startswith("redirect"):
            return None
        else:
            return None  # opción desconocida: no arriesgar

    if badfilter:
        norm = (("@@" if f.exception else "") + pattern + "$" +
                ",".join(o for o in options.split(",") if o.strip() != "badfilter"))
        return ("badfilter", norm.rstrip("$"))

    if f.exception and f.page_flags and not types_pos:
        # Excepción solo de página (@@||site^$document / $generichide)
        f.types = 0
    elif types_pos:
        f.types = types_pos & ~types_neg
    elif types_neg:
        f.types = T_ALL_REQUESTS & ~types_neg
    # Nunca bloqueamos navegaciones principales ni ventanas emergentes
    if not f.exception:
        f.types &= T_ALL_REQUESTS
        if not f.types:
            return None
    elif not f.types and not f.page_flags:
        return None
    _ = redirect  # $redirect=recurso: aquí simplemente se bloquea

    # ---- Patrón ----
    if pattern in ("", "*", "|", "||"):
        if not (f.dom_inc or f.to_inc or f.denyallow):
            return None  # filtro "todo" sin restricción de dominio: no
        f.kind = "any"
        return f
    if len(pattern) > 2 and pattern.startswith("/") and pattern.endswith("/"):
        f.kind = "regex"
        f.data = pattern[1:-1]
        try:
            re.compile(f.data)
        except re.error:
            return None
        return f
    plow = pattern if f.match_case else pattern.lower()
    m = _HOST_ONLY_RE.match(plow.lower())
    if m and not f.match_case:
        f.kind = "host"
        f.host = m.group(1)
        return f
    if not any(c in pattern for c in "|*^"):
        if len(pattern) < 3:
            return None
        f.kind = "plain"
        f.data = plow
        f.toks = tuple(t for t in _pattern_tokens("*" + plow.lower() + "*")
                       if t not in _COMMON_TOKENS)
        return f
    f.kind = "regex"
    f.data = _pattern_to_regex(plow)
    if not f.data or f.data in ("^", "$"):
        return None
    f.toks = tuple(t for t in _pattern_tokens(plow.lower()) if t not in _COMMON_TOKENS)
    return f


class _NetIndex:
    """Índice de filtros de red: por host, por token y resto."""

    __slots__ = ("by_host", "by_token", "fallback", "count")

    def __init__(self):
        self.by_host = {}
        self.by_token = {}
        self.fallback = []
        self.count = 0

    def build(self, filters, histogram):
        for f in filters:
            self.count += 1
            if f.kind == "host":
                self.by_host.setdefault(f.host, []).append(f)
                continue
            toks = f.toks
            if toks:
                best = min(toks, key=lambda t: histogram.get(t, 0))
                self.by_token.setdefault(best, []).append(f)
            else:
                self.fallback.append(f)


class Request:
    """Datos de una petición, ya normalizados."""
    __slots__ = ("url", "url_l", "host", "src_host", "type", "method", "third", "tokens")

    def __init__(self, url, host, src_host, rtype, method="GET"):
        self.url = url
        self.url_l = url.lower()
        self.host = (host or "").lower()
        self.src_host = (src_host or "").lower()
        self.type = rtype
        self.method = (method or "GET").upper()
        if self.src_host and self.host:
            self.third = registrable_domain(self.host) != registrable_domain(self.src_host)
        else:
            self.third = None
        self.tokens = None


def _options_match(f: NetFilter, r: Request) -> bool:
    if not (f.types & r.type):
        return False
    if f.party is not None and r.third is not None and f.party != r.third:
        return False
    if f.dom_inc or f.dom_exc:
        src = r.src_host
        if f.dom_exc and _domain_in(src, f.dom_exc):
            return False
        if f.dom_inc and not _domain_in(src, f.dom_inc):
            return False
    if f.to_inc or f.to_exc:
        if f.to_exc and _domain_in(r.host, f.to_exc):
            return False
        if f.to_inc and not _domain_in(r.host, f.to_inc):
            return False
    if f.denyallow and _domain_in(r.host, f.denyallow):
        return False
    if f.methods and r.method not in f.methods:
        return False
    return True


def _pattern_match(f: NetFilter, r: Request) -> bool:
    k = f.kind
    if k == "host":
        return True  # ya comprobado al buscar por host
    if k == "plain":
        return f.data in (r.url if f.match_case else r.url_l)
    if k == "any":
        return True
    return f.regex().search(r.url) is not None


def _match_index(idx: _NetIndex, r: Request, page_flag_mode=False):
    """Primer filtro del índice que coincide con la petición, o None."""
    host = r.host
    if idx.by_host:
        for s in host_suffixes(host):
            lst = idx.by_host.get(s)
            if lst:
                for f in lst:
                    if _options_match(f, r):
                        return f
    if r.tokens is None:
        r.tokens = set(_TOKEN_RE.findall(r.url_l))
    by_token = idx.by_token
    if by_token:
        for t in r.tokens:
            lst = by_token.get(t)
            if lst:
                for f in lst:
                    if _options_match(f, r) and _pattern_match(f, r):
                        return f
    for f in idx.fallback:
        if _options_match(f, r) and _pattern_match(f, r):
            return f
    return None


# --------------------------------------------------------------------------
# Cosmético
# --------------------------------------------------------------------------

_PROC_OPS = (":has-text(", ":-abp-contains(", ":contains(", ":upward(", ":xpath(",
             ":matches-css(", ":matches-css-before(", ":matches-css-after(",
             ":min-text-length(", ":watch-attr(", ":matches-path(", ":others(",
             ":if(", ":if-not(", ":nth-ancestor(", ":matches-attr(", ":matches-prop(",
             ":shadow(", ":-abp-properties(", ":matches-media(")
_SUPPORTED_PROC = (":has-text(", ":-abp-contains(", ":contains(", ":upward(", ":nth-ancestor(")


def _split_procedural(sel: str):
    """'div.x:has-text(Patrocinado):upward(2)' -> ('div.x', [['has-text','Patrocinado'],['upward','2']]).

    None si usa algo que no sabemos evaluar.
    """
    ops = []
    base_end = None
    i = 0
    n = len(sel)
    depth = 0
    while i < n:
        c = sel[i]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        elif c == ":" and depth == 0:
            for op in _PROC_OPS:
                if sel.startswith(op, i):
                    if op not in _SUPPORTED_PROC:
                        return None
                    if base_end is None:
                        base_end = i
                    # argumento hasta el paréntesis que cierra
                    j = i + len(op)
                    d = 1
                    while j < n and d:
                        if sel[j] == "\\":
                            j += 2
                            continue
                        if sel[j] == "(":
                            d += 1
                        elif sel[j] == ")":
                            d -= 1
                        j += 1
                    if d:
                        return None
                    arg = sel[i + len(op): j - 1]
                    name = op[1:-1]
                    if name in ("-abp-contains", "contains"):
                        name = "has-text"
                    if name == "nth-ancestor":
                        name = "upward"
                    ops.append([name, arg])
                    i = j
                    break
            else:
                if base_end is not None:
                    return None  # CSS normal después de un operador: no soportado
                i += 1
            continue
        elif base_end is not None and not c.isspace():
            return None
        i += 1
    if not ops:
        return None
    base = sel[:base_end].strip() or "*"
    return base, ops


def _parse_cosmetic(line: str, sep: str):
    """(dominios, selector) o None. sep es '##', '#@#', '#?#' o '#@?#'."""
    i = line.find(sep)
    return line[:i], line[i + len(sep):]


class Cosmetic:
    """Reglas cosméticas indexadas por dominio."""

    def __init__(self):
        self.generic = []            # selectores CSS genéricos
        self.generic_unhide = set()  # #@#sel sin dominio
        self.hide = {}               # dominio -> [selector]
        self.unhide = {}             # dominio -> {selector}
        self.style = {}              # dominio -> [(selector, declaraciones)]
        self.proc = {}               # dominio -> [[base, ops]]
        self.js = {}                 # dominio -> [[nombre, args...]]
        self.js_unhide = {}          # dominio -> {texto}
        self.js_disable_all = set()  # dominios con #@#+js()

    def add(self, line: str) -> bool:
        if "#@#" in line or "#@?#" in line:
            sep = "#@?#" if "#@?#" in line else "#@#"
            doms, sel = _parse_cosmetic(line, sep)
            if sel.startswith("+js("):
                key = None if sel == "+js()" else _js_key(sel)
                for d in _split_domains(doms)[0] or ["*"]:
                    if key is None:
                        self.js_disable_all.add(d)
                    else:
                        self.js_unhide.setdefault(d, set()).add(key)
                return True
            inc, _exc = _split_domains(doms)
            if not inc:
                self.generic_unhide.add(sel)
            else:
                for d in inc:
                    self.unhide.setdefault(d, set()).add(sel)
            return True
        if "#?#" in line:
            doms, sel = _parse_cosmetic(line, "#?#")
            return self._add_hide(doms, sel, procedural=True)
        if "##" in line:
            doms, sel = _parse_cosmetic(line, "##")
            if sel.startswith("^"):
                return False  # filtrado HTML: no
            if sel.startswith("+js("):
                return self._add_js(doms, sel)
            return self._add_hide(doms, sel, procedural=False)
        return False

    def _add_js(self, doms, sel):
        inc, exc = _split_domains(doms)
        if not inc:
            return False  # scriptlets genéricos: no
        args = _parse_js_args(sel)
        if not args:
            return False
        for d in inc:
            self.js.setdefault(d, []).append(args)
        key = js_call_key(args)
        for d in exc:
            self.js_unhide.setdefault(d, set()).add(key)
        return True

    def _add_hide(self, doms, sel, procedural):
        sel = sel.strip()
        if not sel:
            return False
        inc, exc = _split_domains(doms)
        style = None
        remove = False
        if sel.endswith(":remove()"):
            sel = sel[: -len(":remove()")]
            remove = True
        m = re.search(r":style\((.*)\)$", sel)
        if m:
            style = m.group(1)
            sel = sel[: m.start()]
            if "url(" in style.lower() or "expression" in style.lower():
                return False
        sel = sel.replace(":-abp-has(", ":has(")
        proc = None
        if any(op in sel for op in _PROC_OPS):
            proc = _split_procedural(sel)
            if proc is None:
                return False
        elif procedural and "-abp-" in sel:
            return False
        _ = remove  # :remove() se oculta (display:none)
        if not inc:
            if proc is not None or style is not None:
                return False  # genéricos procedimentales/estilo: no
            self.generic.append(sel)
            for d in exc:
                self.unhide.setdefault(d, set()).add(sel)
            return True
        for d in inc:
            if proc is not None:
                self.proc.setdefault(d, []).append(list(proc))
            elif style is not None:
                self.style.setdefault(d, []).append((sel, style))
            else:
                self.hide.setdefault(d, []).append(sel)
        for d in exc:
            self.unhide.setdefault(d, set()).add(sel)
        return True


def _split_domains(doms: str):
    inc, exc = [], []
    for d in doms.split(","):
        d = d.strip().lower()
        if not d:
            continue
        if d.startswith("~"):
            exc.append(d[1:])
        else:
            inc.append(d)
    return inc, exc


def _normalize_js(sel: str) -> str:
    return re.sub(r"\s*,\s*", ",", sel.strip())


def js_call_key(args) -> str:
    """Clave de una llamada a scriptlet ya canónica (la misma que calcula el JS)."""
    return _normalize_js("+js(" + ",".join(args) + ")")


def _js_key(sel: str) -> str:
    args = _parse_js_args(sel)
    return js_call_key(args) if args else _normalize_js(sel)


SCRIPTLET_ALIASES = {
    "aopr": "abort-on-property-read", "abort-on-property-read.js": "abort-on-property-read",
    "aopw": "abort-on-property-write", "abort-on-property-write.js": "abort-on-property-write",
    "acs": "abort-current-script", "acis": "abort-current-script",
    "abort-current-inline-script": "abort-current-script",
    "set": "set-constant", "set-constant.js": "set-constant",
    "nostif": "no-setTimeout-if", "prevent-setTimeout": "no-setTimeout-if",
    "setTimeout-defuser": "no-setTimeout-if",
    "nosiif": "no-setInterval-if", "prevent-setInterval": "no-setInterval-if",
    "setInterval-defuser": "no-setInterval-if",
    "aeld": "prevent-addEventListener", "addEventListener-defuser": "prevent-addEventListener",
    "ra": "remove-attr", "remove-attr.js": "remove-attr",
    "rc": "remove-class", "remove-class.js": "remove-class",
    "no-fetch-if": "prevent-fetch", "no-xhr-if": "prevent-xhr",
    "noeval-if": "noeval-if", "prevent-eval-if": "noeval-if",
    "nowoif": "no-window-open-if", "window.open-defuser": "no-window-open-if",
    "prevent-window-open": "no-window-open-if",
    "nano-stb": "nano-setTimeout-booster", "nano-sib": "nano-setInterval-booster",
    "json-prune.js": "json-prune",
    "jpfr": "json-prune-fetch-response", "jpxr": "json-prune-xhr-response",
    "set-local-storage-item": "set-local-storage-item",
    "set-session-storage-item": "set-session-storage-item",
    "set-cookie": "set-cookie",
    "rmnt": "remove-node-text", "remove-node-text": "remove-node-text",
    "set-attr": "set-attr",
    "noeval": "noeval",
    "norafif": "no-requestAnimationFrame-if",
    "no-requestAnimationFrame-if": "no-requestAnimationFrame-if",
}
SUPPORTED_SCRIPTLETS = frozenset(SCRIPTLET_ALIASES.values()) | frozenset({
    "abort-on-property-read", "abort-on-property-write", "abort-current-script",
    "set-constant", "no-setTimeout-if", "no-setInterval-if", "prevent-addEventListener",
    "remove-attr", "remove-class", "prevent-fetch", "prevent-xhr", "json-prune",
})


def _parse_js_args(sel: str):
    inner = sel[len("+js("):]
    if not inner.endswith(")"):
        return None
    inner = inner[:-1]
    args, cur, i = [], [], 0
    while i < len(inner):
        c = inner[i]
        if c == "\\" and i + 1 < len(inner) and inner[i + 1] == ",":
            cur.append(",")
            i += 2
            continue
        if c == ",":
            args.append("".join(cur).strip())
            cur = []
            i += 1
            continue
        cur.append(c)
        i += 1
    args.append("".join(cur).strip())
    name = args[0]
    if name.endswith(".js") and name[:-3] in SUPPORTED_SCRIPTLETS:
        name = name[:-3]
    name = SCRIPTLET_ALIASES.get(name, name)
    if name not in SUPPORTED_SCRIPTLETS:
        return None
    # quitar comillas envolventes
    clean = []
    for a in args[1:]:
        if len(a) >= 2 and a[0] == a[-1] and a[0] in "'\"`":
            a = a[1:-1]
        clean.append(a)
    return [name] + clean


# --------------------------------------------------------------------------
# Motor
# --------------------------------------------------------------------------

class Engine:
    """Conjunto de reglas compilado; inmutable tras build()."""

    def __init__(self):
        self.block = _NetIndex()
        self.important = _NetIndex()
        self.exceptions = _NetIndex()
        self.page_exceptions = _NetIndex()
        self.cosmetic = Cosmetic()
        self.stats = {"network": 0, "cosmetic": 0, "scriptlets": 0, "ignored": 0}
        self._decision_cache = OrderedDict()
        self._page_cache = OrderedDict()

    # ---- construcción ----

    @classmethod
    def from_lines(cls, lines):
        eng = cls()
        block, important, exceptions, page_exc = [], [], [], []
        badfilters = set()
        cos = eng.cosmetic
        st = eng.stats
        for raw in lines:
            line = raw.strip()
            if not line or line[0] in "![" or line.startswith("# ") or line == "#":
                continue
            if "#" in line and ("##" in line or "#@#" in line or "#?#" in line or
                                "#@?#" in line or "#$#" in line or "#%#" in line or
                                "#@$#" in line or "#@%#" in line):
                if "#$#" in line or "#%#" in line or "#@$#" in line or "#@%#" in line:
                    st["ignored"] += 1
                    continue
                if cos.add(line):
                    if "+js(" in line:
                        st["scriptlets"] += 1
                    else:
                        st["cosmetic"] += 1
                else:
                    st["ignored"] += 1
                continue
            res = parse_network_filter(line)
            if res is None:
                st["ignored"] += 1
                continue
            if isinstance(res, tuple):
                badfilters.add(res[1])
                continue
            st["network"] += 1
            if res.exception:
                if res.page_flags:
                    page_exc.append(res)
                if res.types:
                    exceptions.append(res)
            elif res.important:
                important.append(res)
            else:
                block.append(res)
        if badfilters:
            def keep(f):
                return f.text not in badfilters
            block = [f for f in block if keep(f)]
            important = [f for f in important if keep(f)]
            exceptions = [f for f in exceptions if keep(f)]
            page_exc = [f for f in page_exc if keep(f)]
        # Histograma de tokens para elegir el más raro de cada filtro
        hist = {}
        for f in block + important + exceptions + page_exc:
            for t in f.toks:
                hist[t] = hist.get(t, 0) + 1
        eng.block.build(block, hist)
        eng.important.build(important, hist)
        eng.exceptions.build(exceptions, hist)
        eng.page_exceptions.build(page_exc, hist)
        # Genéricos: quitar duplicados y excepciones globales
        seen = set()
        gen = []
        for s in cos.generic:
            if s not in seen and s not in cos.generic_unhide:
                seen.add(s)
                gen.append(s)
        cos.generic = gen
        return eng

    # ---- red ----

    def page_flags(self, page_url: str, page_host: str) -> int:
        """Excepciones de página que aplican a page_url (PF_*)."""
        if not page_url:
            return 0
        cache = self._page_cache
        v = cache.get(page_url)
        if v is not None:
            return v
        flags = 0
        idx = self.page_exceptions
        if idx.count:
            r = Request(page_url, page_host, page_host, T_DOCUMENT | T_SUBDOCUMENT | T_ALL_REQUESTS)
            # Se miran todas las excepciones de página que coinciden
            for s in host_suffixes(r.host):
                for f in idx.by_host.get(s, ()):
                    if _options_match_page(f, r):
                        flags |= f.page_flags
            r.tokens = set(_TOKEN_RE.findall(r.url_l))
            for t in r.tokens:
                for f in idx.by_token.get(t, ()):
                    if _options_match_page(f, r) and _pattern_match(f, r):
                        flags |= f.page_flags
            for f in idx.fallback:
                if _options_match_page(f, r) and _pattern_match(f, r):
                    flags |= f.page_flags
        cache[page_url] = flags
        if len(cache) > 256:
            cache.popitem(last=False)
        return flags

    def match(self, url: str, host: str, src_host: str, rtype: int, method: str = "GET"):
        """('block'|'allow'|None, filtro) para una petición."""
        key = (url, src_host, rtype)
        cache = self._decision_cache
        hit = cache.get(key)
        if hit is not None:
            return hit
        r = Request(url, host, src_host, rtype, method)
        res = (None, None)
        f = _match_index(self.important, r)
        if f is not None:
            res = ("block", f)
        else:
            f = _match_index(self.block, r)
            if f is not None:
                e = _match_index(self.exceptions, r)
                res = ("allow", e) if e is not None else ("block", f)
        cache[key] = res
        if len(cache) > 2048:
            cache.popitem(last=False)
        return res

    # ---- cosmético ----

    def cosmetic_for(self, host: str, page_flags: int = 0) -> dict:
        """Configuración cosmética de una página (para scripts.site_script)."""
        cos = self.cosmetic
        keys = host_suffixes(host) + _entity_names(host)
        hide, unhide, style, proc, js = [], set(), [], [], []
        js_unhide = set()
        js_off = False
        for k in keys:
            hide.extend(cos.hide.get(k, ()))
            unhide |= cos.unhide.get(k, set())
            style.extend(cos.style.get(k, ()))
            proc.extend(cos.proc.get(k, ()))
            js.extend(cos.js.get(k, ()))
            js_unhide |= cos.js_unhide.get(k, set())
            if k in cos.js_disable_all:
                js_off = True
        if page_flags & (PF_ELEMHIDE | PF_SPECIFICHIDE):
            hide, style, proc = [], [], []
        hide = [s for s in dict.fromkeys(hide) if s not in unhide]
        if js_off:
            js = []
        elif js_unhide:
            js = [a for a in js if js_call_key(a) not in js_unhide]
        # quitar duplicados de scriptlets
        seen, js_u = set(), []
        for a in js:
            t = tuple(a)
            if t not in seen:
                seen.add(t)
                js_u.append(a)
        return {
            "host": host,
            "hide": hide,
            "unhide": sorted(unhide),
            "style": [[s, d] for s, d in style if s not in unhide],
            "proc": proc,
            "generic": not (page_flags & (PF_ELEMHIDE | PF_GENERICHIDE)),
            "js": js_u,
        }


def _options_match_page(f: NetFilter, r: Request) -> bool:
    """Como _options_match pero para excepciones de página (sin tipo de recurso)."""
    if f.dom_inc or f.dom_exc:
        if f.dom_exc and _domain_in(r.host, f.dom_exc):
            return False
        if f.dom_inc and not _domain_in(r.host, f.dom_inc):
            return False
    return True


# --------------------------------------------------------------------------
# Datos cosméticos para los scripts del perfil (repartidos en cubetas)
# --------------------------------------------------------------------------

N_BUCKETS = 64


def fnv1a(text: str) -> int:
    """Hash FNV-1a de 32 bits (el mismo que calcula scripts.py en JS)."""
    h = 0x811C9DC5
    for ch in text:
        h ^= ord(ch)
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h


def _bucketize(entries: dict, n: int):
    buckets = [dict() for _ in range(n)]
    for key, val in entries.items():
        buckets[fnv1a(key) % n][key] = val
    return buckets


def cosmetic_buckets(eng: "Engine", n: int = N_BUCKETS):
    """(cubetas de reglas de elementos, cubetas de scriptlets).

    Cada cubeta es un dict dominio -> datos:
    - elementos: {"h": ocultar, "u": excepciones, "s": [[sel, css]], "p": procedimentales, "f": PF_*}
    - scriptlets: {"c": llamadas, "x": excepciones normalizadas, "o": 1 si #@#+js()}
    Los dominios pueden ser entidades ("ejemplo.*").
    """
    cos = eng.cosmetic
    spec = {}

    def ent(d):
        return spec.setdefault(d, {})
    for d, v in cos.hide.items():
        ent(d)["h"] = list(dict.fromkeys(v))
    for d, v in cos.unhide.items():
        ent(d)["u"] = sorted(v)
    for d, v in cos.style.items():
        ent(d)["s"] = [[a, b] for a, b in v]
    for d, v in cos.proc.items():
        ent(d)["p"] = v
    # Excepciones de página ancladas a host (@@||sitio^$generichide...)
    for host, lst in eng.page_exceptions.by_host.items():
        fl = 0
        for f in lst:
            if not f.dom_inc:
                fl |= f.page_flags
        if fl:
            e = ent(host)
            e["f"] = e.get("f", 0) | fl
    js = {}
    for d, calls in cos.js.items():
        seen, out = set(), []
        for c in calls:
            t = tuple(c)
            if t not in seen:
                seen.add(t)
                out.append(c)
        js.setdefault(d, {})["c"] = out
    for d, v in cos.js_unhide.items():
        js.setdefault(d, {})["x"] = sorted(v)
    for d in cos.js_disable_all:
        js.setdefault(d, {})["o"] = 1
    return _bucketize(spec, n), _bucketize(js, n)
