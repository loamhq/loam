// Sandboxed live iframe shells for interactive agent cards:
//   - `/card-host.html`: thin same-origin relay with `frame-src 'self'` so the
//     inner card frame cannot even self-navigate (`location.href = …`) to an
//     outside origin. Never parses or renders agent HTML, CSS, or script.
//   - `/card-frame.html`: opaque-origin (`sandbox allow-scripts`) frame with
//     `default-src 'none'`, `connect-src 'none'`, `frame-src 'none'`,
//     `child-src 'none'`, `worker-src 'none'`, `form-action 'none'`,
//     `img-src data:`, `font-src data:`, and `script-src 'nonce-<random>'`
//     (no `'unsafe-inline'`, no `'unsafe-eval'`).
//
// Before any agent script runs inside `/card-frame.html`, the nonce'd bootstrap
// neuters WebRTC (`RTCPeerConnection` STUN UDP), direct network globals
// (`fetch`, `XMLHttpRequest`, `WebSocket`, `EventSource`, `sendBeacon`,
// `Worker`, `SharedWorker`, `window.open`), and grandchild iframe accessors,
// then exposes a frozen `window.loam` handle whose only way out is postMessage
// to the host page (which enforces declared `send=` hosts via the broker).

import crypto from 'node:crypto'
import { CARD_BASE_CSS } from '../public/card-doc.js'

const PERMISSIONS_POLICY =
  'accelerometer=(), autoplay=(), camera=(), clipboard-read=(), clipboard-write=(), ' +
  'display-capture=(), fullscreen=(), geolocation=(), gyroscope=(), magnetometer=(), ' +
  'microphone=(), midi=(), payment=(), usb=()'

export function cardFrameNonce() {
  return crypto.randomBytes(16).toString('base64')
}

export function cardHostHeaders(nonce) {
  return {
    'content-type': 'text/html; charset=utf-8',
    'cache-control': 'no-store',
    'referrer-policy': 'no-referrer',
    'x-content-type-options': 'nosniff',
    'permissions-policy': PERMISSIONS_POLICY,
    'content-security-policy':
      `default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-${nonce}'; ` +
      `frame-src 'self'; connect-src 'none'; img-src 'none'; font-src 'none'; ` +
      `object-src 'none'; media-src 'none'; worker-src 'none'; manifest-src 'none'; ` +
      `base-uri 'none'; form-action 'none'; frame-ancestors 'self'`,
  }
}

export function cardFrameCsp(nonce) {
  return (
    `sandbox allow-scripts allow-forms; default-src 'none'; style-src 'unsafe-inline'; ` +
    `script-src 'nonce-${nonce}'; img-src data:; font-src data:; ` +
    `connect-src 'none'; frame-src 'none'; child-src 'none'; worker-src 'none'; ` +
    `object-src 'none'; media-src 'none'; manifest-src 'none'; ` +
    `base-uri 'none'; form-action 'none'; frame-ancestors 'self'`
  )
}

export function cardFrameHeaders(nonce) {
  return {
    'content-type': 'text/html; charset=utf-8',
    'cache-control': 'no-store',
    'referrer-policy': 'no-referrer',
    'x-content-type-options': 'nosniff',
    'permissions-policy': PERMISSIONS_POLICY,
    'content-security-policy': cardFrameCsp(nonce),
  }
}

