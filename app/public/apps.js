import { firstUseActive } from './first-use.js'
import { installation } from './installation.js'
import { createCoreRegistry } from './core-registrations.js'
import { formatCalendarDate } from './time.js'
import { h, icon } from './ui.js'
import { emptyState } from './empty-state.js'
import { menuSurface } from './menu-surface.js'
import { historyBackButton } from './panel-history.js'
import { AGENT_COLOURS } from './avatar-colours.js'
import { askAgentButton, errorActions, detectPluginGatewayError, recordErrorEvent } from './error-handoff.js'

export function pluginAppRoot(value) {
  if (typeof value !== 'string' || /[\\\s\u0000-\u001f\u007f]/.test(value)) return null
  const m = /^\/x\/([a-z0-9][a-z0-9_-]*)(?:\/([^?#]*))?(?:[?#].*)?$/i.exec(value)
  if (!m) return null
  const rest = m[2] ?? ''
  if (rest && rest.split('/').some(seg => seg === '.' || seg === '..')) return null
  return `/x/${m[1]}/`
}

export function appURL(value) {
  if (typeof value === 'string' && !/[\\\s\u0000-\u001f\u007f]/.test(value)) {
    const m = /^\/x\/([a-z0-9][a-z0-9_-]*)(?:(\/[^?#]*))?([?#].*)?$/i.exec(value)
    if (m) {
      const sub = m[2] ?? '/'
      if (sub.split('/').some(seg => seg === '.' || seg === '..')) return null
      return `/x/${m[1]}${sub}${m[3] ?? ''}`
    }
  }
  try {
    const url = new URL(value)
    return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password ? url.href : null
  } catch { return null }
}

export function findAppByURL(apps, url) {
  const normalized = appURL(url)
  if (!normalized || !Array.isArray(apps)) return null
  const exact = apps.find(app => app.url === normalized)
  if (exact) return exact
  const root = pluginAppRoot(normalized)
  if (!root) return null
  return apps.find(app => app.kind === 'plugin' && app.url === root) ?? null
}

export function sameAppURL(app, url) {
  const normalized = appURL(url)
  if (!app || !normalized) return false
  if (app.url === normalized) return true
  return app.kind === 'plugin' && pluginAppRoot(normalized) === app.url
}

export function missingAppMessage(url) {
  return pluginAppRoot(url) ? 'This app isn’t installed on this Loam.' : 'That app is no longer available.'
}

export function appAddress(value) {
  if (appURL(value)?.startsWith('/x/')) return value
  const url = new URL(value)
  return `${url.host}${url.pathname === '/' ? '' : url.pathname}${url.search}${url.hash}`
}

export function canFrame(app) {
  const href = appURL(app.url)
  if (!href) return false
  if (app.kind === 'plugin' && href.startsWith('/x/')) return true
  if (href.startsWith('/') || app.frame !== true) return false
  const url = new URL(href)
  return url.protocol === 'https:' && url.hostname.endsWith(`.${installation().appsDomain}`) && !url.port
}

const ALIAS_PLUGIN_ID_RE = /^[a-z](?:[a-z0-9-]{0,57}[a-z0-9])?$/

export function isAndroidBrowser(ua = globalThis.navigator?.userAgent ?? '') {
  return /\bAndroid\b/i.test(String(ua))
}

export function isStandaloneDisplay(win = globalThis.window, nav = globalThis.navigator) {
  try {
    if (nav?.standalone === true) return true
    if (typeof win?.matchMedia === 'function') {
      for (const mode of ['standalone', 'minimal-ui', 'fullscreen', 'window-controls-overlay']) {
        if (win.matchMedia(`(display-mode: ${mode})`).matches) return true
      }
    }
  } catch {}
  return false
}

export function withInstallFlag(href, { overlay = false } = {}) {
  if (typeof href !== 'string' || !href) return href
  const value = overlay ? 'overlay' : '1'
  const relative = href.startsWith('/')
  try {
    const u = new URL(href, 'https://loam.invalid')
    u.searchParams.set('loam-install', value)
    return relative ? `${u.pathname}${u.search}${u.hash}` : u.href
  } catch {
    return href
  }
}

export function pluginAliasURL(pluginId, install = installation()) {
  const pid = typeof pluginId === 'string' ? pluginId.trim().toLowerCase() : ''
  const domain = typeof install?.appsDomain === 'string' ? install.appsDomain.trim().toLowerCase() : ''
  const prefix = typeof install?.appAliasPrefix === 'string' ? install.appAliasPrefix.trim().toLowerCase() : 'app-'
  if (!install?.appAliases || !domain || domain === 'example.com' || !prefix) return null
  if (!ALIAS_PLUGIN_ID_RE.test(pid) || (prefix.length + pid.length) > 63) return null
  return `https://${prefix}${pid}.${domain}/x/${pid}/`
}

export function appWebInstallParams(app, install = installation(), { origin = globalThis.location?.origin ?? null } = {}) {
  if (!app || app.kind !== 'plugin' || appUnavailable(app)) return null
  const root = pluginAppRoot(app.url)
  const pid = app.plugin || (root ? root.slice(3, -1) : null)
  if (!pid) return null
  const alias = pluginAliasURL(pid, install)
  if (alias) {
    const u = new URL(alias)
    return {
      manifest: `${u.origin}/app-manifests/${encodeURIComponent(pid)}/manifest.webmanifest`,
      manifestId: alias,
    }
  }
  if (typeof origin === 'string' && /^https?:\/\//i.test(origin)) {
    try {
      const base = new URL(origin)
      return {
        manifest: `${base.origin}/app-manifests/${encodeURIComponent(pid)}/manifest.webmanifest`,
        manifestId: `${base.origin}/x/${encodeURIComponent(pid)}/`,
      }
    } catch { return null }
  }
  return null
}

export function canUseWebInstall({ android = isAndroidBrowser(), nav = globalThis.navigator } = {}) {
  return !android && typeof nav?.install === 'function'
}

export function appInstallURL(app, install = installation(), { android = isAndroidBrowser(), media = null } = {}) {
  if (!app || appUnavailable(app)) return null
  if (app.kind === 'plugin') {
    const root = pluginAppRoot(app.url)
    const pid = app.plugin || (root ? root.slice(3, -1) : null)
    const alias = pid ? pluginAliasURL(pid, install) : null
    if (alias) return alias
    // Without per-app subdomain aliases, desktop Chrome still installs /x/<id>/
    // separately by manifest id, whereas Android treats every path on Loam's
    // origin as Loam's own installed app.
    if (android) return null
    return appURL(app.url)
  }
  if (media?.manifest !== true) return null
  return appURL(app.url)
}

export function appUnavailable(app) {
  if (app.kind !== 'plugin') return null
  if (!app.on) return 'Off'
  return app.state === 'running' || app.state === 'asleep'
    ? null
    : ({ starting: 'Starting', failing: 'Failing', stopping: 'Stopping', stopped: 'Stopped' }[app.state] ?? 'Unavailable')
}

export function readApps(body) {
  if (!Array.isArray(body?.apps) || !Array.isArray(body?.sources)) throw new Error('Apps could not be read from this host.')
  return body.apps.filter(app => app && typeof app.name === 'string' && appURL(app.url))
}

export function appLetter(app, catalog = []) {
  const parts = app.name.trim().split(/[\s._-]+/).filter(Boolean)
  const family = catalog.some(other => other.url !== app.url && other.name.trim().split(/[\s._-]+/)[0]?.toLocaleLowerCase() === parts[0]?.toLocaleLowerCase())
  const part = [...((family ? parts.at(-1) : parts[0]) || '?')]
  let position = 0
  if (family) for (const other of catalog) {
    const words = other.name.trim().split(/[\s._-]+/).filter(Boolean), suffix = [...(words.at(-1) || '')]
    if (other.url === app.url || words[0]?.toLocaleLowerCase() !== parts[0]?.toLocaleLowerCase() || suffix.join('').localeCompare(part.join('')) >= 0 || suffix[0]?.toLocaleLowerCase() !== part[0]?.toLocaleLowerCase()) continue
    let common = 0
    while (common < part.length && common < suffix.length && part[common].toLocaleLowerCase() === suffix[common].toLocaleLowerCase()) common++
    position = Math.max(position, common)
  }
  return (part[position] || part[0]).toLocaleUpperCase()
}

// Start the draft with the starter agent or the first awake agent. Send only when the person writes.
export function buildAppThread(threads, agents = []) {
  const awake = agents.filter((agent) => !agent.archived)
  const agent = awake.find((a) => a.starter) ?? awake.find((a) => a.id === 'iris') ?? awake[0] ?? null
  return threads.create(agent?.id ?? null, {
    promptTitle: agent ? `Build an app with ${agent.name}` : 'Build an app',
    promptBody: `Describe what you’d like in a sentence or two. ${agent ? agent.name : 'Your agent'} will ask what’s needed, then build it.`,
    placeholder: 'What would you like to build?',
  })
}

export function createApps({ registry = createCoreRegistry(), api, redraw, wide, avatar, agentName, newThread,
  openBrowser = url => globalThis.open(url, '_blank', 'noopener,noreferrer'), copy, side = () => null, navigate = null, isCurrent = () => true, leave = null,
  historyButton = () => null, panel = 'main', panelControls = null }) {
  const st = { details: null, actionsFor: null, media: new Map(), readyImages: new Set(), failedImages: new Set(), apps: [], loaded: false, loading: false, error: '', frameError: '', gatewayError: null, selected: null, copied: false, copyError: '', installStatus: '', directInstallFailed: new Set(), reload: 0 }
  let request = 0, copyRequest = 0, refreshRequest = 0, returnTo = null, mediaRequest = 0, mediaTimer, pressTimer, press, suppressedURL, suppressedUntil = 0
  async function load({ list = false } = {}) {
    const ticket = ++request
    st.loading = true; st.error = ''; if (!list) st.frameError = ''; redraw()
    try {
      const apps = readApps(await api('GET', '/apps'))
      if (ticket !== request) return
      st.apps = apps; st.loaded = true
      if (st.details) st.details = findAppByURL(apps, st.details.url) ?? null
      loadMedia()
      if (!list && st.selected) st.selected = findAppByURL(apps, st.selected.url) ?? null
    } catch (error) {
      if (ticket === request) st.error = [404, 405].includes(error.status) ? 'Apps are not available from this host yet.' : error.message
    } finally { if (ticket === request) { st.loading = false; redraw() } }
  }
  function open(app, node, { routed = false, recordOpen = !routed } = {}) {
    if (appUnavailable(app) && !wide() && !routed) return
    if (recordOpen && !appUnavailable(app)) Promise.resolve(api('POST', '/apps/open', { url: app.url })).catch(() => {})
    const embeddedPlugin = app.kind === 'plugin' && canFrame(app) && navigate
    if ((!wide() && !routed && !embeddedPlugin) || !canFrame(app)) return openBrowser(appURL(app.url))
    if (navigate && !routed) return navigate({ kind: 'app', app })
    refreshRequest += 1
    st.selected = app; st.frameError = ''; st.gatewayError = null; st.actionsFor = null; returnTo = node; resetCopy(); redraw()
  }
  function back() {
    refreshRequest += 1
    st.frameError = ''; st.gatewayError = null
    if (leave) return leave()
    st.selected = null; redraw()
    requestAnimationFrame(() => (returnTo?.isConnected ? returnTo : document.querySelector('.apps-row'))?.focus?.())
  }
  function sameOrigin(href) {
    if (!href) return false
    if (href.startsWith('/')) return true
    try {
      return Boolean(globalThis.location?.origin) && new URL(href).origin === globalThis.location.origin
    } catch { return false }
  }
  function currentFrame() {
    const id = `app-embed-${panel}`
    return document.getElementById?.(id)
      ?? [...(document.querySelectorAll?.('.apps-embed') ?? [])].find(node => node.getAttribute?.('id') === id)
      ?? null
  }
  async function refresh(app = st.selected, url = app?.url ?? st.selected?.url) {
    st.actionsFor = null
    st.gatewayError = null
    const unavailable = app && appUnavailable(app)
    const href = app && !unavailable ? appURL(app.url) : null
    if (href) {
      const frame = currentFrame()
      if (frame && sameOrigin(href)) {
        try {
          const current = frame.contentWindow?.location?.href
          const parsed = current ? new URL(current) : null
          const expectedOrigin = globalThis.location?.origin
          if (parsed && ['http:', 'https:'].includes(parsed.protocol) && (!expectedOrigin || parsed.origin === expectedOrigin)) {
            frame.contentWindow.location.reload()
            redraw()
            return
          }
        } catch { /* Cross-origin, SecurityError, or error document: remount cleanly below. */ }
      }
      st.reload += 1
      redraw()
      return
    }
    st.reload += 1
    const target = url ?? app?.url
    if (!target) { redraw(); return }
    const ticket = ++refreshRequest
    await load()
    if (ticket !== refreshRequest || st.error) return
    const found = findAppByURL(st.apps, target)
    if (found && canFrame(found)) {
      if ((!st.selected || sameAppURL(st.selected, target)) && isCurrent()) {
        st.frameError = ''
        st.selected = found
        redraw()
      }
    } else if (found) {
      if (!st.selected && isCurrent()) { st.frameError = 'This app opens in a browser.'; redraw() }
    } else if (!st.selected && isCurrent()) {
      st.frameError = missingAppMessage(target); redraw()
    }
  }
  function resetCopy() {
    st.copyError = ''; st.copied = false; st.installStatus = ''
    return ++copyRequest
  }
  async function copyLink(app = st.details ?? st.selected, address = app?.url) {
    const ticket = resetCopy()
    let copied = false
    try {
      const url = appURL(address) ?? appURL(app?.url)
      copied = await copy(url.startsWith('/') ? new URL(url, globalThis.location.origin).href : url)
    } catch { /* Report a failed clipboard write in the menu. */ }
    if (ticket !== copyRequest) return
    st.copied = copied
    st.copyError = copied ? '' : 'The link could not be copied.'
    redraw()
  }
  async function loadMedia(attempt = 0, ticket = ++mediaRequest) {
    clearTimeout(mediaTimer)
    try {
      const body = await api('GET', '/apps/media')
      if (ticket !== mediaRequest || !Array.isArray(body?.apps)) return
      const ownAsset = value => typeof value === 'string' && value.startsWith('/api/apps/media/image?') ? value : null
      for (const item of body.apps) if (st.apps.some(app => app.url === item.url)) st.media.set(item.url, { preview: ownAsset(item.preview), icon: ownAsset(item.icon), pending: item.pending === true, manifest: item.manifest === true })
      if (body.apps.some(item => item.pending) && attempt < 90) {
        mediaTimer = setTimeout(() => loadMedia(attempt + 1, ticket), attempt < 10 ? 1000 : 3000)
        mediaTimer.unref?.()
      } else {
        const delays = body.apps.map(item => item.refresh_after_ms).filter(value => Number.isFinite(value) && value >= 0)
        if (delays.length) {
          mediaTimer = setTimeout(() => loadMedia(0, ticket), Math.max(60000, Math.min(86400000, ...delays) + 1000))
          mediaTimer.unref?.()
        }
      }
      redraw()
    } catch { /* The designed tile stays; media never blocks opening an app. */ }
  }
  function appPicture(app) {
    if (app.plugin && app.on) {
      const entry = registry.entries('apps.icon', { app }).find(item => item.owner === app.plugin)
      const picture = entry && registry.invoke(entry, 'render', { app })
      if (picture) return h('span', { class: 'apps-icon apps-preview', 'aria-hidden': 'true' }, picture)
    }
    const media = st.media.get(app.url), src = media?.preview
    // Resolve palette collisions deterministically within this catalog. Names
    // in one family keep different accent colours even if every capture fails.
    const slots = new Map(), used = new Set()
    for (const item of [...st.apps].sort((a, b) => a.url.localeCompare(b.url))) {
      let hash = 2166136261
      for (const char of item.url) hash = Math.imul(hash ^ char.codePointAt(0), 16777619) >>> 0
      let slot = hash % AGENT_COLOURS.length
      while (used.size < AGENT_COLOURS.length && used.has(slot)) slot = (slot + 1) % AGENT_COLOURS.length
      used.add(slot); slots.set(item.url, slot)
    }
    const pigment = AGENT_COLOURS[slots.get(app.url) ?? 0]
    const image = (source, className) => source && !st.failedImages.has(source) ? h('img', {
      class: `${className}${st.readyImages.has(source) ? ' loaded' : ''}`, key: source, src: source, alt: '', loading: 'lazy',
      onload: () => { if (!st.readyImages.has(source)) { st.readyImages.add(source); redraw() } },
      onerror: () => { if (!st.failedImages.has(source)) { st.failedImages.add(source); redraw() } },
    }) : null
    return h('span', { class: 'apps-icon apps-preview', 'aria-hidden': 'true', style: { '--app-pigment': `var(--${pigment})` } },
      h('span', { class: 'apps-monogram', text: appLetter(app, st.apps) }),
      image(src, 'apps-preview-image'), image(media?.icon, `apps-site-icon${app.kind === 'plugin' ? ' app-plugin-icon' : ''}`))
  }
  function author(app) {
    return [app.owner ? h('span', { class: 'apps-owner', 'aria-hidden': 'true' }, avatar(app.owner, { size: 16, font: 8 })) : null,
      h('span', { class: 'apps-by', text: app.kind === 'plugin' ? 'Plugin' : agentName(app.owner) })]
  }
  function cancelPress() { clearTimeout(pressTimer); press = null }
  function startPress(app, event) {
    cancelPress()
    if (event.pointerType !== 'touch') return
    press = { x: event.clientX, y: event.clientY }
    pressTimer = setTimeout(() => { suppressedURL = app.url; suppressedUntil = Date.now() + 1200; showDetails(app); press = null }, 550)
  }
  function expiresSoon(app) {
    const expiry = app.expires || app.shared_until, time = Date.parse(expiry)
    if (!Number.isFinite(time)) return null
    const days = Math.ceil((time - Date.now()) / 86400000)
    if (days > 14) return null
    return { label: days < 0 ? 'Ended' : days === 0 ? 'Ends today' : `${days}d left`, date: formatCalendarDate(expiry, { month: 'short', day: 'numeric', year: 'numeric' }) }
  }
  const accessLabel = app => ({ private: 'Private', public: 'Public', shared: 'Shared' }[app.access] || app.access)
  const installURLFor = app => appInstallURL(app, installation(), { media: st.media.get(app.url) })
  function installTargetFor(app) {
    const base = installURLFor(app)
    if (!base) return null
    if (app.kind !== 'plugin') return { href: base, webInstall: null }
    const overlay = isAndroidBrowser() && isStandaloneDisplay()
    return {
      href: withInstallFlag(base, { overlay }),
      webInstall: appWebInstallParams(app, installation()),
    }
  }
  async function triggerWebInstall(app, target, onBrowse) {
    const ticket = resetCopy()
    redraw()
    try {
      await globalThis.navigator.install(target.webInstall)
      if (ticket !== copyRequest) return
      st.installStatus = 'Installed'
      redraw()
    } catch (err) {
      if (ticket !== copyRequest) return
      if (err?.name === 'AbortError') return
      st.directInstallFailed.add(app.url)
      const opened = openBrowser(target.href)
      if (!opened) {
        st.installStatus = 'Click Install as app again to open'
        redraw()
      } else {
        onBrowse?.()
      }
    }
  }
  function showDetails(app) { st.details = app; resetCopy(); redraw() }
  function actionItems(app, className, onBrowse = null, address = app.url) {
    const href = appURL(address) ?? appURL(app.url)
    const installTarget = installTargetFor(app)
    return [
      !appUnavailable(app) ? h('a', { class: className, href, target: '_blank', rel: 'noopener noreferrer', onclick: onBrowse }, icon.external(16), 'Open in browser') : null,
      installTarget ? h('a', {
        class: className,
        href: installTarget.href,
        target: '_blank',
        rel: 'noopener noreferrer',
        onclick: event => {
          const modified = Boolean(event && (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || (typeof event.button === 'number' && event.button !== 0)))
          if (!modified && installTarget.webInstall && canUseWebInstall() && !st.directInstallFailed.has(app.url)) {
            event?.preventDefault?.()
            triggerWebInstall(app, installTarget, onBrowse)
            return
          }
          resetCopy()
          onBrowse?.()
          redraw()
        },
      }, icon.download(16), 'Install as app') : null,
      h('button', { class: className, type: 'button', onclick: () => copyLink(app, href) }, icon.copy(16), 'Copy link'),
    ]
  }
  function copyStatus() {
    if (!st.copyError) return h('p', { class: 'apps-copy-status', role: 'status', text: st.copied ? 'Copied' : st.installStatus })
    return h('p', { class: 'apps-copy-status', role: 'status' }, st.copyError, ' ', askAgentButton({ message: st.copyError, surface: 'apps-copy', page: 'Apps', inThread: false, variant: 'inline', compact: true }))
  }
  function row(app) {
    const unavailable = appUnavailable(app), expiry = expiresSoon(app)
    const selected = wide() && isCurrent() && st.selected?.url === app.url
    const inSide = side()?.visible() && side().st.side?.kind === 'app' && sameAppURL(app, side().st.side.url ?? side().st.side.app?.url)
    return h('div', { class: 'apps-entry', key: app.url },
      h('button', { class: `apps-row${selected ? ' on' : ''}${inSide ? ' in-side' : ''}`, 'aria-current': selected ? 'page' : null,
        'aria-label': `Open ${app.name}${(!wide() && app.kind !== 'plugin') || !canFrame(app) ? ' in browser' : ''}`, title: app.name,
        oncontextmenu: event => { event.preventDefault(); cancelPress(); suppressedURL = app.url; suppressedUntil = Date.now() + 1200; showDetails(app) },
        onpointerdown: event => startPress(app, event), onpointerup: cancelPress, onpointercancel: cancelPress, onpointerleave: cancelPress,
        onpointermove: event => { if (press && Math.hypot(event.clientX - press.x, event.clientY - press.y) > 10) cancelPress() },
        onclick: event => { if (suppressedURL === app.url && event.detail !== 0 && Date.now() < suppressedUntil) { event.preventDefault(); return }; event.altKey && side()?.available() && canFrame(app) ? side().openSide({ kind: 'app', app, recordOpen: true }) : open(app, event.currentTarget) } },
        appPicture(app),
        h('span', { class: 'apps-words' }, h('strong', { class: 'apps-name', text: app.name }),
          unavailable ? h('span', { class: 'apps-state', text: unavailable }) : null,
          h('span', { class: `apps-secondary${app.on && app.state === 'failing' ? ' apps-failing' : ''}` },
            ...author(app),
            h('span', { class: 'apps-access', text: ` · ${unavailable || accessLabel(app) || ''}` }),
            !canFrame(app) ? h('span', { class: 'apps-browser-tag', title: 'Opens in browser', 'aria-label': 'Opens in browser' }, icon.external(12)) : null,
            expiry ? h('span', { class: 'apps-expiry', title: `Ends ${expiry.date}`, text: expiry.label }) : null)),
        inSide ? h('span', { class: 'row-side-mark', title: 'Open in side panel', 'aria-label': 'Open in side panel' }, icon.panelRight(13)) : null,
        !canFrame(app) ? h('span', { class: 'apps-external', title: 'Opens in browser' }, icon.external(14)) : null),
      h('div', { class: 'apps-row-actions' },
        wide() && side()?.available() && canFrame(app) ? h('button', { class: 'row-side-action iconbtn', title: 'Open to the side', 'aria-label': `Open ${app.name} to the side`, onclick: () => side().openSide({ kind: 'app', app, recordOpen: true }) }, icon.panelRight(16)) : null,
        h('button', { class: 'apps-details-button iconbtn', 'data-app-details': app.url, 'aria-label': `Details for ${app.name}`, 'aria-haspopup': 'dialog', 'aria-expanded': String(st.details?.url === app.url), onclick: () => showDetails(app) }, icon.dots(16))))
  }
  function detailsView() {
    const app = st.details
    if (!app) return null
    const expiry = app.expires || app.shared_until
    const date = expiry && Number.isFinite(Date.parse(expiry)) ? formatCalendarDate(expiry, { month: 'short', day: 'numeric', year: 'numeric' }) : null
    return menuSurface(h('div', { class: 'apps-details', key: `app-details:${app.url}` },
      h('div', { class: 'apps-details-identity' }, appPicture(app), h('div', {}, h('p', { class: 'apps-details-author' }, ...author(app)), h('p', { class: 'muted', text: [accessLabel(app), appUnavailable(app)].filter(Boolean).join(' · ') }))),
      h('p', { class: 'apps-details-address', text: appAddress(app.url) }),
      date ? h('p', { class: 'apps-details-date', text: `${app.expires ? 'Ends' : 'Shared until'} ${date}` }) : null,
      h('div', { class: 'apps-details-actions' }, ...actionItems(app, 'pillbtn')),
      copyStatus()),
      { title: app.name, width: 360, anchor: `[data-app-details=${JSON.stringify(app.url)}]`, close: () => { st.details = null; redraw() } })
  }
  function frameView(app, url) {
    const targetURL = appURL(url) ?? appURL(app?.url)
    const known = app ?? findAppByURL(st.apps, url)
    const frameError = st.frameError || st.error
    const name = known?.name?.trim() || (st.frameError ? 'App not found' : url), unavailable = app && appUnavailable(app)
    const menuOpen = st.actionsFor === url
    const anchor = `app-actions-${panel}`
    const closeMenu = () => { st.actionsFor = null; redraw() }
    const refreshItem = h('button', { class: 'setrow', type: 'button', onclick: () => refresh(app, url) }, icon.refresh(16), 'Refresh')
    return h('div', { class: 'apps-frame', key: `app:${url}`, 'aria-label': name },
      h('header', { class: 'panel-history-head apps-toolbar' },
        historyButton() ?? historyBackButton({ title: 'Back', go: back, shortcut: false }),
        h('span', { class: 'apps-frame-name', text: name, title: name }),
        h('button', { id: anchor, class: 'iconbtn ghost', type: 'button', title: 'App actions', 'aria-label': 'App actions',
          'aria-haspopup': 'dialog', 'aria-expanded': String(menuOpen), onclick: () => {
            st.actionsFor = menuOpen ? null : url; resetCopy(); redraw()
          } }, icon.dots(18))),
      app && !unavailable && st.gatewayError?.url !== targetURL ? h('iframe', {
        id: `app-embed-${panel}`,
        class: 'apps-embed',
        key: `${targetURL}:${st.reload}`,
        src: targetURL,
        title: name,
        referrerpolicy: 'strict-origin-when-cross-origin',
        sandbox: 'allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox allow-downloads',
        onload: event => {
          if (!sameOrigin(targetURL)) return
          try {
            const hit = detectPluginGatewayError(event.currentTarget?.contentDocument)
            if (hit) {
              st.gatewayError = { url: targetURL, message: hit.message, status: hit.status }
              recordErrorEvent({ message: hit.message, surface: 'apps-iframe-gateway', method: 'GET', path: targetURL, status: hit.status, action: `Opening app "${name}" (${targetURL})` })
              redraw()
            }
          } catch { /* Cross-origin document: leave iframe as loaded. */ }
        },
        onerror: () => {
          const message = `${name} could not be loaded.`
          st.gatewayError = { url: targetURL, message, status: null }
          recordErrorEvent({ message, surface: 'apps-iframe-error', method: 'GET', path: targetURL, action: `Opening app "${name}" (${targetURL})` })
          redraw()
        },
      })
        : (() => {
            const gatewayErr = st.gatewayError?.url === targetURL ? st.gatewayError : null
            const headline = gatewayErr ? gatewayErr.message : unavailable ? `${name} · ${unavailable}` : frameError || 'Opening app…'
            const isTransient = !gatewayErr && (unavailable === 'Starting' || unavailable === 'Stopping' || (!unavailable && (!frameError || frameError === 'This app opens in a browser.')))
            const actions = gatewayErr ? [h('button', { class: 'pillbtn content-mark', type: 'button', text: 'Try again', onclick: () => refresh(app, url) })] : []
            const actionRow = !isTransient ? errorActions(actions, {
              message: headline,
              surface: gatewayErr ? 'apps-iframe-gateway' : 'apps-frame',
              page: 'Apps',
              action: `Opening app "${name}" (${targetURL || url})`,
              request: gatewayErr ? { method: 'GET', path: targetURL, ...(gatewayErr.status ? { status: gatewayErr.status } : {}) } : undefined,
              isPlugin: Boolean(gatewayErr || app?.kind === 'plugin' || pluginAppRoot(url)),
              inThread: false,
              variant: 'pill',
            }, { className: 'error-actions error-actions-center' }) : null
            return h('div', { class: 'apps-empty', role: gatewayErr ? 'alert' : 'status', 'data-error-handoff': 'own' },
              h('p', { text: headline }),
              gatewayErr ? h('p', { class: 'note', text: 'Manage this plugin in Settings › Plugins.' })
                : unavailable ? h('p', { class: 'note', text: 'Manage this plugin in Settings › Plugins.' })
                : !app && st.frameError && pluginAppRoot(url) ? h('p', { class: 'note', text: 'Check Apps or Settings › Plugins to see what is installed.' }) : null,
              actionRow)
          })(),
      menuOpen ? menuSurface(h('div', { class: 'popover apps-actions-menu' },
        refreshItem,
        ...(app ? actionItems(app, 'setrow', closeMenu, targetURL) : []),
        panelControls ? h('div', { class: 'popdiv' }) : null,
        ...(panelControls?.(closeMenu) ?? []), copyStatus()),
      { title: 'App actions', width: 280, anchor: `#${anchor}`, close: closeMenu }) : null)
  }
  function view(options = {}) { return registry.component('core.apps', { args: [options], variant: options.list ? 'list' : 'pane', state: st, defaultView: () => builtinView(options) }) }
  function builtinView({ list = false, collapse = null, empty = false, embedded = false, url = null } = {}) {
    const app = empty ? null : st.selected
    if (!list && (url || app && (wide() || embedded))) {
      const address = url ?? app.url
      return frameView(sameAppURL(app, address) ? app : null, address)
    }
    const none = st.loaded && !st.apps.length && !st.error
    const noApps = () => emptyState({ object: 'window', title: 'No apps yet', body: firstUseActive() ? 'The apps you build and install live here.' : 'An agent can build an app for you.',
      action: h('button', { class: 'pillbtn primary', text: 'Build an app', onclick: newThread }), props: { class: 'apps-empty' } })
    if (!list && wide()) return h('div', { class: 'pane-body', key: 'pane:apps:empty' }, none ? noApps() :
      h('div', { class: 'pane-nothing apps-rest' },
        h('div', { class: 'apps-rest-icons', 'aria-hidden': 'true' }, ...st.apps.slice(0, 3).map(appPicture)),
        h('div', { class: 'display', text: 'Pick an app' }),
        st.error ? h('div', { class: 'why', text: st.error }) : null))
    return h(list ? 'div' : 'main', { class: `apps-page${list ? ' apps-list' : ''}`, key: 'apps', 'aria-label': 'Apps' },
      list ? h('div', { class: 'list-head' }, h('h1', { class: 'display', text: 'Apps' }), collapse) : h('header', { class: 'apps-list-heading' }, h('h1', { class: 'display', text: 'Apps' })),
      h('div', { class: list ? 'scroll apps-list-scroll' : 'apps-catalog' },
      st.error ? h('div', { class: 'apps-notice', role: 'alert', 'data-error-handoff': 'own' },
        h('p', { text: st.error }),
        errorActions([h('button', { class: 'pillbtn content-mark', text: 'Try again', disabled: st.loading, onclick: () => load({ list: true }) })], {
          message: st.error,
          surface: 'apps-list',
          page: 'Apps',
          inThread: false,
          variant: 'pill',
        })) : null,
      !st.loaded && st.loading ? h('p', { class: 'muted', role: 'status', text: 'Loading apps…' }) : null,
      ...registry.draw('apps.source', { apps: st.apps, row, open, defaultView: (source, title) => {
        const apps = st.apps.filter(app => app.source === source)
        return apps.length ? h('section', { key: source, class: 'apps-group', 'aria-label': title },
          new Set(st.apps.map(app => app.source)).size > 1 ? h('h2', { class: 'kicker', text: title }) : null, h('div', { class: 'apps-group-list' }, ...apps.map(row))) : null
      } }),
      none ? noApps() : null), detailsView())
  }
  return { st, load, open, back, copyLink, refresh, view }
}
