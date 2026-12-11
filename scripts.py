"""
JavaScript que inyecta Katphi AdBlock.

- COSMETIC (ApplicationWorld, mundo aislado: la página no ve sus variables):
  oculta elementos con una hoja de estilo. El script del perfil aporta los
  selectores genéricos; el de la página, los del sitio (y sus excepciones).
  Los dos comparten window.__katphiAB del mundo aislado y el que llega
  después vuelve a componer la hoja.
- SCRIPTLETS (MainWorld): implementación de los scriptlets de uBlock Origin
  más usados por las listas (set-constant, json-prune, abort-*...).
  Todo vive dentro de una función: la página solo ve los envoltorios, que
  son Proxy de las funciones nativas (toString sigue diciendo [native code]).
- YOUTUBE (MainWorld): quita los anuncios de las respuestas del reproductor
  (adPlacements, adSlots, playerAds) antes de que el reproductor las lea y,
  si aun así empieza un anuncio, lo salta.
"""

import json

# --------------------------------------------------------------------------
# Ocultación cosmética
# --------------------------------------------------------------------------

_HOST_HELPERS = r"""
function kabFnv(s) {
    var h = 0x811c9dc5;
    for (var i = 0; i < s.length; i++) {
        h ^= s.charCodeAt(i);
        h = Math.imul(h, 0x01000193) >>> 0;
    }
    return h >>> 0;
}
function kabKeys(host) {
    var out = [], seen = {}, parts = host.split('.');
    function add(k) { if (k && !seen[k]) { seen[k] = 1; out.push(k); } }
    for (var i = 0; i < parts.length; i++) {
        var p = parts.slice(i);
        add(p.join('.'));
        if (p.length >= 2) { add(p.slice(0, -1).join('.') + '.*'); }
        if (p.length >= 3) { add(p.slice(0, -2).join('.') + '.*'); }
    }
    return out;
}
function kabAllowed(host, allow) {
    var parts = host.split('.');
    for (var i = 0; i < parts.length; i++) {
        if (allow.indexOf(parts.slice(i).join('.')) !== -1) { return true; }
    }
    return false;
}
function kabLookup(buckets, cache, host) {
    var keys = kabKeys(host), out = [];
    for (var i = 0; i < keys.length; i++) {
        var b = kabFnv(keys[i]) % buckets.length;
        if (!cache[b]) { try { cache[b] = JSON.parse(buckets[b]); } catch (e) { cache[b] = {}; } }
        var e = cache[b][keys[i]];
        if (e) { out.push(e); }
    }
    return out;
}
"""

