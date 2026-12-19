// Interactive agent cards in thread replies & Settings: sandboxed iframe host
// (`/card-host.html` -> `/card-frame.html`), mandatory Loam-owned "Leaves Loam"
// mark and close (`×`) chrome, live theme & font sync, and unified waiting queue
// shared with the plugin pending-card seam (`/api/cards`).
import { h, kept, dress } from './ui.js'
import { installation } from './installation.js'
import { collectVisualTokens, loadThemeFontsCss } from './reply-visuals.js'
import { createReportCardWidget } from './report-card.js'
import {
  parseCardInfo,
  cardTitle,
  cardFallbackLine,
  holdPartialCardFence,
  outsideHostsOf,
  classifyCardUrl,
} from './card-doc.js'

const FRAME_TIMEOUT_MS = 8000
const CARDS_MAX = 160
const cardViews = new Map()
const pendingViews = new Map()
const liveFrames = new Map()
let cardSerial = 0
let frameTokenSerial = 0
let listenersInstalled = false
let broadcastQueued = false

const STRIP_CLIENT_HEADERS = new Set([
  'host', 'connection', 'keep-alive', 'transfer-encoding', 'content-length',
  'cookie', 'origin', 'referer', 'remote-user', 'remote-groups',
  'remote-name', 'remote-email', 'x-forwarded-for', 'x-forwarded-host',
  'x-forwarded-proto', 'forwarded', 'sec-fetch-site', 'sec-fetch-mode',
])

function hashText(text) {
  let h1 = 0x811c9dc5
  const s = String(text ?? '')
  for (let i = 0; i < s.length; i += 1) {
    h1 ^= s.charCodeAt(i)
    h1 = Math.imul(h1, 0x01000193)
  }
  return `${s.length}:${(h1 >>> 0).toString(36)}`
}

function nextFrameId() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID()
  return `c-${Date.now().toString(36)}-${++frameTokenSerial}`
}

function runtimeHosts() {
  const loc = globalThis.location
  const appOrigin = loc?.origin && loc.origin !== 'null' ? loc.origin : ''
  const appHost = loc?.host || ''
  const rawDomain = String(installation()?.appsDomain ?? '').trim().toLowerCase()
  const appsDomain = rawDomain && rawDomain !== 'example.com' ? rawDomain : ''
  return { appOrigin, appHost, appsDomain }
}

function externalArrowSvg() {
  const doc = globalThis.document
  if (!doc?.createElementNS) return h('span', { 'aria-hidden': 'true', text: '↗' })
  const ns = 'http://www.w3.org/2000/svg'
  const svg = doc.createElementNS(ns, 'svg')
  svg.setAttribute('viewBox', '0 0 12 12')
  svg.setAttribute('width', '12')
  svg.setAttribute('height', '12')
  svg.setAttribute('fill', 'none')
  svg.setAttribute('stroke', 'currentColor')
  svg.setAttribute('stroke-width', '1.4')
  svg.setAttribute('stroke-linecap', 'round')
  svg.setAttribute('stroke-linejoin', 'round')
  svg.setAttribute('aria-hidden', 'true')
  const path = doc.createElementNS(ns, 'path')
  path.setAttribute('d', 'M5 2H2v8h8V7M7 2h3v3M10 2 5.5 6.5')
  svg.appendChild(path)
  return svg
}

// ------------------------------------------------------ frame message bridge

function targetOrigin() {
  const orig = globalThis.location?.origin
  return orig && orig !== 'null' ? orig : '*'
}

function postToFrame(ctrl, msg) {
  if (!ctrl.iframe?.contentWindow) return
  try {
    ctrl.iframe.contentWindow.postMessage({ loamCard: true, id: ctrl.id, ...msg }, targetOrigin())
  } catch { /* detached */ }
}

function sendThemeTo(ctrl, fontsCss = undefined) {
  if (!ctrl.ready || ctrl.iframe?.isConnected === false || !ctrl.iframe?.contentWindow) return
  const snap = collectVisualTokens(ctrl.hostEl)
  postToFrame(ctrl, {
    type: 'theme',
    tokens: snap.tokens,
    mode: snap.mode,
    ...(typeof fontsCss === 'string' ? { fontsCss } : {}),
  })
  if (fontsCss === undefined && snap.look !== ctrl.lastLook) {
    ctrl.lastLook = snap.look
    loadThemeFontsCss(snap.look).then((css) => {
      if (liveFrames.get(ctrl.id) === ctrl && ctrl.ready && ctrl.lastLook === snap.look && ctrl.iframe?.isConnected !== false) {
        sendThemeTo(ctrl, css)
      }
    })
  }
}

export function broadcastCardTheme() {
  if (broadcastQueued) return
  broadcastQueued = true
  const run = () => {
    broadcastQueued = false
    if (!liveFrames.size) return
    const { look } = collectVisualTokens()
    for (const ctrl of liveFrames.values()) {
      if (ctrl.iframe?.isConnected !== false) sendThemeTo(ctrl)
    }
    loadThemeFontsCss(look).then((css) => {
      for (const ctrl of liveFrames.values()) {
        if (ctrl.lastLook === look && ctrl.iframe?.isConnected !== false) sendThemeTo(ctrl, css)
      }
    })
  }
  if (typeof globalThis.requestAnimationFrame === 'function') globalThis.requestAnimationFrame(run)
  else Promise.resolve().then(run)
}

