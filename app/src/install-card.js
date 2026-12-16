// Floating install card for plugin app alias pages (`/x/<id>/`).
// Injected as `<script defer src="/loam-install.js" data-loam-install>` by
// `bin/plugin-gateway` on top-level HTML opens only (never in Apps' iframe).
// Does nothing on normal visits; activates only when reached from "Install as
// app" (`?loam-install=1` or `?loam-install=overlay`, or matching hash), then
// strips the marker with `history.replaceState`.

export function scopeRootToHost(css) {
  return String(css || '')
    .replace(/:root((?:\[[^\]]+\])+)/g, ':host($1)')
    .replace(/:root\b/g, ':host')
}

export function parseInstallIntent(rawUrl) {
  let url
  try {
    url = typeof rawUrl === 'string' ? new URL(rawUrl, 'https://loam.invalid') : new URL(rawUrl.href)
  } catch {
    return null
  }
  let mode = null
  let changed = false

  if (url.searchParams.has('loam-install')) {
    const val = (url.searchParams.get('loam-install') || '').trim().toLowerCase()
    if (val === '1' || val === 'true' || val === 'overlay') {
      mode = val === 'overlay' ? 'overlay' : 'default'
    }
    url.searchParams.delete('loam-install')
    changed = true
  }

  if (url.hash && url.hash.length > 1) {
    const rawHash = url.hash.slice(1)
    if (rawHash === 'loam-install=1' || rawHash === 'loam-install=overlay') {
      if (!mode) mode = rawHash.endsWith('overlay') ? 'overlay' : 'default'
      url.hash = ''
      changed = true
    } else if (/(?:^|&)loam-install=(?:1|overlay)(?:&|$)/.test(rawHash)) {
      const parts = rawHash.split('&').filter((part) => {
        if (part === 'loam-install=1' || part === 'loam-install=overlay') {
          if (!mode) mode = part.endsWith('overlay') ? 'overlay' : 'default'
          return false
        }
        return true
      })
      url.hash = parts.length ? `#${parts.join('&')}` : ''
      changed = true
    }
  }

  if (!mode || !changed) return null
  const cleanUrl = `${url.pathname}${url.search}${url.hash}`
  return { mode, cleanUrl }
}

export function shouldSuppressInstall({ mode = 'default', standalone = false, android = false, framed = false } = {}) {
  if (framed) return true
  // Inside an installed Android WebAPK (Loam), a target="_blank" link to an
  // out-of-scope alias origin stays inside WebappActivity, where Chromium's
  // CustomTabWebContentsDelegate.getDisplayMode() still reports STANDALONE
  // even while showing the out-of-scope overlay toolbar. Allow the card there.
  if (standalone && !(mode === 'overlay' && android)) return true
  return false
}

export function detectInstallContext({ userAgent = '', maxTouchPoints = 0, platform = '' } = {}) {
  const ua = String(userAgent || '')
  const plat = String(platform || '')
  const android = /\bAndroid\b/i.test(ua)
  const ios = /\b(iPhone|iPad|iPod)\b/i.test(ua) || (/Mac/i.test(plat) && Number(maxTouchPoints) > 1)
  const firefox = /\b(?:Firefox|FxiOS)\b/i.test(ua) && !/\bSeamonkey\b/i.test(ua)
  const edge = /\bEdg(?:A|iOS)?\//i.test(ua)
  const chromium = /\b(?:Chrome|Chromium|CriOS|Edg|EdgA|OPR|SamsungBrowser)\b/i.test(ua) && !firefox
  const safari = /\bSafari\b/i.test(ua) && !chromium && !firefox && !android

  if (ios) {
    if (firefox) return { id: 'ios-firefox', expectsPrompt: false, touch: true }
    return { id: 'ios-safari', expectsPrompt: false, touch: true }
  }
  if (android) {
    if (firefox) return { id: 'android-firefox', expectsPrompt: false, touch: true }
    return { id: 'android-chrome', expectsPrompt: true, touch: true }
  }
  if (safari) return { id: 'desktop-safari', expectsPrompt: false, touch: false }
  if (firefox) return { id: 'desktop-firefox', expectsPrompt: false, touch: false }
  if (edge) return { id: 'desktop-edge', expectsPrompt: true, touch: false }
  return { id: 'desktop-chrome', expectsPrompt: chromium, touch: false }
}