_COSMETIC_RUNTIME = r"""
var K = window.__katphiAB;
if (!K) {
    K = window.__katphiAB = { generic: null, site: null, style: null, procTimer: 0 };
    K.css = function () {
        var out = [], site = K.site, un = null, i;
        if (site && site.unhide && site.unhide.length) { un = new Set(site.unhide); }
        if (K.generic && (!site || site.generic)) {
            for (i = 0; i < K.generic.length; i++) {
                if (!un || !un.has(K.generic[i])) { out.push(K.generic[i] + '{display:none!important}'); }
            }
        }
        if (site) {
            for (i = 0; i < site.hide.length; i++) { out.push(site.hide[i] + '{display:none!important}'); }
            for (i = 0; i < site.style.length; i++) { out.push(site.style[i][0] + '{' + site.style[i][1] + '}'); }
        }
        return out.join('\n');
    };
    K.attach = function () {
        var st = K.style, root = document.head || document.documentElement;
        if (!st || !root) { return; }
        if (st.parentNode !== root) {
            try { root.appendChild(st); } catch (e) {}
        }
    };
    K.apply = function () {
        if (!K.style) {
            K.style = document.createElement('style');
        }
        K.style.textContent = K.css();
        if (document.documentElement) {
            K.attach();
            K.watch();
        } else {
            var mo = new MutationObserver(function () {
                if (document.documentElement) { mo.disconnect(); K.attach(); K.watch(); }
            });
            mo.observe(document, { childList: true });
        }
        K.runProc();
    };
    K.watching = false;
    K.watch = function () {
        if (K.watching) { return; }
        K.watching = true;
        // Si la página quita la hoja de estilo, se vuelve a poner
        var mo = new MutationObserver(function () {
            if (K.style && !K.style.isConnected) { K.attach(); }
            if (K.site && K.site.proc && K.site.proc.length) { K.scheduleProc(); }
        });
        mo.observe(document.documentElement, { childList: true, subtree: true });
        document.addEventListener('DOMContentLoaded', function () { K.attach(); K.runProc(); });
    };
    K.textRx = function (arg) {
        var m = /^\/(.*)\/([imsu]*)$/.exec(arg);
        if (m) { try { return new RegExp(m[1], m[2]); } catch (e) { return null; } }
        return { test: function (s) { return s.indexOf(arg) !== -1; } };
    };
    K.runProc = function () {
        var site = K.site;
        if (!site || !site.proc || !site.proc.length || !document.documentElement) { return; }
        for (var i = 0; i < site.proc.length; i++) {
            var base = site.proc[i][0], ops = site.proc[i][1], els;
            try { els = Array.prototype.slice.call(document.querySelectorAll(base)); } catch (e) { continue; }
            for (var j = 0; j < ops.length && els.length; j++) {
                var op = ops[j][0], arg = ops[j][1], next = [];
                if (op === 'has-text') {
                    var rx = K.textRx(arg);
                    if (!rx) { els = []; break; }
                    for (var a = 0; a < els.length; a++) { if (rx.test(els[a].textContent || '')) { next.push(els[a]); } }
                } else if (op === 'upward') {
                    var n = parseInt(arg, 10);
                    for (var b = 0; b < els.length; b++) {
                        var p = els[b];
                        if (!isNaN(n) && String(n) === arg.trim()) {
                            for (var c = 0; c < n && p; c++) { p = p.parentElement; }
                        } else {
                            try { p = p.parentElement ? p.parentElement.closest(arg) : null; } catch (e) { p = null; }
                        }
                        if (p && p !== document.documentElement && p !== document.body) { next.push(p); }
                    }
                }
                els = next;
            }
            for (var d = 0; d < els.length; d++) {
                try { els[d].style.setProperty('display', 'none', 'important'); } catch (e) {}
            }
        }
    };
    K.scheduleProc = function () {
        if (K.procTimer) { return; }
        K.procTimer = setTimeout(function () { K.procTimer = 0; K.runProc(); }, 250);
    };
}
"""


def _buckets_js(buckets) -> str:
    """Array JS de cadenas JSON (una por cubeta): solo se descodifica la que toca."""
    return "[" + ",".join(json.dumps(json.dumps(b, ensure_ascii=False, separators=(",", ":")),
                                     ensure_ascii=False) for b in buckets) + "]"


def generic_script(selectors, allow) -> str:
    """Script del perfil (todas las páginas y marcos): selectores genéricos."""
    return ("(function(){'use strict';" + _COMMENT_STRIP(_HOST_HELPERS) +
            "var host=location.hostname;if(!host||kabAllowed(host," + json.dumps(list(allow)) + ")){return;}" +
            _COMMENT_STRIP(_COSMETIC_RUNTIME) +
            "K.generic=" + json.dumps(list(selectors), ensure_ascii=False) + ";K.apply();})();")


def specific_script(buckets, allow) -> str:
    """Script del perfil (marco principal): reglas de elementos del sitio.

    Las reglas de todos los dominios viajan repartidas en cubetas por hash; la
    página solo descodifica las de su hostname (y sus dominios padre).
    """
    return ("(function(){'use strict';" + _COMMENT_STRIP(_HOST_HELPERS) +
            "var host=location.hostname;if(!host||kabAllowed(host," + json.dumps(list(allow)) + ")){return;}"
            "var B=" + _buckets_js(buckets) + ";"
            "var ents=kabLookup(B,{},host);if(!ents.length){return;}"
            "var site={host:host,hide:[],unhide:[],style:[],proc:[],generic:true},fl=0,i,j;"
            "for(i=0;i<ents.length;i++){var e=ents[i];"
            "if(e.h){site.hide=site.hide.concat(e.h);}if(e.u){site.unhide=site.unhide.concat(e.u);}"
            "if(e.s){site.style=site.style.concat(e.s);}if(e.p){site.proc=site.proc.concat(e.p);}"
            "if(e.f){fl|=e.f;}}"
            "if(fl&1){return;}"            # PF_DOCUMENT
            "if(fl&(2|8)){site.hide=[];site.style=[];site.proc=[];}"  # ELEMHIDE / SPECIFICHIDE
            "if(fl&(2|4)){site.generic=false;}"                        # ELEMHIDE / GENERICHIDE
            "if(site.unhide.length){var un=new Set(site.unhide);"
            "site.hide=site.hide.filter(function(x){return !un.has(x);});"
            "site.style=site.style.filter(function(x){return !un.has(x[0]);});}" +
            _COMMENT_STRIP(_COSMETIC_RUNTIME) +
            "K.site=site;K.apply();})();")