function watchStylesheetLink(node) {
  if (!node || node.nodeName !== 'LINK') return
  const href = node.getAttribute?.('href') || ''
  if (!/\/(?:themes\.css|theme-fonts\/|api\/marketplace\/[^/]+\/(?:theme|fonts)\.css)/.test(href)) return
  node.addEventListener?.('load', () => broadcastCardTheme())
}

function ensureGlobalListeners() {
  if (listenersInstalled) return
  listenersInstalled = true
  globalThis.window?.addEventListener?.('message', (event) => {
    const data = event.data
    if (!data || data.loamCard !== true || typeof data.id !== 'string') return
    const ctrl = liveFrames.get(data.id)
    if (!ctrl || event.source !== ctrl.iframe?.contentWindow) return
    const expected = globalThis.location?.origin
    if (expected && expected !== 'null' && event.origin !== expected) return
    if (data.type === 'ready') {
      if (typeof data.token === 'string' && data.token) ctrl.token = data.token
      ctrl.onReady()
      return
    }
    if (ctrl.token && data.token !== ctrl.token) return
    if (data.type === 'size') {
      const hPx = Number(data.height)
      if (Number.isFinite(hPx) && hPx >= 1 && hPx <= 4000) {
        ctrl.onSize(Math.ceil(hPx))
      }
    } else if (data.type === 'close') {
      ctrl.onClose?.()
    } else if (['reply', 'submit', 'saveKey', 'send', 'done'].includes(data.type) && typeof data.callId === 'string') {
      ctrl.onRpc?.(data)
    }
  })
  const root = globalThis.document?.documentElement
  if (root && typeof globalThis.MutationObserver === 'function') {
    const rootObserver = new MutationObserver(() => broadcastCardTheme())
    rootObserver.observe(root, { attributes: true })
  }
  const head = globalThis.document?.head
  if (head && typeof globalThis.MutationObserver === 'function') {
    for (const link of head.querySelectorAll?.('link[rel="stylesheet"]') ?? []) watchStylesheetLink(link)
    const headObserver = new MutationObserver((records) => {
      for (const r of records) for (const node of r.addedNodes) watchStylesheetLink(node)
    })
    headObserver.observe(head, { childList: true })
  }
  globalThis.window?.addEventListener?.('resize', () => broadcastCardTheme())
}

// ------------------------------------------------------------ fallback node

export function cardFallbackNode(lang, html, note = 'Interactive in threads') {
  const title = cardTitle(lang, html)
  const label = title ? `Card · ${title}` : 'Card'
  return h(
    'details',
    { class: 'md-visual-fallback md-card-fallback' },
    h(
      'summary',
      { class: 'md-visual-fallback-head' },
      h('span', { class: 'md-visual-fallback-title', text: label }),
      h('span', { class: 'md-visual-fallback-note', text: note }),
    ),
    h('pre', { class: 'md-visual-fallback-src' }, h('code', { text: String(html ?? '') })),
  )
}

// ------------------------------------------------------ Leaves Loam explain

function buildLeavesLoamCopy(hosts, labels = {}) {
  const parts = []
  hosts.forEach((host, idx) => {
    if (idx > 0) parts.push(idx === hosts.length - 1 ? ' and ' : ', ')
    const friendly = typeof labels?.[host] === 'string' && labels[host].trim() ? labels[host].trim() : ''
    if (friendly && friendly.toLowerCase() !== host.toLowerCase()) {
      parts.push(h('strong', { text: friendly }), ` (${host})`)
    } else {
      parts.push(h('strong', { text: host }))
    }
  })
  return h(
    'div',
    { class: 'thread-card-pop-main' },
    hosts.length === 1 ? 'Your answer goes to ' : 'Your answer can go to ',
    ...parts,
    '.',
  )
}

// -------------------------------------------------------- RPC execution

function safeClientHeaders(raw) {
  const out = {}
  if (!raw || typeof raw !== 'object') return out
  for (const [k, v] of Object.entries(raw)) {
    const name = String(k || '').trim()
    if (!name || !/^[A-Za-z0-9-]+$/.test(name)) continue
    if (STRIP_CLIENT_HEADERS.has(name.toLowerCase())) continue
    const val = String(v ?? '')
    if (/[\r\n]/.test(val) || val.length > 4096) continue
    out[name] = val
  }
  return out
}