export const INSTALL_CARD_CSS = `
:host {
  all: initial;
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  z-index: 2147483647;
  pointer-events: none;
  font-family: var(--font-body, system-ui, -apple-system, sans-serif);
  -webkit-font-smoothing: antialiased;
  color-scheme: light;
}
:host([data-theme="dark"]) {
  color-scheme: dark;
}
.wrap {
  box-sizing: border-box;
  display: flex;
  justify-content: center;
  padding: calc(env(safe-area-inset-top, 0px) + 12px) 12px 0;
}
.card {
  box-sizing: border-box;
  pointer-events: auto;
  width: min(100%, 384px);
  background: var(--paper-raised, #FAF8F4);
  color: var(--paper-raised-ink, var(--paper-ink, #1C1B19));
  border: 1px solid var(--paper-rule, rgba(28, 27, 25, .13));
  border-radius: var(--radius-lg, 18px);
  box-shadow: 0 12px 32px var(--shadow-ink, rgba(28, 27, 25, .18)), 0 1px 2px var(--shadow-ink, rgba(28, 27, 25, .12));
  padding: 12px 12px 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  opacity: 0;
  transform: translateY(-6px);
  transition: opacity 180ms ease-out, transform 180ms ease-out;
}
.card.ready {
  opacity: 1;
  transform: translateY(0);
}
@media (prefers-reduced-motion: reduce) {
  .card {
    transition: none;
    transform: none;
  }
}
.row {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}
.icon-wrap {
  position: relative;
  width: 40px;
  height: 40px;
  flex: 0 0 40px;
}
.icon {
  display: block;
  width: 40px;
  height: 40px;
  border-radius: 10px;
  object-fit: cover;
  background: var(--paper-card, #E9E4DC);
  border: 1px solid var(--paper-rule, rgba(28, 27, 25, .13));
  box-sizing: border-box;
}
.check-badge {
  position: absolute;
  right: -3px;
  bottom: -3px;
  width: 18px;
  height: 18px;
  border-radius: 999px;
  background: var(--success, #475F3C);
  color: var(--paper-raised, #FAF8F4);
  display: flex;
  align-items: center;
  justify-content: center;
  border: 2px solid var(--paper-raised, #FAF8F4);
  box-sizing: border-box;
}
.meta {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.title {
  margin: 0;
  font-family: var(--font-body, system-ui, -apple-system, sans-serif);
  font-size: 15px;
  font-weight: 600;
  line-height: 1.25;
  color: var(--paper-raised-ink, var(--paper-ink, #1C1B19));
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.sub {
  margin: 0;
  font-size: 13px;
  line-height: 1.3;
  color: var(--paper-raised-ink-2, var(--paper-ink-2, #4B4741));
}
.actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 0 0 auto;
}
.btn {
  appearance: none;
  border: 0;
  border-radius: var(--radius-pill, 999px);
  height: 36px;
  padding: 0 15px;
  font-family: var(--font-body, system-ui, -apple-system, sans-serif);
  font-size: 14px;
  font-weight: 600;
  line-height: 1;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  white-space: nowrap;
  transition: background 140ms ease;
}
.btn.primary {
  background: var(--latte-espresso, #916844);
  color: var(--latte-espresso-ink, #FFF8EE);
}
.btn.primary:hover:not(:disabled) {
  background: var(--latte-espresso-hover, #8B6340);
}
.btn.primary:active:not(:disabled) {
  background: var(--latte-espresso-pressed, #845D3C);
}
.btn.primary:disabled {
  background: var(--latte-disabled, #DDC5A8);
  color: var(--latte-disabled-ink-2, #6B4A33);
  cursor: default;
}
.btn.quiet {
  background: var(--latte-foam, #DFC9AE);
  color: var(--latte-foam-ink, #2F2017);
}
.btn.quiet:hover {
  background: var(--latte-hover, #D9C2A6);
}
.close {
  appearance: none;
  border: 0;
  background: transparent;
  color: var(--paper-raised-ink-3, var(--paper-ink-3, #645F59));
  width: 34px;
  height: 34px;
  border-radius: 999px;
  padding: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  flex: 0 0 34px;
  transition: background 140ms ease, color 140ms ease;
}
.close:hover {
  background: var(--paper-hover-alpha, rgba(28, 27, 25, .06));
  color: var(--paper-raised-ink, var(--paper-ink, #1C1B19));
}
.btn:focus-visible,
.close:focus-visible {
  outline: 2px solid var(--signal-crema, #B4733A);
  outline-offset: 2px;
}
.guide {
  background: var(--paper-card, #E9E4DC);
  color: var(--paper-card-ink, var(--paper-ink, #1C1B19));
  border-radius: 12px;
  padding: 9px 12px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 13.5px;
  line-height: 1.35;
}
.keycap {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  border-radius: 7px;
  background: var(--paper-raised, #FAF8F4);
  border: 1px solid var(--paper-rule-strong, rgba(28, 27, 25, .24));
  color: var(--paper-raised-ink, var(--paper-ink, #1C1B19));
  vertical-align: middle;
  flex: 0 0 auto;
}
.step-label {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-weight: 600;
  color: var(--paper-card-ink, var(--paper-ink, #1C1B19));
}
.step-icon {
  color: var(--paper-card-ink-2, var(--paper-ink-2, #4B4741));
  flex: 0 0 auto;
}
.chev {
  color: var(--paper-card-ink-3, var(--paper-ink-3, #645F59));
  font-weight: 600;
  user-select: none;
}
`