def _COMMENT_STRIP(js: str) -> str:
    return "\n".join(line for line in js.splitlines() if not line.strip().startswith("//"))


# --------------------------------------------------------------------------
# Scriptlets (compatibles con los de uBlock Origin que usan las listas)
# --------------------------------------------------------------------------

_SCRIPTLETS_LIB = r"""
var S = {};
var nativeToString = Function.prototype.toString;
function esc(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }
function rx(s) {
    if (s === undefined || s === null || s === '' || s === '*') { return /^/; }
    var m = /^\/(.+)\/([gimsu]*)$/.exec(s);
    if (m) { try { return new RegExp(m[1], m[2]); } catch (e) { return /(?!)/; } }
    return new RegExp(esc(s));
}
function needle(s) {
    var neg = false;
    if (typeof s === 'string' && s.charAt(0) === '!') { neg = true; s = s.slice(1); }
    var r = rx(s);
    return function (t) { return r.test(String(t)) !== neg; };
}
function val(v) {
    switch (v) {
        case 'undefined': return { v: undefined };
        case 'false': return { v: false };
        case 'true': return { v: true };
        case 'null': return { v: null };
        case "''": case '""': case '': return { v: '' };
        case 'noopFunc': return { v: function () {} };
        case 'trueFunc': return { v: function () { return true; } };
        case 'falseFunc': return { v: function () { return false; } };
        case 'throwFunc': return { v: function () { throw new Error(); } };
        case 'noopCallbackFunc': return { v: function () { return function () {}; } };
        case 'emptyArr': case '[]': return { v: [] };
        case 'emptyObj': case '{}': return { v: {} };
        case 'emptyStr': return { v: '' };
        case 'yes': case 'no': case 'on': case 'off': case 'ok': case 'accept': case 'reject': return { v: v };
        case 'NaN': return { v: NaN };
        case 'Infinity': return { v: Infinity };
        case '-1': return { v: -1 };
    }
    if (/^-?\d+(\.\d+)?$/.test(v)) { var n = parseFloat(v); if (Math.abs(n) <= 0x7FFF) { return { v: n }; } }
    return null;
}
function proxyFn(owner, name, handler) {
    var orig = owner[name];
    if (typeof orig !== 'function') { return; }
    try { owner[name] = new Proxy(orig, { apply: function (t, th, a) { return handler(t, th, a); } }); } catch (e) {}
}
var MAGIC = String.fromCharCode(Date.now() % 26 + 97) + Math.floor(Math.random() * 982451653 + 982451653).toString(36);
window.addEventListener('error', function (e) {
    if (e && typeof e.message === 'string' && e.message.indexOf(MAGIC) !== -1) { e.preventDefault(); }
}, true);
function trapChain(owner, chain, makeDesc) {
    var i = chain.indexOf('.');
    var prop = i < 0 ? chain : chain.slice(0, i), rest = i < 0 ? '' : chain.slice(i + 1);
    if (!rest) {
        var d = makeDesc(owner, prop);
        if (d) { try { Object.defineProperty(owner, prop, d); } catch (e) {} }
        return;
    }
    var cur = owner[prop];
    if (cur instanceof Object) { trapChain(cur, rest, makeDesc); return; }
    var od = Object.getOwnPropertyDescriptor(owner, prop);
    if (od && od.configurable === false) { return; }
    try {
        Object.defineProperty(owner, prop, {
            configurable: true, enumerable: true,
            get: function () { return cur; },
            set: function (v) { cur = v; if (v instanceof Object) { trapChain(v, rest, makeDesc); } }
        });
    } catch (e) {}
}
function onReady(fn) {
    if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', fn, { once: true }); } else { fn(); }
}
function observe(fn, ms) {
    fn();
    onReady(fn);
    var mo = new MutationObserver(function () { fn(); });
    var start = function () { if (document.documentElement) { mo.observe(document.documentElement, { childList: true, subtree: true, attributes: true }); } };
    if (document.documentElement) { start(); } else { onReady(start); }
    setTimeout(function () { mo.disconnect(); }, ms || 20000);
}

S['set-constant'] = function (chain, raw) {
    var p = val(raw);
    if (!chain || !p) { return; }
    trapChain(window, chain, function () {
        return { configurable: true, enumerable: true, get: function () { return p.v; }, set: function () {} };
    });
};
S['abort-on-property-read'] = function (chain) {
    if (!chain) { return; }
    trapChain(window, chain, function () {
        return { configurable: true, get: function () { throw new ReferenceError(MAGIC); }, set: function () {} };
    });
};
S['abort-on-property-write'] = function (chain) {
    if (!chain) { return; }
    trapChain(window, chain, function (owner, prop) {
        var v = owner[prop];
        return { configurable: true, get: function () { return v; }, set: function () { throw new ReferenceError(MAGIC); } };
    });
};
S['abort-current-script'] = function (chain, need) {
    if (!chain) { return; }
    var r = need ? rx(need) : null;
    var me = document.currentScript;
    function check() {
        var s = document.currentScript;
        if (!(s instanceof HTMLScriptElement) || s === me) { return; }
        if (r) {
            var t = s.src ? '' : (s.textContent || '');
            if (!r.test(t)) { return; }
        }
        throw new ReferenceError(MAGIC);
    }
    trapChain(window, chain, function (owner, prop) {
        var od = Object.getOwnPropertyDescriptor(owner, prop);
        var v = owner[prop];
        if (od && od.get) {
            var g = od.get, st = od.set;
            return { configurable: true, get: function () { check(); return g.call(this); },
                     set: function (x) { check(); if (st) { st.call(this, x); } } };
        }
        return { configurable: true, get: function () { check(); return v; }, set: function (x) { check(); v = x; } };
    });
};
function timerDefuser(name) {
    return function (need, delay) {
        var n = needle(need || '');
        var dneg = false, d = null;
        if (delay) { if (delay.charAt(0) === '!') { dneg = true; delay = delay.slice(1); } d = parseInt(delay, 10); }
        proxyFn(window, name, function (t, th, a) {
            var src = typeof a[0] === 'function' ? nativeToString.call(a[0]) : String(a[0]);
            var okD = d === null || isNaN(d) || ((Number(a[1]) === d) !== dneg);
            if (n(src) && okD) { return 0; }
            return Reflect.apply(t, th, a);
        });
    };
}
S['no-setTimeout-if'] = timerDefuser('setTimeout');
S['no-setInterval-if'] = timerDefuser('setInterval');
S['no-requestAnimationFrame-if'] = function (need) {
    var n = needle(need || '');
    proxyFn(window, 'requestAnimationFrame', function (t, th, a) {
        var src = typeof a[0] === 'function' ? nativeToString.call(a[0]) : String(a[0]);
        if (n(src)) { return 0; }
        return Reflect.apply(t, th, a);
    });
};
function booster(name) {
    return function (need, delay, boost) {
        var n = needle(need || '');
        var d = delay ? parseInt(delay, 10) : 1000;
        if (delay === '*') { d = null; }
        var f = parseFloat(boost || '0.05');
        if (isNaN(f) || !isFinite(f)) { f = 0.05; }
        f = Math.min(Math.max(f, 0.001), 50);
        proxyFn(window, name, function (t, th, a) {
            var src = typeof a[0] === 'function' ? nativeToString.call(a[0]) : String(a[0]);
            if (n(src) && (d === null || Number(a[1]) === d)) { a = Array.prototype.slice.call(a); a[1] = (Number(a[1]) || 0) * f; }
            return Reflect.apply(t, th, a);
        });
    };
}
S['nano-setTimeout-booster'] = booster('setTimeout');
S['nano-setInterval-booster'] = booster('setInterval');
S['prevent-addEventListener'] = function (type, need) {
    var tn = needle(type || ''), hn = needle(need || '');
    proxyFn(EventTarget.prototype, 'addEventListener', function (t, th, a) {
        var h = a[1], src = '';
        try { src = typeof h === 'function' ? nativeToString.call(h) : (h && h.handleEvent ? String(h.handleEvent) : String(h)); } catch (e) {}
        if (tn(String(a[0])) && hn(src)) { return; }
        return Reflect.apply(t, th, a);
    });
};
S['remove-attr'] = function (attrs, sel) {
    if (!attrs) { return; }
    var list = attrs.split(/\s*\|\s*/);
    if (!sel) { sel = list.map(function (a) { return '[' + a + ']'; }).join(','); }
    observe(function () {
        var els; try { els = document.querySelectorAll(sel); } catch (e) { return; }
        for (var i = 0; i < els.length; i++) { for (var j = 0; j < list.length; j++) { els[i].removeAttribute(list[j]); } }
    });
};
S['remove-class'] = function (cls, sel) {
    if (!cls) { return; }
    var list = cls.split(/\s*\|\s*/);
    if (!sel) { sel = list.map(function (c) { return '.' + c; }).join(','); }
    observe(function () {
        var els; try { els = document.querySelectorAll(sel); } catch (e) { return; }
        for (var i = 0; i < els.length; i++) { for (var j = 0; j < list.length; j++) { els[i].classList.remove(list[j]); } }
    });
};
S['set-attr'] = function (sel, attr, value) {
    if (!sel || !attr) { return; }
    value = value || '';
    if (!/^(?:|true|false|-?\d+|\[[\w-]+\])$/.test(value)) { return; }
    observe(function () {
        var els; try { els = document.querySelectorAll(sel); } catch (e) { return; }
        for (var i = 0; i < els.length; i++) {
            var v = value.charAt(0) === '[' ? els[i].getAttribute(value.slice(1, -1)) : value;
            if (v !== null && els[i].getAttribute(attr) !== v) { els[i].setAttribute(attr, v); }
        }
    });
};
S['remove-node-text'] = function (node, need) {
    if (!node) { return; }
    var nn = needle(node), tn = needle(need || '');
    var mo = new MutationObserver(function (muts) {
        for (var i = 0; i < muts.length; i++) {
            var added = muts[i].addedNodes;
            for (var j = 0; j < added.length; j++) {
                var x = added[j];
                if (nn(x.nodeName.toLowerCase()) && tn(x.textContent || '')) { x.textContent = ''; }
            }
        }
    });
    mo.observe(document, { childList: true, subtree: true });
    onReady(function () { setTimeout(function () { mo.disconnect(); }, 5000); });
};
function matchProps(spec, details) {
    if (!spec || spec === '*') { return true; }
    var parts = spec.split(/\s+/);
    for (var i = 0; i < parts.length; i++) {
        var p = parts[i], k = 'url', v = p, c = p.indexOf(':');
        if (c > 0 && /^[a-z]+$/i.test(p.slice(0, c))) { k = p.slice(0, c); v = p.slice(c + 1); }
        if (!needle(v)(details[k] === undefined ? '' : details[k])) { return false; }
    }
    return true;
}
function fakeBody(kind) {
    if (kind === 'emptyObj') { return '{}'; }
    if (kind === 'emptyArr') { return '[]'; }
    return '';
}
S['prevent-fetch'] = function (spec, body) {
    if (spec === undefined || spec === '') { return; }
    proxyFn(window, 'fetch', function (t, th, a) {
        var d = { url: '', method: 'GET' };
        try {
            if (a[0] instanceof Request) { d.url = a[0].url; d.method = a[0].method; } else { d.url = String(a[0]); }
            if (a[1] && a[1].method) { d.method = String(a[1].method); }
        } catch (e) {}
        if (matchProps(spec, d)) {
            return Promise.resolve(new Response(fakeBody(body), { status: 200, statusText: 'OK' }));
        }
        return Reflect.apply(t, th, a);
    });
};
S['prevent-xhr'] = function (spec, body) {
    if (spec === undefined || spec === '') { return; }
    var X = XMLHttpRequest.prototype, store = new WeakMap();
    proxyFn(X, 'open', function (t, th, a) {
        store.set(th, { method: String(a[0] || 'GET'), url: String(a[1] || '') });
        return Reflect.apply(t, th, a);
    });
    proxyFn(X, 'send', function (t, th, a) {
        var d = store.get(th);
        if (!d || !matchProps(spec, d)) { return Reflect.apply(t, th, a); }
        var txt = fakeBody(body);
        try {
            Object.defineProperties(th, {
                readyState: { value: 4 }, status: { value: 200 }, statusText: { value: 'OK' },
                response: { value: txt }, responseText: { value: txt }, responseURL: { value: d.url }
            });
        } catch (e) {}
        setTimeout(function () {
            ['readystatechange', 'load', 'loadend'].forEach(function (ev) {
                try { th.dispatchEvent(new Event(ev)); } catch (e) {}
            });
        }, 1);
    });
};
function pruner(rawPrune, rawNeed) {
    var prune = rawPrune ? rawPrune.split(/\s+/).filter(Boolean) : [];
    var need = rawNeed ? rawNeed.split(/\s+/).filter(Boolean) : [];
    function walk(obj, path, del) {
        if (!(obj instanceof Object)) { return false; }
        var i = path.indexOf('.');
        var k = i < 0 ? path : path.slice(0, i), rest = i < 0 ? '' : path.slice(i + 1);
        var keys = (k === '[]' || k === '*') ? Object.keys(obj) : (k in obj ? [k] : []);
        var found = false;
        for (var j = 0; j < keys.length; j++) {
            if (!rest) {
                found = true;
                if (del) { try { delete obj[keys[j]]; } catch (e) {} }
            } else if (walk(obj[keys[j]], rest, del)) {
                found = true;
            }
        }
        return found;
    }
    return function (obj) {
        if (!(obj instanceof Object) || !prune.length) { return obj; }
        for (var i = 0; i < need.length; i++) { if (!walk(obj, need[i], false)) { return obj; } }
        for (var j = 0; j < prune.length; j++) { walk(obj, prune[j], true); }
        return obj;
    };
}
S['json-prune'] = function (rawPrune, rawNeed) {
    var p = pruner(rawPrune, rawNeed);
    proxyFn(JSON, 'parse', function (t, th, a) { return p(Reflect.apply(t, th, a)); });
    proxyFn(Response.prototype, 'json', function (t, th, a) { return Reflect.apply(t, th, a).then(function (o) { return p(o); }); });
};
S['json-prune-fetch-response'] = function (rawPrune, rawNeed, k1, v1) {
    var p = pruner(rawPrune, rawNeed);
    var spec = k1 === 'propsToMatch' ? v1 : '';
    proxyFn(window, 'fetch', function (t, th, a) {
        var url = '';
        try { url = a[0] instanceof Request ? a[0].url : String(a[0]); } catch (e) {}
        var res = Reflect.apply(t, th, a);
        if (spec && !matchProps(spec, { url: url, method: 'GET' })) { return res; }
        return res.then(function (r) {
            return r.clone().json().then(function (o) {
                var s = JSON.stringify(p(o));
                return new Response(s, { status: r.status, statusText: r.statusText, headers: r.headers });
            }).catch(function () { return r; });
        });
    });
};
S['json-prune-xhr-response'] = function (rawPrune, rawNeed, k1, v1) {
    var p = pruner(rawPrune, rawNeed);
    var spec = k1 === 'propsToMatch' ? v1 : '';
    var X = XMLHttpRequest.prototype, urls = new WeakMap();
    proxyFn(X, 'open', function (t, th, a) { urls.set(th, String(a[1] || '')); return Reflect.apply(t, th, a); });
    ['response', 'responseText'].forEach(function (prop) {
        var d = Object.getOwnPropertyDescriptor(X, prop);
        if (!d || !d.get) { return; }
        var g = d.get;
        Object.defineProperty(X, prop, { configurable: true, enumerable: true, get: function () {
            var v = g.call(this);
            if (this.readyState !== 4 || (spec && !matchProps(spec, { url: urls.get(this) || '' }))) { return v; }
            try {
                if (typeof v === 'string') { return JSON.stringify(p(JSON.parse(v))); }
                if (v instanceof Object) { return p(v); }
            } catch (e) {}
            return v;
        } });
    });
};
S['noeval-if'] = function (need) {
    var n = needle(need || '');
    proxyFn(window, 'eval', function (t, th, a) { if (n(String(a[0]))) { return; } return Reflect.apply(t, th, a); });
};
S['noeval'] = function () { proxyFn(window, 'eval', function () { return undefined; }); };
S['no-window-open-if'] = function (need) {
    var n = needle(need || '');
    proxyFn(window, 'open', function (t, th, a) {
        if (n(String(a[0] || ''))) {
            return new Proxy(window, { get: function (o, k) { return k === 'closed' ? false : (typeof o[k] === 'function' ? function () {} : undefined); }, set: function () { return true; } });
        }
        return Reflect.apply(t, th, a);
    });
};
function storageSetter(kind) {
    return function (key, value) {
        if (!key) { return; }
        var st; try { st = window[kind]; } catch (e) { return; }
        if (value === '$remove$') { try { st.removeItem(key); } catch (e) {} return; }
        var p = val(value);
        if (!p) { return; }
        var v = p.v;
        if (v === undefined) { try { st.removeItem(key); } catch (e) {} return; }
        if (v instanceof Object && typeof v !== 'function') { v = JSON.stringify(v); }
        try { st.setItem(key, String(v)); } catch (e) {}
    };
}
S['set-local-storage-item'] = storageSetter('localStorage');
S['set-session-storage-item'] = storageSetter('sessionStorage');
S['set-cookie'] = function (name, value, path) {
    if (!name) { return; }
    var p = val(value);
    if (!p || p.v instanceof Object) { return; }
    var v = p.v === undefined ? '' : String(p.v);
    try { document.cookie = encodeURIComponent(name) + '=' + encodeURIComponent(v) + '; path=' + (path === 'none' ? '' : (path || '/')); } catch (e) {}
};
"""