const HOST_RELAY_JS = `(() => {
  'use strict';
  const selfScript = document.currentScript;
  if (selfScript) {
    try { selfScript.removeAttribute('nonce'); } catch {}
    selfScript.remove();
  }
  const params = new URLSearchParams(location.hash.slice(1));
  const id = params.get('c') || '';
  const initMode = params.get('m') === 'dark' ? 'dark' : 'light';
  const child = document.createElement('iframe');
  function applyMode(mode) {
    const m = mode === 'dark' ? 'dark' : 'light';
    document.documentElement.style.colorScheme = m;
    child.style.colorScheme = m;
  }
  applyMode(initMode);
  child.setAttribute('sandbox', 'allow-scripts allow-forms');
  child.setAttribute('referrerpolicy', 'no-referrer');
  child.setAttribute('scrolling', 'no');
  child.title = 'Card';
  child.src = '/card-frame.html#c=' + encodeURIComponent(id) + '&m=' + initMode;
  document.body.appendChild(child);

  const parentOrigin = location.origin;
  window.addEventListener('message', (e) => {
    const data = e.data;
    if (!data || data.loamCard !== true || data.id !== id) return;
    if (e.source === window.parent && e.origin === parentOrigin) {
      if ((data.type === 'theme' || data.type === 'render') && (data.mode === 'light' || data.mode === 'dark')) {
        applyMode(data.mode);
      }
      try { child.contentWindow?.postMessage(data, '*'); } catch {}
    } else if (e.source === child.contentWindow) {
      try { window.parent.postMessage(data, parentOrigin); } catch {}
    }
  });
})();`

export function renderCardHost(nonce) {
  return [
    '<!doctype html>',
    '<html lang="en">',
    '<head>',
    '<meta charset="utf-8">',
    '<meta name="viewport" content="width=device-width, initial-scale=1">',
    '<meta name="color-scheme" content="light dark">',
    '<title>Card host</title>',
    '<style>html,body{margin:0;padding:0;width:100%;height:100%;overflow:hidden;background:transparent}iframe{display:block;width:100%;height:100%;border:0;background:transparent}</style>',
    '</head>',
    '<body>',
    `<script nonce="${nonce}">${HOST_RELAY_JS}</script>`,
    '</body>',
    '</html>',
  ].join('\n')
}