async function runPluginSameOriginSend(dest, msg, { api, basePath }) {
  const method = String(msg.method || 'GET').toUpperCase()
  const headers = safeClientHeaders(msg.headers)
  const hasBody = !['GET', 'HEAD'].includes(method) && msg.body !== undefined
  if (hasBody && msg.jsonBody && !Object.keys(headers).some((k) => k.toLowerCase() === 'content-type')) {
    headers['Content-Type'] = 'application/json'
  }
  const res = await fetch(dest.url, {
    method,
    headers,
    body: hasBody ? msg.body : undefined,
    credentials: 'same-origin',
    redirect: 'manual',
  })
  if (res.status >= 300 && res.status < 400) {
    const loc = res.headers.get('location') || ''
    const check = loc ? classifyCardUrl(new URL(loc, globalThis.location.origin).href, runtimeHosts()) : { kind: 'blocked' }
    if (check.kind !== 'plugin') {
      throw new Error('Blocked redirect outside Loam plugin routes.')
    }
  }
  const rawText = (await res.text()).slice(0, 256 * 1024)
  const ctype = res.headers.get('content-type') || ''
  let data = null
  if (ctype.toLowerCase().includes('json') || /^\s*[\[{]/.test(rawText)) {
    try { data = JSON.parse(rawText) } catch { data = null }
  }
  const out = { ok: res.ok, status: res.status, host: dest.host, content_type: ctype, text: rawText, data }
  const summary = typeof msg.summary === 'string' ? msg.summary.trim() : ''
  if (res.ok && data?.resolved === true) {
    if (data.card) out.card = data.card
    out.state = {
      status: data.card?.status || 'answered',
      kind: data.card?.resolution?.kind || 'send',
      summary: data.card?.resolution?.summary || summary || 'Done',
      message_id: data.card?.resolution?.message_id || null,
    }
  } else if (res.ok && (msg.done || summary) && api && basePath) {
    try {
      const doneRes = await api('POST', `${basePath}/respond`, {
        action: 'done',
        summary: summary || 'Done',
        reply: msg.reply !== false && Boolean(summary),
      })
      if (doneRes?.state) out.state = doneRes.state
      if (doneRes?.card_states) out.card_states = doneRes.card_states
      if (doneRes?.card) out.card = doneRes.card
      if (doneRes?.message) out.message = doneRes.message
    } catch (err) {
      // Plugin endpoint may have already resolved the card via LOAM_PLUGIN_CARDS_URL.
      if (err?.status === 409) {
        out.state = { status: 'answered', kind: 'send', summary: summary || 'Done' }
        if (basePath.startsWith('/cards/')) {
          try {
            const cur = await api('GET', basePath)
            if (cur?.card) {
              out.card = cur.card
              out.state = {
                status: cur.card.status || 'answered',
                kind: cur.card.resolution?.kind || 'send',
                summary: cur.card.resolution?.summary || summary || 'Done',
                message_id: cur.card.resolution?.message_id || null,
              }
            }
          } catch {}
        }
      } else {
        throw err
      }
    }
  }
  return out
}

// ------------------------------------------------------ sandboxed frame mount

function currentThemeMode() {
  return globalThis.document?.documentElement?.dataset?.theme === 'dark' ? 'dark' : 'light'
}

function mountCardFrame({ html, title, outsideHosts, insetClose, flushTop, hostEl, onFail, onClose, onRpc, onFirstSize }) {
  ensureGlobalListeners()
  const id = nextFrameId()
  const initMode = currentThemeMode()
  const iframe = h('iframe', {
    class: 'thread-card-frame loading',
    referrerpolicy: 'no-referrer',
    src: `/card-host.html#c=${encodeURIComponent(id)}&m=${initMode}`,
    title: title || 'Interactive card',
    scrolling: 'no',
  })
  let timer = null
  const ctrl = {
    id,
    token: null,
    iframe,
    hostEl,
    ready: false,
    sized: false,
    mountedOnce: false,
    lastLook: null,
    onClose,
    async onRpc(msg) {
      const callId = msg.callId
      try {
        const result = await onRpc(msg)
        postToFrame(ctrl, { type: 'result', callId, ok: true, result })
      } catch (err) {
        const message = err?.body?.error || err?.message || 'Could not complete card action.'
        postToFrame(ctrl, { type: 'result', callId, ok: false, error: message })
      }
    },
    cleanup() {
      if (timer) { clearTimeout(timer); timer = null }
    },
    onReady() {
      ctrl.cleanup()
      ctrl.ready = true
      ctrl.mountedOnce = true
      const snap = collectVisualTokens(hostEl)
      ctrl.lastLook = snap.look
      postToFrame(ctrl, {
        type: 'render',
        html,
        title: title || '',
        hosts: outsideHosts,
        insetClose: Boolean(insetClose),
        flushTop: Boolean(flushTop),
        readonly: false,
        tokens: snap.tokens,
        mode: snap.mode,
      })
      loadThemeFontsCss(snap.look).then((fontsCss) => {
        if (liveFrames.get(id) === ctrl && ctrl.ready && ctrl.lastLook === snap.look) {
          sendThemeTo(ctrl, fontsCss)
        }
      })
    },
    onSize(height) {
      const first = !ctrl.sized
      ctrl.sized = true
      ctrl.mountedOnce = true
      dress(iframe, { height: `${height}px` })
      if (first) {
        iframe.classList?.remove?.('loading')
        onFirstSize?.(height)
      }
    },
  }
  liveFrames.set(id, ctrl)
  iframe.addEventListener?.('error', () => {
    ctrl.cleanup()
    liveFrames.delete(id)
    onFail?.()
  })
  if (typeof globalThis.setTimeout === 'function' && globalThis.window?.addEventListener) {
    timer = setTimeout(() => {
      timer = null
      if (!ctrl.ready && iframe.isConnected) {
        liveFrames.delete(id)
        onFail?.()
      }
    }, FRAME_TIMEOUT_MS)
    timer.unref?.()
  }
  return {
    iframe,
    resetLoading() {
      ctrl.sized = false
      ctrl.ready = false
      iframe.classList?.add?.('loading')
    },
    destroy() {
      ctrl.cleanup()
      liveFrames.delete(id)
    },
  }
}

// ------------------------------------------------------ shared card widget

export function createCardWidget({
  key,
  cardId,
  lang = 'card',
  html = '',
  title = '',
  kicker = '',
  declaredHosts = [],
  sendLabels = {},
  basePath = null,
  api = null,
  state = null,
  movedOn = false,
  canClose = true,
  contextMeta = null,
  onStateChange = null,
  onOpenThread = null,
}) {
  const resolvedTitle = title || cardTitle(lang, html)
  const hosts = outsideHostsOf(declaredHosts, runtimeHosts())
  const serial = ++cardSerial
  const popId = `tc-pop-${serial}`

  const rec = {
    api,
    basePath,
    state: state ? { ...state } : { status: 'open' },
    movedOn: Boolean(movedOn),
    popOpen: false,
    failed: false,
    mounted: null,
    cardBox: null,
    onStateChange,
    onOpenThread,
    mode: null,
  }

  const root = h('div', {
    class: 'thread-card-wrap',
    key: key || `card:${serial}`,
    'data-card-id': cardId || null,
    'data-card-title': resolvedTitle || null,
    'data-leaves-loam': hosts.length ? hosts.join(',') : null,
  })

  function destroyFrame() {
    if (rec.mounted) {
      rec.mounted.destroy()
      rec.mounted = null
    }
    rec.cardBox = null
  }

  async function doClose() {
    if (rec.state?.status === 'answered') return
    rec.state = { ...(rec.state || {}), status: 'closed' }
    rec.popOpen = false
    render()
    rec.onStateChange?.({ cardId, state: rec.state })
    if (rec.api && rec.basePath) {
      try {
        const res = await rec.api('POST', `${rec.basePath}/close`, {})
        if (res?.state) rec.state = res.state
        rec.onStateChange?.({ cardId, state: rec.state, response: res })
      } catch { /* optimistic close stands */ }
    }
  }

  async function doReopen() {
    if (rec.movedOn || rec.state?.status === 'answered') return
    rec.state = { ...(rec.state || {}), status: 'open' }
    render()
    rec.onStateChange?.({ cardId, state: rec.state })
    if (rec.api && rec.basePath) {
      try {
        const res = await rec.api('POST', `${rec.basePath}/reopen`, {})
        if (res?.state) rec.state = res.state
        rec.onStateChange?.({ cardId, state: rec.state, response: res })
      } catch (err) {
        if (err?.status === 409) {
          rec.movedOn = true
          rec.state = { ...(rec.state || {}), status: 'closed' }
          render()
        }
      }
    }
  }

  async function handleRpc(msg) {
    if (rec.movedOn || rec.state?.status === 'answered') {
      throw new Error('This card is no longer waiting for an answer.')
    }
    if (!rec.api || !rec.basePath) {
      throw new Error('Interactive card actions are not available in preview mode.')
    }
    if (msg.type === 'reply') {
      const res = await rec.api('POST', `${rec.basePath}/respond`, { action: 'reply', text: msg.text })
      rec.state = res?.state || { status: 'answered', kind: 'reply', summary: msg.text, message_id: res?.message?.id }
      render()
      rec.onStateChange?.({ cardId, state: rec.state, response: res })
      return { ok: true, message: res?.message ? { id: res.message.id, text: res.message.text } : null }
    }
    if (msg.type === 'submit') {
      const res = await rec.api('POST', `${rec.basePath}/respond`, { action: 'submit', data: msg.data, summary: msg.summary || '' })
      rec.state = res?.state || { status: 'answered', kind: 'submit', summary: msg.summary || 'Submitted', message_id: res?.message?.id }
      render()
      rec.onStateChange?.({ cardId, state: rec.state, response: res })
      return { ok: true, message: res?.message ? { id: res.message.id, text: res.message.text } : null }
    }
    if (msg.type === 'done') {
      const res = await rec.api('POST', `${rec.basePath}/respond`, { action: 'done', summary: msg.summary || '' })
      rec.state = res?.state || { status: 'answered', kind: 'done', summary: msg.summary || 'Done', message_id: res?.message?.id }
      render()
      rec.onStateChange?.({ cardId, state: rec.state, response: res })
      return { ok: true }
    }
    if (msg.type === 'saveKey') {
      const payload = {
        name: msg.name,
        ...(msg.values && typeof msg.values === 'object' ? { values: msg.values } : { value: msg.value }),
        ...(msg.label ? { label: msg.label } : {}),
        ...(msg.field ? { field: msg.field } : {}),
        ...(msg.plugin ? { plugin: msg.plugin } : {}),
        ...(msg.project ? { project: msg.project } : {}),
        ...(msg.summary ? { summary: msg.summary } : {}),
        ...(typeof msg.notify === 'boolean' ? { notify: msg.notify } : {}),
      }
      const res = await rec.api('POST', `${rec.basePath}/save-key`, payload)
      rec.state = res?.state || {
        status: 'answered',
        kind: 'save_key',
        key_id: res?.id,
        key_label: res?.name,
        summary: `Saved ${res?.name || msg.name}`,
        message_id: res?.message?.id,
      }
      render()
      rec.onStateChange?.({ cardId, state: rec.state, response: res })
      return { ok: true, id: res?.id, name: res?.name, field: res?.field, checked: res?.checked ?? null }
    }
    if (msg.type === 'send') {
      const dest = classifyCardUrl(msg.url, runtimeHosts())
      if (dest.kind === 'blocked') throw new Error(dest.error || 'That endpoint cannot be called from a card.')
      if (dest.kind === 'outside' && !hosts.includes(dest.host)) {
        throw new Error(`This card did not declare ${dest.host} in its send list.`)
      }
      let res
      if (dest.kind === 'plugin') {
        res = await runPluginSameOriginSend(dest, msg, { api: rec.api, basePath: rec.basePath })
      } else {
        res = await rec.api('POST', `${rec.basePath}/send`, {
          url: msg.url,
          method: msg.method || 'POST',
          headers: msg.headers || {},
          ...(msg.body !== undefined ? { body: msg.body, jsonBody: Boolean(msg.jsonBody) } : {}),
          ...(msg.summary ? { summary: msg.summary } : {}),
          ...(typeof msg.reply === 'boolean' ? { reply: msg.reply } : {}),
          ...(msg.done ? { done: true } : {}),
        })
      }
      if (res?.state || res?.card?.status === 'answered') {
        rec.state = res?.state || {
          status: 'answered',
          kind: 'send',
          summary: res?.card?.resolution?.summary || msg.summary || `Sent to ${dest.host}`,
          message_id: res?.message?.id || res?.card?.resolution?.message_id,
        }
        render()
        rec.onStateChange?.({ cardId, state: rec.state, response: res })
      }
      return { ok: Boolean(res?.ok), status: Number(res?.status || 0), host: res?.host || dest.host, text: String(res?.text ?? ''), data: res?.data ?? null }
    }
    throw new Error('Unknown card action.')
  }

  let popNode = null
  let outBtn = null
  function updatePopover() {
    if (!popNode || !outBtn) return
    outBtn.setAttribute('aria-expanded', String(rec.popOpen))
    popNode.hidden = !rec.popOpen
  }

  function render() {
    const status = rec.state?.status || 'open'
    if (status === 'answered' || status === 'cancelled' || status === 'expired') {
      destroyFrame()
      const hasReceipt = Boolean(rec.state?.message_id)
      const nextMode = `settled:${status}:${hasReceipt ? 1 : 0}:${rec.state?.summary || ''}`
      if (rec.mode === nextMode) return
      rec.mode = nextMode
      root.dataset.cardState = status
      if (status === 'answered' && hasReceipt) {
        // The owner's `✓ …` receipt bubble speaks for the answered card in the thread.
        root.className = 'thread-card-wrap thread-card-folded'
        root.replaceChildren()
      } else if (status === 'answered') {
        root.className = 'thread-card-wrap'
        root.replaceChildren(
          h('div', { class: 'thread-card-aside answered', role: 'status' },
            h('span', { class: 'thread-card-tick', 'aria-hidden': 'true', text: '✓' }),
            h('span', { text: rec.state?.summary || 'Done' })),
        )
      } else {
        root.className = 'thread-card-wrap'
        root.replaceChildren(
          h('div', { class: 'thread-card-aside stale' },
            status === 'cancelled' ? 'Withdrawn' : 'Expired'),
        )
      }
      return
    }

    if (status === 'closed') {
      destroyFrame()
      const nextMode = `closed:${rec.movedOn ? 1 : 0}`
      if (rec.mode === nextMode) return
      rec.mode = nextMode
      root.dataset.cardState = rec.movedOn ? 'expired-closed' : 'closed'
      root.className = 'thread-card-wrap'
      if (rec.movedOn) {
        root.replaceChildren(h('div', { class: 'thread-card-aside stale', text: 'You closed this' }))
      } else {
        root.replaceChildren(
          h('div', { class: 'thread-card-aside' },
            'You closed this · ',
            h('button', {
              class: 'thread-card-reopen',
              type: 'button',
              text: 'open again',
              onclick: (e) => { e.stopPropagation(); doReopen() },
            })),
        )
      }
      return
    }

    if (rec.movedOn) {
      destroyFrame()
      const nextMode = 'moved-on'
      if (rec.mode === nextMode) return
      rec.mode = nextMode
      root.dataset.cardState = 'stale'
      root.className = 'thread-card-wrap'
      root.replaceChildren(
        h('div', { class: 'thread-card-aside stale', text: resolvedTitle ? `Not answered · ${resolvedTitle}` : 'Not answered' }),
      )
      return
    }

    if (rec.failed) {
      destroyFrame()
      const nextMode = 'failed'
      if (rec.mode === nextMode) return
      rec.mode = nextMode
      root.dataset.cardState = 'failed'
      root.className = 'thread-card-wrap'
      root.replaceChildren(cardFallbackNode(lang, html, 'Card couldn’t be drawn'))
      return
    }

    if (rec.mode === 'open' && rec.mounted) {
      updatePopover()
      return
    }

    rec.mode = 'open'
    root.dataset.cardState = 'open'
    root.className = 'thread-card-wrap loading'

    const hasTopBar = hosts.length > 0 || Boolean(contextMeta)
    const closeBtn = canClose
      ? h('button', {
          class: `thread-card-close${hasTopBar ? '' : ' floating'}`,
          type: 'button',
          'aria-label': 'Close and answer in the thread',
          title: 'Close and answer in the thread',
          onclick: (e) => { e.stopPropagation(); doClose() },
        }, h('span', { 'aria-hidden': 'true', text: '×' }))
      : null

    let headNode = null
    popNode = null
    outBtn = null
    if (hosts.length > 0) {
      outBtn = h(
        'button',
        {
          class: 'thread-card-out',
          type: 'button',
          'aria-expanded': String(rec.popOpen),
          'aria-controls': popId,
          onclick: (e) => {
            e.stopPropagation()
            rec.popOpen = !rec.popOpen
            updatePopover()
          },
        },
        externalArrowSvg(),
        h('span', { text: 'Leaves Loam' }),
      )
      popNode = h(
        'div',
        {
          class: 'thread-card-pop',
          id: popId,
          role: 'region',
          'aria-label': 'Where this card sends data',
          hidden: !rec.popOpen,
        },
        buildLeavesLoamCopy(hosts, sendLabels),
        h('small', { text: 'Loam shows this whenever a card sends outside your Loam. The agent can’t hide or change it.' }),
      )
    }

    const metaNode = contextMeta
      ? h('div', { class: 'thread-card-context' },
          h('span', { class: 'thread-card-context-label', text: contextMeta.label }),
          contextMeta.threadId && rec.onOpenThread
            ? h('button', {
                class: 'thread-card-context-link quietlink',
                type: 'button',
                text: 'Open thread',
                onclick: (e) => { e.stopPropagation(); rec.onOpenThread(contextMeta.threadId) },
              })
            : null)
      : null

    if (hasTopBar) {
      headNode = h(
        'div',
        { class: 'thread-card-head' },
        h('div', { class: 'thread-card-head-left' }, metaNode, outBtn),
        closeBtn,
      )
    }

    const kickerNode = kicker && !String(html || '').includes(kicker)
      ? h('div', { class: 'thread-card-kicker', text: kicker })
      : null

    const cardBox = h('section', {
      class: 'thread-card loading',
      'aria-label': resolvedTitle || 'Interactive card',
    })
    rec.cardBox = cardBox
    const slot = h('div', { class: 'thread-card-slot' })

    rec.mounted = mountCardFrame({
      html,
      title: resolvedTitle || 'Interactive card',
      outsideHosts: hosts,
      insetClose: canClose && !hasTopBar && !kickerNode,
      flushTop: hasTopBar || Boolean(kickerNode),
      hostEl: cardBox,
      onClose: () => doClose(),
      onRpc: handleRpc,
      onFirstSize: () => {
        if (rec.cardBox !== cardBox || rec.mode !== 'open') return
        root.classList?.remove?.('loading')
        cardBox.classList?.remove?.('loading')
        cardBox.classList?.add?.('thread-card-ready')
      },
      onFail: () => {
        rec.failed = true
        render()
      },
    })
    slot.append(rec.mounted.iframe)

    if (headNode) cardBox.append(headNode)
    else if (closeBtn) cardBox.append(closeBtn)
    if (popNode) cardBox.append(popNode)
    if (kickerNode) cardBox.append(kickerNode)
    cardBox.append(slot)
    root.replaceChildren(cardBox)
  }

  render()

  return {
    cardId,
    root,
    stub: kept(root),
    prepareReconnect() {
      if (rec.mode !== 'open' || !rec.mounted || !rec.cardBox) return
      rec.mounted.resetLoading()
      root.classList?.add?.('loading')
      rec.cardBox.classList?.remove?.('thread-card-ready')
      rec.cardBox.classList?.add?.('loading')
    },
    sync({ state: nextState, movedOn: nextMovedOn, api: nextApi, basePath: nextBasePath, onStateChange: nextCb, onOpenThread: nextOpen } = {}) {
      if (nextApi !== undefined) rec.api = nextApi
      if (nextBasePath !== undefined) rec.basePath = nextBasePath
      if (nextCb !== undefined) rec.onStateChange = nextCb
      if (nextOpen !== undefined) rec.onOpenThread = nextOpen
      if (nextMovedOn !== undefined) rec.movedOn = Boolean(nextMovedOn)
      if (nextState !== undefined) {
        rec.state = nextState ? { ...nextState } : { status: 'open' }
      }
      render()
    },
    destroy() {
      destroyFrame()
    },
  }
}

// --------------------------------------------------- replyCards controller

export function replyCards(message, key = null, {
  threadId = null,
  streaming = false,
  movedOn = false,
  states = null,
  api = null,
  onStateChange = null,
  onOpenGithub = null,
} = {}) {
  const msgId = message?.id || ''

  function drawClosed(block, index) {
    const lang = block.lang ?? 'card'
    const html = block.text ?? ''
    const info = parseCardInfo(lang)
    const title = cardTitle(lang, html)
    const cardId = msgId ? `${msgId}:${index}` : `draft:${index}`
    const state = states && typeof states === 'object' ? (states[cardId] ?? null) : null
    const basePath = threadId && msgId && !streaming && !message?.preset
      ? `/threads/${encodeURIComponent(threadId)}/cards/${encodeURIComponent(cardId)}`
      : null
    const cacheKey = key === null ? null : `${key}|${index}|${lang}|${hashText(html)}`
    const cached = cacheKey === null ? null : cardViews.get(cacheKey)
    if (cached) {
      if (cached.root.isConnected === false) cached.prepareReconnect?.()
      cached.sync({ state, movedOn, api, basePath, onStateChange, onOpenGithub })
      return cached.stub
    }
    const widget = info.report
      ? createReportCardWidget({
          key: `card:${cacheKey || ++cardSerial}`,
          cardId,
          reportId: info.report,
          topic: info.topic,
          title,
          basePath,
          api,
          state,
          canClose: true,
          onStateChange,
          onOpenGithub,
        })
      : createCardWidget({
          key: `card:${cacheKey || ++cardSerial}`,
          cardId,
          lang,
          html,
          title,
          declaredHosts: info.hosts,
          basePath,
          api,
          state,
          movedOn,
          canClose: true,
          onStateChange,
        })
    if (cacheKey !== null) {
      cardViews.delete(cacheKey)
      cardViews.set(cacheKey, widget)
      if (cardViews.size > CARDS_MAX) {
        const oldestKey = cardViews.keys().next().value
        cardViews.get(oldestKey)?.destroy()
        cardViews.delete(oldestKey)
      }
    }
    return widget.stub
  }

  function drawStreaming(block) {
    const title = cardTitle(block.lang, '')
    const label = title ? `Drawing ${title}…` : 'Drawing card…'
    return h(
      'div',
      { class: 'reply-visual reply-visual-streaming thread-card-streaming', role: 'status', 'aria-live': 'polite' },
      h('span', { class: 'reply-visual-dot', 'aria-hidden': 'true' }),
      h('span', { class: 'reply-visual-streaming-text', text: label }),
    )
  }

  // Sync already-mounted card widgets in place so progressiveProse never
  // detaches or reloads sibling live card iframes when one card changes state
  // or when the agent moves on.
  if (key !== null && msgId && !streaming) {
    const prefix = `${key}|`
    for (const [ck, widget] of cardViews) {
      if (!ck.startsWith(prefix)) continue
      const cid = widget.cardId
      if (!cid || !cid.startsWith(`${msgId}:`)) continue
      const nextState = states && typeof states === 'object' ? (states[cid] ?? null) : null
      const nextBase = threadId && !message?.preset
        ? `/threads/${encodeURIComponent(threadId)}/cards/${encodeURIComponent(cid)}`
        : null
      if (widget.root.isConnected === false) widget.prepareReconnect?.()
      widget.sync({ state: nextState, movedOn, api, basePath: nextBase, onStateChange, onOpenGithub })
    }
  }

  function forOffset(offset = 0) {
    return {
      draw(block, index) {
        if (!block.closed) {
          return streaming ? drawStreaming(block) : cardFallbackNode(block.lang, block.text, 'Incomplete card')
        }
        return drawClosed(block, offset + index)
      },
    }
  }

  return {
    streaming,
    signature: `cards:${streaming ? 1 : 0}`,
    cards: forOffset(0),
    forOffset,
    live(text) {
      return streaming ? holdPartialCardFence(text) : text
    },
    fallbackLabel: cardFallbackLine,
  }
}

// ------------------------------------------- plugin / pending card renderer

export function renderCard(card, {
  scope = 'thread',
  api = null,
  canClose = true,
  contextMeta = null,
  onStateChange = null,
  onOpenThread = null,
  onOpenGithub = null,
} = {}) {
  const isInline = card?.source === 'inline'
  const basePath = isInline
    ? `/threads/${encodeURIComponent(card.thread_id)}/cards/${encodeURIComponent(card.card_id)}`
    : `/cards/${encodeURIComponent(card.id)}`
  const state = card?.status && card.status !== 'pending'
    ? {
        status: card.status,
        summary: card.resolution?.summary || '',
        message_id: card.resolution?.message_id || null,
      }
    : { status: card?.closed ? 'closed' : 'open' }
  const reportInfo = isInline
    ? (card?.report ? { report: card.report, topic: card.topic || '' } : parseCardInfo(card?.lang || ''))
    : { report: '', topic: '' }
  const cacheKey = `${scope}|${card.id}|${reportInfo.report || ''}|${hashText(card.html || '')}|${(card.send || []).join(',')}|${card.kicker || ''}`
  const cached = pendingViews.get(cacheKey)
  if (cached) {
    if (cached.root.isConnected === false) cached.prepareReconnect?.()
    cached.sync({ state, movedOn: false, api, basePath, onStateChange, onOpenThread, onOpenGithub })
    return cached.stub
  }
  const widget = reportInfo.report
    ? createReportCardWidget({
        key: `pcard:${cacheKey}`,
        cardId: card.card_id,
        reportId: reportInfo.report,
        topic: reportInfo.topic,
        title: card.title || '',
        basePath,
        api,
        state,
        canClose,
        contextMeta,
        onStateChange,
        onOpenThread,
        onOpenGithub,
      })
    : createCardWidget({
        key: `pcard:${cacheKey}`,
        cardId: isInline ? card.card_id : card.id,
        lang: 'card',
        html: card.html || '',
        title: card.title || '',
        kicker: card.kicker || '',
        declaredHosts: Array.isArray(card.send) ? card.send : (card.outside_hosts || []),
        sendLabels: card.send_labels || {},
        basePath,
        api,
        state,
        movedOn: false,
        canClose,
        contextMeta,
        onStateChange,
        onOpenThread,
      })
  pendingViews.delete(cacheKey)
  pendingViews.set(cacheKey, widget)
  if (pendingViews.size > CARDS_MAX) {
    const oldestKey = pendingViews.keys().next().value
    pendingViews.get(oldestKey)?.destroy()
    pendingViews.delete(oldestKey)
  }
  return widget.stub
}

// ----------------------------------------- Settings pending-cards controller

export function createPendingCards({ api, changed = () => {}, openThread = null, openGithub = null, agentName = (id) => id } = {}) {
  const st = { list: [], loaded: false, loading: false }
  let reloadTimer = null
  let reloadQueued = false

  async function load({ quiet = true } = {}) {
    if (typeof api !== 'function') return
    if (st.loading) {
      reloadQueued = true
      return
    }
    st.loading = true
    reloadQueued = false
    try {
      const body = await api('GET', '/cards?status=pending&include_inline=1')
      st.list = Array.isArray(body?.cards) ? body.cards : []
      st.loaded = true
      changed()
    } catch {
      // Older brokers or fixture tests without /v1/cards stay quiet.
      if (!quiet) changed()
    } finally {
      st.loading = false
      if (reloadQueued) {
        reloadQueued = false
        scheduleReload()
      }
    }
  }

  function scheduleReload() {
    if (reloadTimer) return
    reloadTimer = setTimeout(() => {
      reloadTimer = null
      load({ quiet: true })
    }, 80)
    reloadTimer.unref?.()
  }

  function applyEvent(e) {
    if (!e || e.type !== 'card.updated') return
    let dirty = false
    if (e.removed && e.card_id) {
      const next = st.list.filter((c) => c.id !== e.card_id)
      if (next.length !== st.list.length) {
        st.list = next
        dirty = true
      }
    } else if (e.card?.id) {
      const idx = st.list.findIndex((c) => c.id === e.card.id)
      if (e.card.status && e.card.status !== 'pending') {
        if (idx >= 0) {
          st.list = st.list.filter((c) => c.id !== e.card.id)
          dirty = true
        }
      } else if (e.card.status === 'pending') {
        if (idx >= 0) {
          const next = st.list.slice()
          next[idx] = { ...next[idx], ...e.card }
          st.list = next
        } else {
          st.list = [e.card, ...st.list]
        }
        dirty = true
      }
    }
    if (dirty) changed()
    scheduleReload()
  }

  function removeItem(id) {
    const next = st.list.filter((c) => c.id !== id)
    if (next.length !== st.list.length) {
      st.list = next
      changed()
    }
  }

  function itemIds() {
    return st.list.map((card) => `card:${card.id}`)
  }

  function latestTimestamp() {
    let best = 0
    for (const card of st.list) {
      const ts = Date.parse(card.updated_at || card.created_at || '')
      if (Number.isFinite(ts) && ts > best) best = ts
    }
    return best
  }

  function cardsView({ scope = 'activity' } = {}) {
    return st.list.map((card) => {
      const who = card.persona ? agentName(card.persona) : (card.plugin ? card.plugin : 'Loam')
      const where = card.thread_title || (card.plugin ? `${card.plugin} plugin` : '')
      const label = [who, where].filter(Boolean).join(' · ')
      return renderCard(card, {
        scope,
        api,
        canClose: true,
        contextMeta: { label, threadId: card.thread_id || null },
        onOpenThread: openThread,
        onOpenGithub: openGithub,
        onStateChange: ({ state }) => {
          const s = state?.status
          if (s === 'answered' || s === 'cancelled' || s === 'expired' || (card.source === 'inline' && s === 'closed')) {
            removeItem(card.id)
            scheduleReload()
          }
        },
      })
    })
  }

  function view({ scope = 'activity' } = {}) {
    if (!st.list.length) return null
    return h(
      'section',
      { class: 'settings-section settings-waiting-cards', 'aria-label': 'Waiting on you' },
      h('h3', { class: 'kicker', text: `Waiting on you (${st.list.length})` }),
      h(
        'div',
        { class: 'settings-waiting-list' },
        ...cardsView({ scope }),
      ),
    )
  }

  return {
    st,
    load,
    applyEvent,
    count: () => st.list.length,
    warn: () => st.list.length > 0,
    itemIds,
    latestTimestamp,
    summary: () => st.list.length ? `${st.list.length} waiting on you` : '',
    cardsView,
    view,
  }
}