def scriptlets_script(buckets, allow) -> str:
    """Script del perfil (MainWorld, todos los marcos): scriptlets del sitio y YouTube."""
    return ("(function(){'use strict';" + _COMMENT_STRIP(_HOST_HELPERS) +
            "var host=location.hostname;if(!host||kabAllowed(host," + json.dumps(list(allow)) + ")){return;}"
            "var B=" + _buckets_js(buckets) + ";"
            "var ents=kabLookup(B,{},host),C=[],X=new Set(),off=false,i,j,seen=new Set();"
            "for(i=0;i<ents.length;i++){var e=ents[i];if(e.o){off=true;}"
            "if(e.x){for(j=0;j<e.x.length;j++){X.add(e.x[j]);}}"
            "if(e.c){for(j=0;j<e.c.length;j++){var k=JSON.stringify(e.c[j]);if(!seen.has(k)){seen.add(k);C.push(e.c[j]);}}}}"
            "if(off){C=[];}"
            "var ytPrune=false;"
            "if(C.length){" + _COMMENT_STRIP(_SCRIPTLETS_LIB) +
            "for(i=0;i<C.length;i++){var c=C[i];"
            "if(X.size&&X.has(('+js('+c.join(',')+')').replace(/\\s*,\\s*/g,','))){continue;}"
            "if(c[0]==='json-prune-fetch-response'||c[0]==='json-prune-xhr-response'){ytPrune=true;}"
            "try{if(S[c[0]]){S[c[0]].apply(null,c.slice(1));}}catch(e){}}}"
            "if(/(^|\\.)(youtube\\.com|youtube-nocookie\\.com)$/.test(host)){" +
            "var LISTS_PRUNE=ytPrune;" + YOUTUBE_BODY + "}"
            "})();")