function buildFrameBootstrap(nonce) {
  // Pass the per-response nonce via JSON literal inside the removed closure so
  // agent scripts can execute without `'unsafe-inline'` or `'unsafe-eval'`,
  // and grandchild `srcdoc` frames inherit CSP without ever knowing the nonce.
  const quotedNonce = JSON.stringify(nonce)
  return `(() => {
  'use strict';
  const RUN_NONCE = ${quotedNonce};
  const selfScript = document.currentScript;
  if (selfScript) {
    try { selfScript.removeAttribute('nonce'); } catch {}
    selfScript.remove();
  }

  // Capture private postMessage channel before locking globals.
  const parentWin = window.parent;
  const postRaw = parentWin.postMessage.bind(parentWin);
  const addWinListener = window.addEventListener.bind(window);
  const params = new URLSearchParams(location.hash.slice(1));
  const frameId = params.get('c') || '';
  const initMode = params.get('m') === 'dark' ? 'dark' : 'light';
  document.documentElement.dataset.theme = initMode;
  document.documentElement.style.colorScheme = initMode;
  const channelKey = (crypto?.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2) + Date.now().toString(36));

  // Lock down direct network / WebRTC / worker / popup / child-frame vectors
  // BEFORE any agent code executes.
  function lockProp(obj, key, desc) {
    if (!obj) return;
    try {
      Object.defineProperty(obj, key, { configurable: false, ...desc });
    } catch {
      try { obj[key] = desc.value; } catch {}
    }
  }
  const blocked = (name) => function blockedByLoamCard() {
    throw new DOMException(name + ' is disabled inside Loam cards; use loam.send().', 'SecurityError');
  };
  const blockedAsync = (name) => function blockedByLoamCardAsync() {
    return Promise.reject(new DOMException(name + ' is disabled inside Loam cards; use loam.send().', 'SecurityError'));
  };
  for (const name of [
    'RTCPeerConnection', 'webkitRTCPeerConnection', 'mozRTCPeerConnection',
    'RTCDataChannel', 'RTCSessionDescription', 'RTCIceCandidate',
    'XMLHttpRequest', 'WebSocket', 'EventSource',
    'Worker', 'SharedWorker', 'WebTransport', 'BroadcastChannel',
  ]) {
    lockProp(window, name, { value: blocked(name), writable: false });
  }
  lockProp(window, 'fetch', { value: blockedAsync('fetch'), writable: false });
  lockProp(window, 'open', { value: () => null, writable: false });
  if (typeof navigator !== 'undefined') {
    lockProp(navigator, 'sendBeacon', { value: () => false, writable: false });
  }
  if (typeof HTMLIFrameElement !== 'undefined' && HTMLIFrameElement.prototype) {
    lockProp(HTMLIFrameElement.prototype, 'contentWindow', { get: () => null });
    lockProp(HTMLIFrameElement.prototype, 'contentDocument', { get: () => null });
  }
  // Block programmatic native form navigation while still letting JS submit
  // listeners run cleanly (CSP form-action 'none' also hard-blocks).
  if (typeof HTMLFormElement !== 'undefined' && HTMLFormElement.prototype) {
    lockProp(HTMLFormElement.prototype, 'submit', { value: blocked('form.submit'), writable: false });
  }
  const BANNED_CREATE = new Set(['iframe', 'frame', 'frameset', 'object', 'embed', 'applet', 'portal', 'base', 'meta', 'link']);
  const origCreateEl = Document.prototype.createElement;
  const origCreateElNS = Document.prototype.createElementNS;
  lockProp(Document.prototype, 'createElement', {
    value: function createElement(tag, opts) {
      if (BANNED_CREATE.has(String(tag || '').toLowerCase())) {
        throw new DOMException('<' + tag + '> is not allowed inside Loam cards.', 'SecurityError');
      }
      return origCreateEl.call(this, tag, opts);
    },
    writable: false,
  });
  lockProp(Document.prototype, 'createElementNS', {
    value: function createElementNS(ns, tag, opts) {
      if (BANNED_CREATE.has(String(tag || '').toLowerCase())) {
        throw new DOMException('<' + tag + '> is not allowed inside Loam cards.', 'SecurityError');
      }
      return origCreateElNS.call(this, ns, tag, opts);
    },
    writable: false,
  });

  const stage = document.getElementById('stage');
  const errEl = document.getElementById('loam-card-err');
  const tipEl = document.getElementById('loam-tip');
  const tokensStyle = document.getElementById('loam-tokens');
  const fontsStyle = document.getElementById('loam-fonts');
  const agentStyle = document.getElementById('loam-agent-css');

  let callSerial = 0;
  const pendingCalls = new Map();
  let cardHosts = Object.freeze([]);
  let cardTitle = '';
  let cardReadonly = false;
  let cardSettled = false;

  function send(payload) {
    postRaw({ loamCard: true, id: frameId, token: channelKey, ...payload }, '*');
  }

  function showError(msg) {
    const text = String(msg || '').trim();
    errEl.textContent = text;
    errEl.hidden = !text;
    scheduleMeasure();
  }

  function setBusy(busy) {
    document.documentElement.dataset.busy = busy ? '1' : '0';
  }

  function rpc(type, payload = {}, { settles = false, showOnErr = false } = {}) {
    if (cardReadonly || cardSettled) {
      return Promise.reject(new Error('This card is no longer waiting for an answer.'));
    }
    showError('');
    const callId = 'c' + (++callSerial);
    if (settles) setBusy(true);
    return new Promise((resolve, reject) => {
      pendingCalls.set(callId, {
        resolve: (res) => {
          if (settles) {
            cardSettled = true;
            setBusy(false);
          }
          resolve(res);
        },
        reject: (err) => {
          if (settles) setBusy(false);
          const e = err instanceof Error ? err : new Error(String(err || 'Action failed.'));
          if (showOnErr) showError(e.message);
          reject(e);
        },
      });
      send({ type, callId, ...payload });
    });
  }

  const loamApi = Object.freeze({
    reply(text) {
      const clean = String(text ?? '').trim();
      if (!clean) return Promise.reject(new Error('Reply text cannot be empty.'));
      return rpc('reply', { text: clean }, { settles: true });
    },
    submit(data, summary = '') {
      let cloned;
      try {
        cloned = data === undefined ? null : JSON.parse(JSON.stringify(data));
      } catch {
        return Promise.reject(new Error('Card data must be JSON-serialisable.'));
      }
      return rpc('submit', { data: cloned, summary: String(summary ?? '').trim() }, { settles: true });
    },
    saveKey(name, value, opts = {}) {
      const keyName = String(name ?? '').trim();
      if (!keyName) return Promise.reject(new Error('Key name is required.'));
      const o = opts && typeof opts === 'object' ? opts : {};
      const payload = {
        name: keyName,
        ...(value && typeof value === 'object' ? { values: value } : { value: String(value ?? '') }),
        ...(typeof o.label === 'string' && o.label.trim() ? { label: o.label.trim() } : {}),
        ...(typeof o.field === 'string' && o.field.trim() ? { field: o.field.trim() } : {}),
        ...(typeof o.plugin === 'string' && o.plugin.trim() ? { plugin: o.plugin.trim() } : {}),
        ...(typeof o.project === 'string' && o.project.trim() ? { project: o.project.trim() } : {}),
        ...(typeof o.summary === 'string' && o.summary.trim() ? { summary: o.summary.trim() } : {}),
        ...(typeof o.notify === 'boolean' ? { notify: o.notify } : {}),
      };
      return rpc('saveKey', payload, { settles: true });
    },
    send(url, opts = {}) {
      const target = String(url ?? '').trim();
      if (!target) return Promise.reject(new Error('Endpoint URL is required.'));
      const o = opts && typeof opts === 'object' ? opts : {};
      const method = String(o.method || (o.body !== undefined ? 'POST' : 'GET')).toUpperCase();
      const headers = {};
      if (o.headers && typeof o.headers === 'object') {
        for (const [k, v] of Object.entries(o.headers)) {
          if (typeof k === 'string' && k.trim()) headers[k.trim()] = String(v ?? '');
        }
      }
      let body;
      let jsonBody = false;
      if (o.body !== undefined && o.body !== null) {
        if (typeof o.body === 'string') {
          body = o.body;
        } else {
          try {
            body = JSON.stringify(o.body);
            jsonBody = true;
          } catch {
            return Promise.reject(new Error('Request body must be a string or JSON-serialisable.'));
          }
        }
      }
      const hasSummary = typeof o.summary === 'string' && o.summary.trim().length > 0;
      const settles = Boolean(o.done || hasSummary);
      return rpc('send', {
        url: target,
        method,
        headers,
        ...(body !== undefined ? { body, jsonBody } : {}),
        ...(hasSummary ? { summary: o.summary.trim() } : {}),
        ...(typeof o.reply === 'boolean' ? { reply: o.reply } : {}),
        ...(o.done ? { done: true } : {}),
      }, { settles });
    },
    done(summary = '') {
      return rpc('done', { summary: String(summary ?? '').trim() }, { settles: true });
    },
    close() {
      send({ type: 'close' });
    },
    resize() {
      scheduleMeasure();
    },
    error(message) {
      showError(message);
    },
    get hosts() { return cardHosts; },
    get title() { return cardTitle; },
    get readonly() { return cardReadonly || cardSettled; },
  });
  lockProp(window, 'loam', { value: loamApi, writable: false });

  const BANNED_TAGS = new Set([
    'iframe', 'frame', 'frameset', 'object', 'embed', 'applet',
    'meta', 'base', 'link', 'noscript', 'portal', 'audio', 'video',
    'source', 'track', 'param',
  ]);
  const STRIP_ATTRS = new Set([
    'srcdoc', 'srcset', 'ping', 'formaction', 'poster', 'background', 'dynsrc', 'lowsrc',
  ]);
  const URL_ATTRS = new Set(['src', 'href', 'xlink:href', 'data', 'action']);
  const SAFE_DATA_IMG = /^data:image\\/(?:png|jpe?g|gif|webp|avif|svg\\+xml)[;,]/i;

  function sanitizeCss(css) {
    return String(css || '')
      .replace(/@import[^;]*;?/gi, '')
      .replace(/url\\(\\s*(['"]?)([^'")]+)\\1\\s*\\)/gi, (whole, _q, target) => {
        const t = target.trim();
        if (t.startsWith('#') || /^data:(?:image|font)\\//i.test(t)) return whole;
        return 'none';
      });
  }

  function sanitizeTree(root, collectedCss, collectedScripts, collectedHandlers) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
    const remove = [];
    let handlerId = 0;
    let el = walker.nextNode();
    while (el) {
      const tag = el.localName ? el.localName.toLowerCase() : '';
      if (BANNED_TAGS.has(tag)) {
        remove.push(el);
        el = walker.nextNode();
        continue;
      }
      if (tag === 'style') {
        collectedCss.push(sanitizeCss(el.textContent || ''));
        remove.push(el);
        el = walker.nextNode();
        continue;
      }
      if (tag === 'script') {
        const src = (el.getAttribute('src') || '').trim();
        const type = (el.getAttribute('type') || '').trim().toLowerCase();
        if (!src && (!type || type === 'text/javascript' || type === 'application/javascript' || type === 'module')) {
          const code = el.textContent || '';
          if (code.trim()) collectedScripts.push(code);
        }
        remove.push(el);
        el = walker.nextNode();
        continue;
      }
      if ((tag === 'animate' || tag === 'set' || tag === 'mpath') &&
          /^(?:on|href|xlink:href|src|action|formaction)/i.test((el.getAttribute('attributeName') || '').trim())) {
        remove.push(el);
        el = walker.nextNode();
        continue;
      }
      for (const attr of [...el.attributes]) {
        const name = attr.name.toLowerCase();
        if (/^on[a-z]{2,30}$/.test(name)) {
          const code = attr.value || '';
          el.removeAttribute(attr.name);
          if (code.trim()) {
            let hid = el.getAttribute('data-loam-hid');
            if (!hid) {
              hid = 'h' + (++handlerId);
              el.setAttribute('data-loam-hid', hid);
            }
            collectedHandlers.push({ hid, event: name.slice(2), code });
          }
          continue;
        }
        if (STRIP_ATTRS.has(name)) {
          el.removeAttribute(attr.name);
          continue;
        }
        if (name === 'style') {
          el.setAttribute('style', sanitizeCss(attr.value));
          continue;
        }
        if (URL_ATTRS.has(name)) {
          const val = attr.value.trim();
          const isImg = tag === 'img' || tag === 'image';
          if (val.startsWith('#') || (isImg && SAFE_DATA_IMG.test(val))) {
            el.setAttribute(attr.name, val);
          } else {
            el.removeAttribute(attr.name);
          }
        }
      }
      el = walker.nextNode();
    }
    for (const node of remove) node.remove();
  }

  function runNonceScript(source) {
    const s = origCreateEl.call(document, 'script');
    s.setAttribute('nonce', RUN_NONCE);
    const safeSrc = String(source || '').replace(/<\\/script/gi, '<\\\\/script');
    s.textContent =
      '(() => { const _cs = document.currentScript; if (_cs) { try { _cs.removeAttribute("nonce"); } catch {} _cs.remove(); }\\n' +
      'try {\\n' + safeSrc + '\\n} catch (e) { window.loam?.error?.(e?.message || "Card script error."); }\\n})();';
    document.body.appendChild(s);
  }

  function escapeJsStr(s) {
    return JSON.stringify(String(s));
  }

  let lastHeight = 0;
  let measureQueued = false;
  let measureTimer = null;
  function measureNow() {
    measureQueued = false;
    if (measureTimer) { clearTimeout(measureTimer); measureTimer = null; }
    const errH = errEl.hidden ? 0 : Math.ceil(errEl.getBoundingClientRect().height) + 12;
    const sh = Math.max(
      stage.getBoundingClientRect().height + errH,
      stage.scrollHeight + errH,
      document.body.getBoundingClientRect().height,
    );
    const height = Math.max(24, Math.min(4000, Math.ceil(sh)));
    if (height !== lastHeight) {
      lastHeight = height;
      send({ type: 'size', height });
    }
  }
  function scheduleMeasure() {
    if (measureQueued) return;
    measureQueued = true;
    requestAnimationFrame(measureNow);
    measureTimer = setTimeout(measureNow, 40);
  }

  let lastFontsCss = '';
  function applyTheme(data) {
    const mode = data.mode === 'dark' ? 'dark' : 'light';
    document.documentElement.dataset.theme = mode;
    document.documentElement.style.colorScheme = mode;
    const lines = [];
    if (data.tokens && typeof data.tokens === 'object') {
      for (const [k, v] of Object.entries(data.tokens)) {
        if (!/^--[a-z0-9-]+$/i.test(k)) continue;
        const val = String(v ?? '').trim();
        if (!val || /[{};<>]/.test(val) || /url\\s*\\(/i.test(val)) continue;
        lines.push('  ' + k + ': ' + val + ';');
      }
    }
    tokensStyle.textContent = lines.length ? ':root {\\n' + lines.join('\\n') + '\\n}' : '';
    if (typeof data.fontsCss === 'string' && data.fontsCss !== lastFontsCss) {
      lastFontsCss = data.fontsCss;
      fontsStyle.textContent = data.fontsCss;
    }
    scheduleMeasure();
    document.fonts?.ready?.then(scheduleMeasure);
  }

  let renderedOnce = false;
  function renderHtml(rawHtml, opts = {}) {
    if (renderedOnce) return;
    renderedOnce = true;
    cardHosts = Object.freeze(Array.isArray(opts.hosts) ? opts.hosts.map(String) : []);
    cardTitle = String(opts.title || '');
    cardReadonly = Boolean(opts.readonly);
    document.documentElement.dataset.insetClose = opts.insetClose ? '1' : '0';
    document.documentElement.dataset.flushTop = opts.flushTop ? '1' : '0';
    showError('');

    const doc = new DOMParser().parseFromString(String(rawHtml || ''), 'text/html');
    const collectedCss = [];
    const collectedScripts = [];
    const collectedHandlers = [];
    for (const styleEl of [...doc.head.querySelectorAll('style')]) {
      collectedCss.push(sanitizeCss(styleEl.textContent || ''));
    }
    sanitizeTree(doc.body, collectedCss, collectedScripts, collectedHandlers);
    agentStyle.textContent = collectedCss.join('\\n');

    const frag = document.createDocumentFragment();
    while (doc.body.firstChild) {
      frag.appendChild(document.adoptNode(doc.body.firstChild));
    }
    stage.replaceChildren(frag);

    if (cardReadonly) {
      for (const el of stage.querySelectorAll('input, button, select, textarea')) {
        el.disabled = true;
      }
    } else {
      if (collectedHandlers.length) {
        const lines = [];
        for (const h of collectedHandlers) {
          lines.push(
            '(() => { const el = document.querySelector("[data-loam-hid=" + ' + escapeJsStr(h.hid) + ' + "]"); ' +
            'if (!el) return; el.addEventListener(' + escapeJsStr(h.event) + ', function(event) { ' +
            'try { const _r = (function(event){ ' + h.code + '\\n}).call(this, event); ' +
            'if (_r && typeof _r.catch === "function") _r.catch((e) => window.loam.error(e?.message || "Action failed.")); ' +
            'if (_r === false) event.preventDefault(); ' +
            '} catch (e) { window.loam.error(e?.message || "Action failed."); } }); })();'
          );
        }
        runNonceScript(lines.join('\\n'));
        for (const el of stage.querySelectorAll('[data-loam-hid]')) el.removeAttribute('data-loam-hid');
      }
      for (const code of collectedScripts) {
        runNonceScript(code);
      }
    }

    lastHeight = 0;
    measureNow();
    setTimeout(scheduleMeasure, 60);
    setTimeout(scheduleMeasure, 200);
    document.fonts?.ready?.then(scheduleMeasure);
  }

  // Optional zero-JS declarative conveniences: [data-reply], [data-close],
  // form[data-loam-key], form[data-loam-reply], form[data-loam-submit].
  stage.addEventListener('click', (e) => {
    const link = e.target?.closest?.('a[href]');
    if (link) {
      const href = (link.getAttribute('href') || '').trim();
      if (!href.startsWith('#')) e.preventDefault();
    }
    if (cardReadonly || cardSettled) return;
    const closeEl = e.target?.closest?.('[data-close]');
    if (closeEl && stage.contains(closeEl)) {
      e.preventDefault();
      loamApi.close();
      return;
    }
    const replyEl = e.target?.closest?.('[data-reply]');
    if (replyEl && stage.contains(replyEl) && !replyEl.disabled) {
      e.preventDefault();
      const val = (replyEl.getAttribute('data-reply') || replyEl.textContent || '').trim();
      if (val) loamApi.reply(val).catch((err) => showError(err.message));
    }
  });

  stage.addEventListener('submit', (e) => {
    const form = e.target;
    if (!(form instanceof HTMLFormElement) || !stage.contains(form)) return;
    e.preventDefault();
    if (cardReadonly || cardSettled) return;

    const keyName = (form.getAttribute('data-loam-key') || '').trim();
    if (keyName) {
      const input = form.querySelector('input[type="password"], input[name="value"], textarea[name="value"], input, textarea');
      const val = input ? String(input.value || '').trim() : '';
      if (!val) { showError('Paste the key first.'); return; }
      if (input) input.value = '';
      const opts = {};
      const label = (form.getAttribute('data-label') || '').trim();
      const field = (form.getAttribute('data-field') || '').trim();
      const summary = (form.getAttribute('data-summary') || '').trim();
      if (label) opts.label = label;
      if (field) opts.field = field;
      if (summary) opts.summary = summary;
      loamApi.saveKey(keyName, val, opts).catch((err) => showError(err.message));
      return;
    }

    if (form.hasAttribute('data-loam-reply')) {
      const fd = new FormData(form);
      const custom = String(fd.get('other') || fd.get('text') || '').trim();
      const picked = [...fd.entries()]
        .filter(([k, v]) => k !== 'other' && k !== 'text' && String(v).trim())
        .map(([, v]) => String(v).trim());
      const text = custom || picked.join(', ');
      if (!text) { showError('Choose an option or enter a reply first.'); return; }
      loamApi.reply(text).catch((err) => showError(err.message));
      return;
    }

    if (form.hasAttribute('data-loam-submit')) {
      const fd = new FormData(form);
      const data = {};
      for (const [k, v] of fd.entries()) {
        const val = String(v);
        if (Object.hasOwn(data, k)) {
          data[k] = Array.isArray(data[k]) ? [...data[k], val] : [data[k], val];
        } else {
          data[k] = val;
        }
      }
      const summary = (form.getAttribute('data-summary') || '').trim();
      loamApi.submit(data, summary).catch((err) => showError(err.message));
    }
  });

  // Keep .opt.sel helper in sync for environments without :has() if agent uses inputs.
  stage.addEventListener('change', (e) => {
    const inp = e.target;
    if (!(inp instanceof HTMLInputElement)) return;
    if (inp.type === 'radio' && inp.name) {
      for (const other of stage.querySelectorAll('input[type="radio"]')) {
        if (other.name === inp.name) other.closest('.opt')?.classList.toggle('sel', other.checked);
      }
    } else if (inp.type === 'checkbox') {
      inp.closest('.opt')?.classList.toggle('sel', inp.checked);
    }
  });

  // Safe plain-text tooltips for [data-tip].
  let tipTarget = null;
  function tipTextOf(el) {
    const host = el?.closest?.('[data-tip]');
    if (!host || !stage.contains(host)) return null;
    const text = (host.getAttribute('data-tip') || '').trim();
    return text ? { host, text } : null;
  }
  function placeTip(x, y) {
    const pad = 8;
    const rect = tipEl.getBoundingClientRect();
    const left = Math.min(Math.max(pad, x - rect.width / 2), Math.max(pad, window.innerWidth - rect.width - pad));
    let top = y - rect.height - 10;
    if (top < pad) top = Math.min(window.innerHeight - rect.height - pad, y + 14);
    tipEl.style.transform = 'translate(' + Math.round(left) + 'px,' + Math.round(top) + 'px)';
  }
  stage.addEventListener('pointerover', (e) => {
    const f = tipTextOf(e.target);
    if (!f) return;
    tipTarget = f.host; tipEl.textContent = f.text; tipEl.hidden = false; placeTip(e.clientX, e.clientY);
  });
  stage.addEventListener('pointerout', (e) => {
    if (tipTarget && (!e.relatedTarget || !tipTarget.contains(e.relatedTarget))) { tipTarget = null; tipEl.hidden = true; }
  });
  stage.addEventListener('toggle', scheduleMeasure, true);

  if (typeof ResizeObserver !== 'undefined') {
    const ro = new ResizeObserver(scheduleMeasure);
    ro.observe(stage);
    ro.observe(document.body);
  }
  if (typeof MutationObserver !== 'undefined') {
    const mo = new MutationObserver(scheduleMeasure);
    mo.observe(stage, { childList: true, subtree: true, attributes: true, attributeFilter: ['hidden', 'style', 'class', 'open'] });
  }
  addWinListener('resize', scheduleMeasure);

  addWinListener('message', (e) => {
    if (e.source !== parentWin) return;
    const data = e.data;
    if (!data || data.loamCard !== true || data.id !== frameId) return;
    if (data.type === 'theme') {
      applyTheme(data);
    } else if (data.type === 'inset') {
      document.documentElement.dataset.insetClose = data.insetClose ? '1' : '0';
      if (data.flushTop !== undefined) document.documentElement.dataset.flushTop = data.flushTop ? '1' : '0';
      scheduleMeasure();
    } else if (data.type === 'render') {
      if (data.tokens || data.mode || typeof data.fontsCss === 'string') applyTheme(data);
      renderHtml(data.html, data);
    } else if (data.type === 'result' && typeof data.callId === 'string') {
      const entry = pendingCalls.get(data.callId);
      if (!entry) return;
      pendingCalls.delete(data.callId);
      if (data.ok) entry.resolve(data.result);
      else entry.reject(new Error(data.error || 'Action failed.'));
    } else if (data.type === 'readonly') {
      cardReadonly = Boolean(data.readonly);
      if (cardReadonly) {
        for (const el of stage.querySelectorAll('input, button, select, textarea')) el.disabled = true;
      }
    }
  });

  // Catch unhandled rejections from agent async handlers cleanly inside the card.
  addWinListener('unhandledrejection', (e) => {
    const msg = e?.reason?.message || (typeof e?.reason === 'string' ? e.reason : '');
    if (msg) showError(msg);
  });

  send({ type: 'ready' });
})();`
}

export function renderCardFrame(nonce) {
  return [
    '<!doctype html>',
    '<html lang="en" data-theme="light">',
    '<head>',
    '<meta charset="utf-8">',
    '<meta name="viewport" content="width=device-width, initial-scale=1">',
    '<meta name="color-scheme" content="light dark">',
    '<title>Card</title>',
    '<style id="loam-fonts"></style>',
    '<style id="loam-tokens"></style>',
    `<style id="loam-base">${CARD_BASE_CSS}</style>`,
    '<style id="loam-agent-css"></style>',
    '</head>',
    '<body>',
    '<div id="stage"></div>',
    '<div id="loam-card-err" role="alert" hidden></div>',
    '<div id="loam-tip" role="tooltip" hidden></div>',
    `<script nonce="${nonce}">${buildFrameBootstrap(nonce)}</script>`,
    '</body>',
    '</html>',
  ].join('\n')
}