export function renderLoamInstallCSS({ tokensCss = '', themesCss = '' } = {}) {
  return [scopeRootToHost(tokensCss), scopeRootToHost(themesCss), INSTALL_CARD_CSS].filter(Boolean).join('\n')
}

export function renderLoamInstallJS() {
  return `// Loam install card for plugin app pages (/x/<id>/).
;(function () {
  if (globalThis.__loamInstallInit) return
  globalThis.__loamInstallInit = true

  var framed = false
  try { framed = window.self !== window.top } catch { framed = true }
  if (framed) return

  function parseIntent(loc) {
    var url
    try { url = new URL(loc.href) } catch { return null }
    var mode = null
    var changed = false
    if (url.searchParams.has('loam-install')) {
      var val = (url.searchParams.get('loam-install') || '').trim().toLowerCase()
      if (val === '1' || val === 'true' || val === 'overlay') {
        mode = val === 'overlay' ? 'overlay' : 'default'
      }
      url.searchParams.delete('loam-install')
      changed = true
    }
    if (url.hash && url.hash.length > 1) {
      var rawHash = url.hash.slice(1)
      if (rawHash === 'loam-install=1' || rawHash === 'loam-install=overlay') {
        if (!mode) mode = rawHash.slice(-7) === 'overlay' ? 'overlay' : 'default'
        url.hash = ''
        changed = true
      } else if (/(?:^|&)loam-install=(?:1|overlay)(?:&|$)/.test(rawHash)) {
        var parts = rawHash.split('&').filter(function (part) {
          if (part === 'loam-install=1' || part === 'loam-install=overlay') {
            if (!mode) mode = part.slice(-7) === 'overlay' ? 'overlay' : 'default'
            return false
          }
          return true
        })
        url.hash = parts.length ? '#' + parts.join('&') : ''
        changed = true
      }
    }
    if (!mode || !changed) return null
    return { mode: mode, cleanUrl: url.pathname + url.search + url.hash }
  }

  var intent = parseIntent(window.location)
  if (!intent) return

  try {
    window.history.replaceState(window.history.state, '', intent.cleanUrl)
  } catch {}

  function isStandalone() {
    try {
      if (navigator.standalone === true) return true
      if (window.matchMedia) {
        if (window.matchMedia('(display-mode: standalone)').matches) return true
        if (window.matchMedia('(display-mode: minimal-ui)').matches) return true
        if (window.matchMedia('(display-mode: fullscreen)').matches) return true
        if (window.matchMedia('(display-mode: window-controls-overlay)').matches) return true
      }
    } catch {}
    return false
  }

  var ua = String((navigator && navigator.userAgent) || '')
  var plat = String((navigator && navigator.platform) || '')
  var touchPoints = Number((navigator && navigator.maxTouchPoints) || 0)
  var android = /\\bAndroid\\b/i.test(ua)
  var ios = /\\b(iPhone|iPad|iPod)\\b/i.test(ua) || (/Mac/i.test(plat) && touchPoints > 1)
  var firefox = /\\b(?:Firefox|FxiOS)\\b/i.test(ua) && !/\\bSeamonkey\\b/i.test(ua)
  var edge = /\\bEdg(?:A|iOS)?\\//i.test(ua)
  var chromium = /\\b(?:Chrome|Chromium|CriOS|Edg|EdgA|OPR|SamsungBrowser)\\b/i.test(ua) && !firefox
  var safari = /\\bSafari\\b/i.test(ua) && !chromium && !firefox && !android

  if (isStandalone() && !(intent.mode === 'overlay' && android)) return

  var ctx = ios
    ? (firefox ? { id: 'ios-firefox', expectsPrompt: false, touch: true } : { id: 'ios-safari', expectsPrompt: false, touch: true })
    : android
      ? (firefox ? { id: 'android-firefox', expectsPrompt: false, touch: true } : { id: 'android-chrome', expectsPrompt: true, touch: true })
      : safari
        ? { id: 'desktop-safari', expectsPrompt: false, touch: false }
        : firefox
          ? { id: 'desktop-firefox', expectsPrompt: false, touch: false }
          : edge
            ? { id: 'desktop-edge', expectsPrompt: true, touch: false }
            : { id: 'desktop-chrome', expectsPrompt: chromium, touch: false }

  var pidMatch = /^\\/x\\/([a-z][a-z0-9-]*)(?:\\/|$)/.exec(window.location.pathname || '')
  var pid = pidMatch ? pidMatch[1] : null
  if (!pid) return

  function titleCase(id) {
    return id.split('-').filter(Boolean).map(function (w) {
      return w.charAt(0).toUpperCase() + w.slice(1)
    }).join(' ')
  }

  var appName = (document.title || '').trim().replace(/\\s+[—–·|-]\\s+Loam$/i, '') || titleCase(pid)
  var iconUrl = '/app-manifests/' + encodeURIComponent(pid) + '/icon-192.png'
  var deferredPrompt = null
  var state = 'waiting' // waiting | prompt | installing | installed | fallback
  var dismissed = false
  var host = null
  var shadow = null
  var cardEl = null
  var fallbackTimer = null
  var acceptedTimer = null
  var docObserver = null
  var darkQuery = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null
  var appearanceMode = 'system'
  var hasNativeWebInstall = !android && !ios && typeof navigator.install === 'function'

  function SVG(w, h, paths) {
    var ns = 'http://www.w3.org/2000/svg'
    var el = document.createElementNS(ns, 'svg')
    el.setAttribute('width', String(w))
    el.setAttribute('height', String(h))
    el.setAttribute('viewBox', '0 0 ' + w + ' ' + h)
    el.setAttribute('fill', 'none')
    el.setAttribute('aria-hidden', 'true')
    for (var i = 0; i < paths.length; i++) {
      var spec = paths[i]
      var node = document.createElementNS(ns, spec.tag || 'path')
      var keys = Object.keys(spec)
      for (var j = 0; j < keys.length; j++) {
        if (keys[j] !== 'tag') node.setAttribute(keys[j], String(spec[keys[j]]))
      }
      el.appendChild(node)
    }
    return el
  }

  function iconDots() {
    return SVG(16, 16, [
      { tag: 'circle', cx: 8, cy: 3.25, r: 1.35, fill: 'currentColor' },
      { tag: 'circle', cx: 8, cy: 8, r: 1.35, fill: 'currentColor' },
      { tag: 'circle', cx: 8, cy: 12.75, r: 1.35, fill: 'currentColor' },
    ])
  }

  function iconInstallApp() {
    return SVG(15, 15, [
      { d: 'M4.5 2.25h6a1.25 1.25 0 0 1 1.25 1.25v8a1.25 1.25 0 0 1-1.25 1.25h-6A1.25 1.25 0 0 1 3.25 11.5v-8A1.25 1.25 0 0 1 4.5 2.25Z', stroke: 'currentColor', 'stroke-width': 1.35 },
      { d: 'M7.5 4.75v4.25m0 0-1.75-1.75M7.5 9l1.75-1.75', stroke: 'currentColor', 'stroke-width': 1.35, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' },
    ])
  }

  function iconShare() {
    return SVG(15, 15, [
      { d: 'M7.5 9.5V2.5m0 0L4.75 5.25M7.5 2.5l2.75 2.75', stroke: 'currentColor', 'stroke-width': 1.4, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' },
      { d: 'M3.25 7.5v4a1.25 1.25 0 0 0 1.25 1.25h6a1.25 1.25 0 0 0 1.25-1.25v-4', stroke: 'currentColor', 'stroke-width': 1.4, 'stroke-linecap': 'round' },
    ])
  }

  function iconDesktopInstall() {
    return SVG(15, 15, [
      { d: 'M2.25 4a1.25 1.25 0 0 1 1.25-1.25h8A1.25 1.25 0 0 1 12.75 4v5.25A1.25 1.25 0 0 1 11.5 10.5h-8a1.25 1.25 0 0 1-1.25-1.25V4Z', stroke: 'currentColor', 'stroke-width': 1.35 },
      { d: 'M5.5 12.75h4', stroke: 'currentColor', 'stroke-width': 1.35, 'stroke-linecap': 'round' },
      { d: 'M7.5 4.75v3.5m0 0L6 6.75m1.5 1.5L9 6.75', stroke: 'currentColor', 'stroke-width': 1.35, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' },
    ])
  }

  function iconClose() {
    return SVG(15, 15, [
      { d: 'M4 4l7 7M11 4l-7 7', stroke: 'currentColor', 'stroke-width': 1.6, 'stroke-linecap': 'round' },
    ])
  }

  function iconCheck() {
    return SVG(10, 10, [
      { d: 'M2 5.3 4.1 7.4 8.2 2.8', stroke: 'currentColor', 'stroke-width': 1.7, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' },
    ])
  }

  function syncThemeFromDoc() {
    if (!host) return false
    var docEl = document.documentElement
    var look = docEl && docEl.dataset ? docEl.dataset.look : ''
    if (!look) return false
    host.dataset.look = look
    host.dataset.theme = docEl.dataset.theme === 'dark' ? 'dark' : 'light'
    for (var i = host.attributes.length - 1; i >= 0; i--) {
      var attr = host.attributes[i]
      if (attr.name.indexOf('data-option-') === 0) host.removeAttribute(attr.name)
    }
    for (var j = 0; j < docEl.attributes.length; j++) {
      var a = docEl.attributes[j]
      if (a.name.indexOf('data-option-') === 0) host.setAttribute(a.name, a.value)
    }
    return true
  }

  function applyFallbackThemeMode() {
    if (!host) return
    if (syncThemeFromDoc()) return
    var mode = appearanceMode === 'dark'
      ? 'dark'
      : appearanceMode === 'light'
        ? 'light'
        : (darkQuery && darkQuery.matches ? 'dark' : 'light')
    host.dataset.theme = mode
  }

  function initTheme() {
    if (!host) return
    if (!syncThemeFromDoc()) {
      host.dataset.look = 'latte'
      applyFallbackThemeMode()
      fetch('/api/settings/appearance', { credentials: 'same-origin', cache: 'no-store' })
        .then(function (r) { return r.ok ? r.json() : null })
        .then(function (body) {
          if (!body || typeof body !== 'object' || dismissed || !host) return
          if (syncThemeFromDoc()) return
          var bucketKey = window.matchMedia && window.matchMedia('(pointer: coarse)').matches ? 'phone' : 'desktop'
          var bucket = body[bucketKey] || body.desktop || body.phone || {}
          if (typeof bucket.theme === 'string' && /^[a-z][a-z0-9-]*$/.test(bucket.theme)) {
            host.dataset.look = bucket.theme
          }
          if (typeof bucket.mode === 'string') {
            appearanceMode = bucket.mode
          }
          var opts = bucket.options && bucket.options[host.dataset.look]
          if (opts && typeof opts === 'object') {
            Object.keys(opts).forEach(function (k) {
              var v = opts[k]
              if (/^[a-z][a-z0-9-]*$/.test(k) && typeof v === 'string' && /^[a-z0-9-]+$/.test(v)) {
                host.setAttribute('data-option-' + k, v)
              }
            })
          }
          applyFallbackThemeMode()
        })
        .catch(function () {})
    }
    if (typeof MutationObserver === 'function' && document.documentElement) {
      try {
        docObserver = new MutationObserver(function () { syncThemeFromDoc() })
        docObserver.observe(document.documentElement, { attributes: true })
      } catch {}
    }
    if (darkQuery) {
      if (darkQuery.addEventListener) darkQuery.addEventListener('change', applyFallbackThemeMode)
      else if (darkQuery.addListener) darkQuery.addListener(applyFallbackThemeMode)
    }
  }

  function ensureFonts() {
    if (!document.head) return
    if (document.querySelector('link[href*="/fonts/fonts.css"], link[href*="/loam-app.css"]')) return
    var link = document.createElement('link')
    link.rel = 'stylesheet'
    link.href = '/fonts/fonts.css'
    link.setAttribute('data-loam-install-fonts', '')
    document.head.appendChild(link)
  }

  function ensureHost() {
    if (host || dismissed) return
    var parent = document.body || document.documentElement
    if (!parent) return
    ensureFonts()
    host = document.createElement('div')
    host.setAttribute('data-loam-install-card', '')
    shadow = host.attachShadow({ mode: 'open' })
    var sheet = document.createElement('link')
    sheet.rel = 'stylesheet'
    sheet.href = '/loam-install.css'
    var wrap = document.createElement('div')
    wrap.className = 'wrap'
    cardEl = document.createElement('section')
    cardEl.className = 'card'
    cardEl.setAttribute('role', 'region')
    cardEl.setAttribute('aria-live', 'polite')
    wrap.appendChild(cardEl)
    shadow.appendChild(sheet)
    shadow.appendChild(wrap)
    initTheme()
    parent.appendChild(host)
    var reveal = function () {
      if (cardEl && !dismissed) cardEl.classList.add('ready')
    }
    sheet.onload = reveal
    sheet.onerror = reveal
    setTimeout(reveal, 160)
  }

  function cleanup() {
    clearTimeout(fallbackTimer)
    clearTimeout(acceptedTimer)
    if (docObserver) { try { docObserver.disconnect() } catch {}; docObserver = null }
    if (darkQuery) {
      if (darkQuery.removeEventListener) darkQuery.removeEventListener('change', applyFallbackThemeMode)
      else if (darkQuery.removeListener) darkQuery.removeListener(applyFallbackThemeMode)
    }
    window.removeEventListener('beforeinstallprompt', onBeforeInstallPrompt)
    window.removeEventListener('appinstalled', onAppInstalled)
    window.removeEventListener('keydown', onKeyDown)
  }

  function dismiss() {
    if (dismissed) return
    dismissed = true
    cleanup()
    if (host && host.parentNode) host.parentNode.removeChild(host)
    host = null
    shadow = null
    cardEl = null
  }

  function onKeyDown(event) {
    if (event.key === 'Escape') dismiss()
  }

  function buildGuide() {
    var guide = document.createElement('div')
    guide.className = 'guide'
    var addText = function (t) { guide.appendChild(document.createTextNode(t)) }
    var addKeycap = function (svg, label) {
      var cap = document.createElement('span')
      cap.className = 'keycap'
      cap.setAttribute('aria-label', label)
      cap.appendChild(svg)
      guide.appendChild(cap)
    }
    var addChev = function () {
      var c = document.createElement('span')
      c.className = 'chev'
      c.setAttribute('aria-hidden', 'true')
      c.textContent = '›'
      guide.appendChild(c)
    }
    var addStep = function (label, svg) {
      var s = document.createElement('span')
      s.className = 'step-label'
      if (svg) {
        svg.classList.add('step-icon')
        s.appendChild(svg)
      }
      s.appendChild(document.createTextNode(label))
      guide.appendChild(s)
    }

    if (ctx.id === 'android-chrome') {
      addText('Tap')
      addKeycap(iconDots(), 'Menu')
      addChev()
      addStep('Install app', iconInstallApp())
    } else if (ctx.id === 'android-firefox') {
      addText('Tap')
      addKeycap(iconDots(), 'Menu')
      addChev()
      addStep('Install', iconInstallApp())
    } else if (ctx.id === 'ios-safari') {
      addText('Tap')
      addKeycap(iconShare(), 'Share')
      addChev()
      addStep('Add to Home Screen')
    } else if (ctx.id === 'ios-firefox') {
      addText('Open in Safari, then')
      addKeycap(iconShare(), 'Share')
      addChev()
      addStep('Add to Home Screen')
    } else if (ctx.id === 'desktop-safari') {
      addText('Click')
      addKeycap(iconShare(), 'Share')
      addChev()
      addStep('Add to Dock')
    } else if (ctx.id === 'desktop-firefox') {
      addText('Open in Chrome or Edge to install as an app.')
    } else {
      addText('Click')
      addKeycap(iconDesktopInstall(), 'Install')
      addText('in the address bar')
    }
    return guide
  }

  function triggerInstall() {
    if (dismissed || state === 'installing' || state === 'installed') return
    if (deferredPrompt) {
      var ev = deferredPrompt
      deferredPrompt = null
      state = 'installing'
      render()
      Promise.resolve()
        .then(function () { return ev.prompt() })
        .then(function () { return ev.userChoice })
        .then(function (choice) {
          if (dismissed || state === 'installed') return
          if (choice && choice.outcome === 'accepted') {
            clearTimeout(acceptedTimer)
            acceptedTimer = setTimeout(function () {
              if (!dismissed && state === 'installing') {
                state = 'installed'
                render()
              }
            }, 3500)
          } else {
            state = deferredPrompt || hasNativeWebInstall ? 'prompt' : 'fallback'
            render()
          }
        })
        .catch(function () {
          if (dismissed || state === 'installed') return
          state = deferredPrompt || hasNativeWebInstall ? 'prompt' : 'fallback'
          render()
        })
      return
    }
    if (hasNativeWebInstall) {
      state = 'installing'
      render()
      Promise.resolve()
        .then(function () { return navigator.install() })
        .then(function () {
          if (dismissed) return
          state = 'installed'
          render()
        })
        .catch(function (err) {
          if (dismissed || state === 'installed') return
          if (err && err.name === 'AbortError') {
            state = 'prompt'
          } else {
            hasNativeWebInstall = false
            state = deferredPrompt ? 'prompt' : 'fallback'
          }
          render()
        })
    }
  }

  function render() {
    if (dismissed || state === 'waiting') return
    ensureHost()
    if (!cardEl) return

    cardEl.setAttribute('aria-label', state === 'installed' ? appName + ' installed' : 'Install ' + appName)
    cardEl.setAttribute('data-state', state)
    cardEl.textContent = ''

    var row = document.createElement('div')
    row.className = 'row'

    var iconWrap = document.createElement('div')
    iconWrap.className = 'icon-wrap'
    var img = document.createElement('img')
    img.className = 'icon'
    img.src = iconUrl
    img.alt = ''
    iconWrap.appendChild(img)
    if (state === 'installed') {
      var badge = document.createElement('span')
      badge.className = 'check-badge'
      badge.setAttribute('aria-hidden', 'true')
      badge.appendChild(iconCheck())
      iconWrap.appendChild(badge)
    }
    row.appendChild(iconWrap)

    var meta = document.createElement('div')
    meta.className = 'meta'
    var title = document.createElement('p')
    title.className = 'title'
    title.textContent = state === 'installed' ? appName + ' installed' : 'Install ' + appName
    meta.appendChild(title)

    if (state === 'installed') {
      var where = document.createElement('p')
      where.className = 'sub'
      where.textContent = ctx.touch ? 'Find it on your home screen.' : 'Find it in your apps.'
      meta.appendChild(where)
    } else if (state === 'prompt' || state === 'installing') {
      var sub = document.createElement('p')
      sub.className = 'sub'
      sub.textContent = ctx.touch ? 'Add to your home screen' : 'Open in its own window'
      meta.appendChild(sub)
    }
    row.appendChild(meta)

    var actions = document.createElement('div')
    actions.className = 'actions'

    if (state === 'prompt' || state === 'installing') {
      var installBtn = document.createElement('button')
      installBtn.type = 'button'
      installBtn.className = 'btn primary'
      installBtn.textContent = state === 'installing' ? 'Installing…' : 'Install'
      installBtn.disabled = state === 'installing'
      installBtn.addEventListener('click', triggerInstall)
      actions.appendChild(installBtn)
    } else if (state === 'installed') {
      var doneBtn = document.createElement('button')
      doneBtn.type = 'button'
      doneBtn.className = 'btn quiet'
      doneBtn.textContent = 'Done'
      doneBtn.addEventListener('click', dismiss)
      actions.appendChild(doneBtn)
    }

    if (state !== 'installed') {
      var closeBtn = document.createElement('button')
      closeBtn.type = 'button'
      closeBtn.className = 'close'
      closeBtn.setAttribute('aria-label', 'Dismiss')
      closeBtn.appendChild(iconClose())
      closeBtn.addEventListener('click', dismiss)
      actions.appendChild(closeBtn)
    }

    row.appendChild(actions)
    cardEl.appendChild(row)

    if (state === 'fallback') {
      cardEl.appendChild(buildGuide())
    }
  }

  function onBeforeInstallPrompt(event) {
    event.preventDefault()
    deferredPrompt = event
    clearTimeout(fallbackTimer)
    if (dismissed || state === 'installed') return
    state = 'prompt'
    render()
  }

  function onAppInstalled() {
    clearTimeout(fallbackTimer)
    clearTimeout(acceptedTimer)
    deferredPrompt = null
    if (dismissed) return
    state = 'installed'
    render()
  }

  window.addEventListener('beforeinstallprompt', onBeforeInstallPrompt)
  window.addEventListener('appinstalled', onAppInstalled)
  window.addEventListener('keydown', onKeyDown)

  function loadManifestMeta() {
    var link = document.querySelector('link[rel="manifest"]')
    var href = (link && link.getAttribute('href')) || ('/app-manifests/' + encodeURIComponent(pid) + '/manifest.webmanifest')
    fetch(href, { credentials: 'same-origin' })
      .then(function (r) { return r.ok ? r.json() : null })
      .then(function (m) {
        if (!m || typeof m !== 'object' || dismissed) return
        var label = (typeof m.short_name === 'string' && m.short_name.trim())
          || (typeof m.name === 'string' && m.name.trim())
        if (label) appName = label
        if (Array.isArray(m.icons)) {
          var pick = m.icons.find(function (ic) {
            return ic && typeof ic.src === 'string' && (!ic.purpose || ic.purpose.indexOf('any') >= 0) && /\\b(?:192|256|512)x/i.test(ic.sizes || '')
          })
          if (pick && pick.src) {
            try {
              var u = new URL(pick.src, window.location.href)
              if (u.origin === window.location.origin) iconUrl = u.href
            } catch {}
          }
        }
        if (state !== 'waiting') render()
      })
      .catch(function () {})
  }

  function start() {
    if (dismissed) return
    loadManifestMeta()
    if (deferredPrompt || hasNativeWebInstall) {
      state = 'prompt'
      render()
      return
    }
    var waitMs = !ctx.expectsPrompt ? 0 : (intent.mode === 'overlay' && android ? 300 : 900)
    if (waitMs === 0) {
      state = 'fallback'
      render()
    } else {
      fallbackTimer = setTimeout(function () {
        if (dismissed || state !== 'waiting') return
        state = deferredPrompt ? 'prompt' : 'fallback'
        render()
      }, waitMs)
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', start, { once: true })
  } else {
    start()
  }
})()
`
}