# --------------------------------------------------------------------------
# YouTube
# --------------------------------------------------------------------------

YOUTUBE_HOSTS = ("youtube.com", "youtube-nocookie.com")

YOUTUBE_JS = r"""
(function () {
    'use strict';
    if (window.__katphiYT) { return; }
    var LISTS_PRUNE = __LISTS_PRUNE__;
    Object.defineProperty(window, '__katphiYT', { value: true });
    var AD_KEYS = ['adPlacements', 'adSlots', 'playerAds', 'adBreakHeartbeatParams'];
    function prune(o) {
        if (!o || typeof o !== 'object') { return o; }
        var targets = [o];
        if (o.playerResponse && typeof o.playerResponse === 'object') { targets.push(o.playerResponse); }
        if (Array.isArray(o)) {
            for (var i = 0; i < o.length; i++) {
                if (o[i] && o[i].playerResponse) { targets.push(o[i].playerResponse); }
            }
        }
        for (var t = 0; t < targets.length; t++) {
            for (var k = 0; k < AD_KEYS.length; k++) {
                if (AD_KEYS[k] in targets[t]) { try { delete targets[t][AD_KEYS[k]]; } catch (e) {} }
            }
        }
        return o;
    }
    // Respuesta del reproductor incrustada en el HTML de /watch
    ['ytInitialPlayerResponse', 'playerResponse'].forEach(function (name) {
        var v = prune(window[name]);
        try {
            Object.defineProperty(window, name, {
                configurable: true, enumerable: true,
                get: function () { return v; },
                set: function (x) { v = prune(x); }
            });
        } catch (e) {}
    });
    // JSON.parse (la app parsea así muchas respuestas)
    var jp = JSON.parse;
    JSON.parse = new Proxy(jp, { apply: function (t, th, a) {
        var r = Reflect.apply(t, th, a);
        if (r && typeof r === 'object' && typeof a[0] === 'string' && a[0].indexOf('"ad') !== -1) { prune(r); }
        return r;
    } });
    // Si las listas ya reescriben las respuestas (json-prune-fetch-response),
    // hacerlo dos veces retrasa el arranque del vídeo: solo queda el resto
    if (LISTS_PRUNE) { setInterval(tick, 250); return; }
    // Respuestas de /youtubei/v1/player|next por fetch: se reescribe el texto
    var AD_URL = /\/youtubei\/v1\/(?:player|next|reel|get_watch)|\/get_watch\?|\/watch\?.*pbj=/;
    var RX_TXT = /"(adPlacements|adSlots|playerAds|adBreakHeartbeatParams)"/g;
    function scrub(txt) { return typeof txt === 'string' ? txt.replace(RX_TXT, '"no_$1"') : txt; }
    var ofetch = window.fetch;
    window.fetch = new Proxy(ofetch, { apply: function (t, th, a) {
        var url = '';
        try { url = a[0] instanceof Request ? a[0].url : String(a[0]); } catch (e) {}
        var p = Reflect.apply(t, th, a);
        if (!AD_URL.test(url)) { return p; }
        return p.then(function (r) {
            return r.clone().text().then(function (txt) {
                var out = scrub(txt);
                if (out === txt) { return r; }
                return new Response(out, { status: r.status, statusText: r.statusText, headers: r.headers });
            }).catch(function () { return r; });
        });
    } });
    // Y por XMLHttpRequest
    var X = XMLHttpRequest.prototype, urls = new WeakMap();
    var oopen = X.open;
    X.open = new Proxy(oopen, { apply: function (t, th, a) { urls.set(th, String(a[1] || '')); return Reflect.apply(t, th, a); } });
    ['responseText', 'response'].forEach(function (prop) {
        var d = Object.getOwnPropertyDescriptor(X, prop);
        if (!d || !d.get) { return; }
        var g = d.get;
        Object.defineProperty(X, prop, { configurable: true, enumerable: true, get: function () {
            var v = g.call(this);
            if (this.readyState === 4 && AD_URL.test(urls.get(this) || '')) {
                if (typeof v === 'string') { return scrub(v); }
                if (v && typeof v === 'object' && !(v instanceof ArrayBuffer) && !(v instanceof Blob)) { return prune(v); }
            }
            return v;
        } });
    });
    // Red de seguridad: si aun así arranca un anuncio, se salta
    var saved = null;
    function tick() {
        var player = document.querySelector('#movie_player, .html5-video-player');
        if (!player) { return; }
        var ad = player.classList.contains('ad-showing') || player.classList.contains('ad-interrupting');
        var video = player.querySelector('video');
        if (ad && video) {
            if (!saved) { saved = { muted: video.muted, rate: video.playbackRate }; }
            video.muted = true;
            try { if (video.playbackRate < 16) { video.playbackRate = 16; } } catch (e) {}
            if (isFinite(video.duration) && video.duration > 0 && video.currentTime < video.duration - 0.1) {
                try { video.currentTime = video.duration; } catch (e) {}
            }
            var skip = player.querySelector('.ytp-skip-ad-button, .ytp-ad-skip-button, .ytp-ad-skip-button-modern, .ytp-ad-skip-button-slot button');
            if (skip) { try { skip.click(); } catch (e) {} }
        } else if (!ad && saved && video) {
            try { video.muted = saved.muted; video.playbackRate = saved.rate || 1; } catch (e) {}
            saved = null;
        }
        // Aviso "los bloqueadores de anuncios no están permitidos"
        var enf = document.querySelector('ytd-enforcement-message-view-model');
        if (enf) {
            var dlg = enf.closest('tp-yt-paper-dialog, ytd-popup-container > *') || enf;
            try { dlg.remove(); } catch (e) {}
            var bd = document.querySelector('tp-yt-iron-overlay-backdrop');
            if (bd) { try { bd.remove(); } catch (e) {} }
            if (video && video.paused) { try { video.play(); } catch (e) {} }
        }
    }
    setInterval(tick, 250);
})();
"""


# Cuerpo para scriptlets_script: LISTS_PRUNE lo define el script que lo envuelve
YOUTUBE_BODY = YOUTUBE_JS.replace("    var LISTS_PRUNE = __LISTS_PRUNE__;\n", "")


def is_youtube(host: str) -> bool:
    host = (host or "").lower()
    return any(host == h or host.endswith("." + h) for h in YOUTUBE_HOSTS)
