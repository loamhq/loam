// Interactive agent cards in thread replies: fence recognition, destination
// classification ("Leaves Loam"), plain fallbacks, and optional zero-specificity
// themed form/button base styles. Pure module (no DOM required) so server,
// browser, markdown parser and tests share one truth.
import { VISUAL_BASE_CSS } from './visual-doc.js'

const HOST_TOKEN_RE = /^(?:\[[0-9a-f:]+\]|[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*)(?::\d{1,5})?$/i
const REPORT_ID_RE = /^[0-9a-f]{8,32}$/i

export function normalizeReportId(raw) {
  const s = String(raw ?? '').trim().replace(/^['"]|['"]$/g, '').trim().toLowerCase()
  return REPORT_ID_RE.test(s) ? s : ''
}

export function normalizeReportTopic(raw) {
  const s = String(raw ?? '').trim().replace(/^['"]|['"]$/g, '').trim()
  if (!s || s.length > 200 || /[\u0000-\u001f\u007f`]/.test(s)) return ''
  return s
}

// Matches ```card or ```card Optional title send=host.example (case-insensitive first token).
// Never matches ```cardboard, ```html, ```svg, ```visual, etc.
export function isCardLang(lang) {
  const token = String(lang ?? '').trim().split(/\s+/)[0] ?? ''
  return token.toLowerCase() === 'card'
}

// Normalise a declared host or URL into lowercase `hostname` or `hostname:port`
// (omitting default ports 80/443). Returns '' when invalid.
export function normalizeHost(raw) {
  const s = String(raw ?? '').trim().replace(/^['"]|['"]$/g, '').trim()
  if (!s || /[\s*\\\u0000-\u001f\u007f]/.test(s)) return ''
  const hasScheme = /^[a-z][a-z0-9+.-]*:\/\//i.test(s)
  let u
  try {
    u = new URL(hasScheme ? s : `https://${s}`)
  } catch {
    return ''
  }
  if (u.protocol !== 'http:' && u.protocol !== 'https:') return ''
  if (u.username || u.password) return ''
  if (!hasScheme && (u.pathname && u.pathname !== '/' || u.search || u.hash)) {
    // Allow bare `host/path` only if caller pasted no scheme; still strip down to host.
    if (!u.hostname) return ''
  }
  const hostname = u.hostname.toLowerCase().replace(/\.+$/, '')
  if (!hostname || hostname.includes('*')) return ''
  const port = u.port
  const isDefault = !port || (u.protocol === 'https:' && port === '443') || (u.protocol === 'http:' && port === '80')
  if (port) {
    const num = Number(port)
    if (!Number.isInteger(num) || num < 1 || num > 65535) return ''
  }
  const formatted = hostname.includes(':') && !hostname.startsWith('[') ? `[${hostname}]` : hostname
  const out = isDefault ? formatted : `${formatted}:${port}`
  return HOST_TOKEN_RE.test(out) ? out : ''
}

function splitHostPort(host) {
  const s = String(host ?? '').trim().toLowerCase()
  if (!s) return { hostname: '', port: '' }
  if (s.startsWith('[')) {
    const end = s.indexOf(']')
    if (end < 0) return { hostname: '', port: '' }
    const hostname = s.slice(0, end + 1)
    const rest = s.slice(end + 1)
    return { hostname, port: rest.startsWith(':') ? rest.slice(1) : '' }
  }
  const idx = s.lastIndexOf(':')
  if (idx > -1) return { hostname: s.slice(0, idx), port: s.slice(idx + 1) }
  return { hostname: s, port: '' }
}

// Parse ```card <optional title> send=<host[,host...]> report=<id> topic=<topic> ...
// Tokens may appear anywhere after `card` and may be quoted or repeated.
export function parseCardInfo(lang) {
  const trimmed = String(lang ?? '').trim()
  if (!isCardLang(trimmed)) return { title: '', hosts: [], report: '', topic: '' }
  const rest = trimmed.slice(4).trim()
  if (!rest) return { title: '', hosts: [], report: '', topic: '' }
  const hosts = []
  const seen = new Set()
  const titleParts = []
  let report = ''
  let topic = ''
  const tokenRe = /(send|report|topic)=(?:"([^"]*)"|'([^']*)'|(\S+))|\S+/gi
  let m
  while ((m = tokenRe.exec(rest)) !== null) {
    const key = (m[1] || '').toLowerCase()
    const val = m[2] ?? m[3] ?? m[4]
    if (key === 'send' && val !== undefined) {
      for (const piece of val.split(',')) {
        const h = normalizeHost(piece)
        if (h && !seen.has(h)) {
          seen.add(h)
          hosts.push(h)
        }
      }
    } else if (key === 'report' && val !== undefined) {
      const rid = normalizeReportId(val)
      if (rid && !report) report = rid
    } else if (key === 'topic' && val !== undefined) {
      const t = normalizeReportTopic(val)
      if (t && !topic) topic = t
    } else {
      titleParts.push(m[0])
    }
  }
  return {
    title: titleParts.join(' ').replace(/\s+/g, ' ').trim().slice(0, 120),
    hosts,
    report,
    topic,
  }
}

export function isInsideHost(host, { appHost = '', appsDomain = '' } = {}) {
  const norm = normalizeHost(host)
  if (!norm) return false
  const normApp = normalizeHost(appHost)
  if (normApp && norm === normApp) return true
  const domain = String(appsDomain ?? '').trim().toLowerCase().replace(/^\.+|\.+$/g, '')
  if (!domain) return false
  const { hostname, port } = splitHostPort(norm)
  if (port && port !== '443') return false
  if (hostname === domain) return true
  if (hostname.endsWith(`.${domain}`)) {
    if (hostname === `auth.${domain}` || hostname === `loam-ui-content.${domain}`) return false
    return true
  }
  return false
}

export function outsideHostsOf(declaredHosts = [], { appHost = '', appsDomain = '' } = {}) {
  const out = []
  const seen = new Set()
  for (const raw of Array.isArray(declaredHosts) ? declaredHosts : []) {
    const h = normalizeHost(raw)
    if (!h || seen.has(h)) continue
    if (isInsideHost(h, { appHost, appsDomain })) continue
    seen.add(h)
    out.push(h)
  }
  return out
}

function safePluginPath(rawPath) {
  if (typeof rawPath !== 'string' || !rawPath.startsWith('/x/') || rawPath.startsWith('//')) return false
  if (/[\\\u0000-\u001f\u007f]/.test(rawPath)) return false
  const pathOnly = rawPath.split(/[?#]/, 1)[0]
  if (pathOnly.includes('//')) return false
  const segs = pathOnly.split('/')
  return segs.every((seg) => seg !== '.' && seg !== '..')
}

export function classifyCardUrl(rawUrl, { appOrigin = '', appsDomain = '' } = {}) {
  const s = String(rawUrl ?? '').trim()
  if (!s || /[\u0000-\u001f\u007f]/.test(s)) {
    return { kind: 'blocked', error: 'Endpoint URL is empty or invalid.' }
  }
  let originObj = null
  if (appOrigin) {
    try { originObj = new URL(appOrigin) } catch { originObj = null }
  }
  const appHost = originObj ? normalizeHost(originObj.href) : ''
  if (s.startsWith('/')) {
    if (safePluginPath(s)) return { kind: 'plugin', url: s, host: appHost }
    return {
      kind: 'blocked',
      error: 'Relative Loam endpoints must start with /x/. Use loam.reply, loam.submit, or loam.saveKey for thread actions.',
    }
  }
  let u
  try {
    u = new URL(s)
  } catch {
    return { kind: 'blocked', error: 'Endpoint URL could not be parsed.' }
  }
  if (u.protocol !== 'http:' && u.protocol !== 'https:') {
    return { kind: 'blocked', error: 'Only http and https endpoints are supported.' }
  }
  if (u.username || u.password) {
    return { kind: 'blocked', error: 'Endpoint URLs cannot include embedded credentials.' }
  }
  const host = normalizeHost(u.href)
  if (!host) return { kind: 'blocked', error: 'Endpoint host is invalid.' }
  if (originObj && u.origin === originObj.origin) {
    const rel = `${u.pathname}${u.search}`
    if (safePluginPath(rel)) return { kind: 'plugin', url: rel, host }
    return {
      kind: 'blocked',
      error: 'Core Loam routes cannot be called with loam.send(); use loam.reply, loam.submit, or loam.saveKey.',
    }
  }
  const domain = String(appsDomain ?? '').trim().toLowerCase().replace(/^\.+|\.+$/g, '')
  const hostname = u.hostname.toLowerCase().replace(/\.+$/, '')
  if (domain && u.protocol === 'https:' && (!u.port || u.port === '443')) {
    if (hostname === `auth.${domain}` || hostname === `loam-ui-content.${domain}`) {
      return { kind: 'blocked', error: 'That host cannot be called from a card.' }
    }
    if (hostname === domain) {
      const rel = `${u.pathname}${u.search}`
      if (safePluginPath(rel)) return { kind: 'plugin', url: rel, host }
      return {
        kind: 'blocked',
        error: 'Core Loam routes cannot be called with loam.send(); use loam.reply, loam.submit, or loam.saveKey.',
      }
    }
    if (hostname.endsWith(`.${domain}`)) {
      return { kind: 'app', url: u.href, host: hostname }
    }
  }
  return { kind: 'outside', url: u.href, host }
}

function decodeBasicEntities(text) {
  return String(text ?? '')
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&')
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .replace(/&quot;/gi, '"')
    .replace(/&#39;|&apos;/gi, "'")
    .replace(/&#(\d+);/g, (_, n) => {
      const code = Number(n)
      return Number.isFinite(code) && code > 0 && code <= 0x10ffff ? String.fromCodePoint(code) : ''
    })
}

export function cardTitle(lang, html = '') {
  const info = parseCardInfo(lang)
  if (info.title) return info.title
  if (info.report) return 'Report to Loam’s makers'
  const src = String(html ?? '')
  if (!src) return ''
  const clean = (raw) =>
    decodeBasicEntities(String(raw ?? '').replace(/<[^>]*>/g, ' '))
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 100)
  for (const rx of [
    /<[a-z0-9-]+\b[^>]*class\s*=\s*(?:"[^"]*\bask\b[^"]*"|'[^']*\bask\b[^']*')[^>]*>([\s\S]*?)<\/[a-z0-9-]+\s*>/i,
    /<h[1-4]\b[^>]*>([\s\S]*?)<\/h[1-4]\s*>/i,
    /<legend\b[^>]*>([\s\S]*?)<\/legend\s*>/i,
    /\baria-label\s*=\s*"([^"]{2,100})"/i,
    /\baria-label\s*=\s*'([^']{2,100})'/i,
  ]) {
    const m = rx.exec(src)
    if (m) {
      const text = clean(m[1])
      if (text) return text
    }
  }
  return ''
}

export function cardFallbackLine(lang, html = '') {
  const title = cardTitle(lang, html)
  return title ? `Card: ${title}` : 'Card'
}

// Replace fenced card blocks (closed or unclosed) with their short plain label
// so quotes, previews, copy and search never leak HTML/CSS/JS markup.
export function stripCardBlocks(text) {
  if (typeof text !== 'string' || (!text.includes('```') && !text.includes('~~~'))) return text
  const lines = text.replace(/\r\n?/g, '\n').split('\n')
  const out = []
  let i = 0
  while (i < lines.length) {
    const m = /^ {0,3}(`{3,}|~{3,})(.*)$/.exec(lines[i])
    if (m && !(m[1][0] === '`' && m[2].includes('`'))) {
      const char = m[1][0]
      const len = m[1].length
      const lang = m[2].trim()
      const closeRe = new RegExp(`^ {0,3}${char === '`' ? '`' : '~'}{${len},}\\s*$`)
      if (isCardLang(lang)) {
        const body = []
        i += 1
        while (i < lines.length && !closeRe.test(lines[i])) {
          body.push(lines[i])
          i += 1
        }
        if (i < lines.length) i += 1
        out.push(cardFallbackLine(lang, body.join('\n')))
        continue
      }
      out.push(lines[i])
      i += 1
      while (i < lines.length && !closeRe.test(lines[i])) {
        out.push(lines[i])
        i += 1
      }
      if (i < lines.length) {
        out.push(lines[i])
        i += 1
      }
      continue
    }
    out.push(lines[i])
    i += 1
  }
  return out.join('\n')
}

// While streaming, hold back a trailing partial ` ```car` / ` ```card` opener
// so raw backticks never flash before the placeholder takes over (leaves
// ` ```c`, ` ```css`, ` ```cpp` untouched).
export function holdPartialCardFence(text) {
  if (typeof text !== 'string') return text
  return text.replace(/(?:^|\n) {0,3}(?:`{3,}|~{3,})car(?:d)?$/i, '')
}

// Format a list of hosts in plain English (`a.com`, `a.com and b.com`, `a.com, b.com and c.com`).
export function formatHostList(hosts = []) {
  const items = (Array.isArray(hosts) ? hosts : []).filter(Boolean)
  if (items.length === 0) return ''
  if (items.length === 1) return items[0]
  if (items.length === 2) return `${items[0]} and ${items[1]}`
  return `${items.slice(0, -1).join(', ')} and ${items.at(-1)}`
}

// Count closed fenced ```card blocks in a Markdown segment (for sequential
// 0-based card indices across multi-segment agent replies).
export function countClosedCards(text) {
  if (typeof text !== 'string' || (!text.includes('```') && !text.includes('~~~'))) return 0
  const lines = text.replace(/\r\n?/g, '\n').split('\n')
  let count = 0
  let i = 0
  while (i < lines.length) {
    const m = /^ {0,3}(`{3,}|~{3,})(.*)$/.exec(lines[i])
    if (m && !(m[1][0] === '`' && m[2].includes('`'))) {
      const char = m[1][0]
      const len = m[1].length
      const lang = m[2].trim()
      const closeRe = new RegExp(`^ {0,3}${char === '`' ? '`' : '~'}{${len},}\\s*$`)
      i += 1
      while (i < lines.length && !closeRe.test(lines[i])) i += 1
      const closed = i < lines.length
      if (closed) {
        i += 1
        if (isCardLang(lang)) count += 1
      }
      continue
    }
    i += 1
  }
  return count
}

// True when `author` has a later completed non-system message after `messageId`
// that is not simply a response to a card from `messageId`. Matches
// `lib/loam_cards.py:has_agent_moved_on`.
export function hasAgentMovedOn(messages, messageId, author) {
  if (!Array.isArray(messages) || !messageId || !author) return false
  const idx = messages.findIndex((row) => row?.id === messageId)
  if (idx < 0) return false
  for (let j = idx + 1; j < messages.length; j += 1) {
    const later = messages[j]
    if (!later || later.streaming || later.kind === 'system') continue
    if (later.author !== author) continue
    if (later.card_reply_to === messageId) continue
    return true
  }
  return false
}

// Strip a single leading `✓ ` from receipt text so Markdown records stay readable
// (`✓ Always allow`) while the app paints the green tick cleanly without doubling it.
export function receiptLabel(text) {
  return String(text ?? '').trim().replace(/^✓\s+/, '')
}

// Optional zero-specificity (`:where(...)`) convenience styles matching Loam's
// theme tokens and the calm card vocabulary (.kicker, .ask, .quiet, .opt,
// .field, .note, .lock, .btns, .row, .btn, .btn.primary, .btn.danger).
// Any agent `<style>` overrides every rule cleanly.
export const CARD_BASE_CSS = `${VISUAL_BASE_CSS}

#stage {
  padding: 14px 14px 12px;
}
html[data-flush-top="1"] #stage {
  padding-top: 4px;
}
html[data-inset-close="1"] #stage > :where(:first-child:not(form)),
html[data-inset-close="1"] #stage > :where(form:first-child) > :where(:first-child),
html[data-inset-close="1"] #stage > :where(.kicker:first-child + :is(.ask, h1, h2, h3, h4)),
html[data-inset-close="1"] #stage > :where(form:first-child) > :where(.kicker:first-child + :is(.ask, h1, h2, h3, h4)) {
  padding-right: 40px;
}
:where(.kicker) {
  font-size: 11.5px;
  line-height: 1.35;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  font-weight: 600;
  color: var(--paper-ink-3);
  margin: 0 0 4px;
}
:where(.ask) {
  font-size: var(--type-body, 15px);
  line-height: 1.4;
  font-weight: 600;
  color: var(--paper-ink);
  margin: 0 0 10px;
  overflow-wrap: anywhere;
}
:where(.quiet) {
  background: var(--paper-pane);
  border: 1px solid var(--paper-rule);
  border-radius: 10px;
  padding: 8px 10px;
  font-size: var(--type-small, 13px);
  line-height: 1.45;
  color: var(--paper-ink-2);
  margin: 0 0 12px;
  overflow-wrap: anywhere;
}
:where(.quiet b, .quiet strong) {
  display: block;
  font-size: 11px;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  margin-bottom: 2px;
  font-weight: 600;
  color: var(--paper-ink-3);
}
:where(.btns) {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
:where(.row) {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
:where(button, .btn) {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 44px;
  padding: 8px 16px;
  border-radius: var(--radius-pill, 999px);
  border: 1px solid var(--paper-rule-strong);
  background: transparent;
  color: var(--paper-ink);
  font: 600 14px/1.25 var(--font-body, system-ui, sans-serif);
  cursor: pointer;
  text-align: center;
  touch-action: manipulation;
  transition: background var(--motion-fast, 160ms) var(--ease-standard, ease),
              border-color var(--motion-fast, 160ms) var(--ease-standard, ease),
              opacity var(--motion-fast, 160ms) var(--ease-standard, ease);
}
@media (hover: hover) {
  :where(button, .btn):hover:not(:disabled) {
    background: var(--paper-hover, var(--paper-hover-alpha));
  }
}
:where(button, .btn):active:not(:disabled) {
  background: var(--paper-pressed, var(--paper-card));
}
:where(button, .btn):disabled {
  opacity: 0.52;
  cursor: default;
}
:where(.btn.primary) {
  background: var(--latte-espresso);
  border-color: var(--latte-espresso);
  color: var(--latte-espresso-ink);
}
@media (hover: hover) {
  :where(.btn.primary):hover:not(:disabled) {
    background: var(--latte-espresso-hover, var(--latte-espresso));
    border-color: var(--latte-espresso-hover, var(--latte-espresso));
  }
}
:where(.btn.primary):active:not(:disabled) {
  background: var(--latte-espresso-pressed, var(--latte-espresso));
}
:where(.btn.danger) {
  border-color: var(--danger);
  color: var(--danger);
}
:where(.opt) {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  min-height: 44px;
  padding: 10px 12px;
  border: 1px solid var(--paper-rule);
  border-radius: var(--radius-md, 12px);
  margin: 0 0 8px;
  cursor: pointer;
  background: transparent;
  color: var(--paper-ink);
  touch-action: manipulation;
  transition: border-color var(--motion-fast, 160ms) var(--ease-standard, ease),
              background var(--motion-fast, 160ms) var(--ease-standard, ease);
}
@media (hover: hover) {
  :where(.opt):hover {
    border-color: var(--paper-rule-strong);
  }
}
:where(.opt input[type="radio"], .opt input[type="checkbox"]) {
  flex: none;
  width: 18px;
  height: 18px;
  min-height: 0;
  margin: 2px 0 0;
  padding: 0;
  border: 0;
  background: transparent;
  accent-color: var(--latte-espresso);
  cursor: pointer;
}
:where(.opt small) {
  display: block;
  color: var(--paper-ink-3);
  font-size: 12.5px;
  line-height: 1.4;
  margin-top: 1px;
}
:where(.opt.sel:not(:has(input)), .opt:has(input:checked)) {
  border-color: var(--latte-espresso);
  background: color-mix(in srgb, var(--latte-foam) 40%, transparent);
}
:where(.field, input:not([type="radio"]):not([type="checkbox"]):not([type="range"]):not([type="hidden"]):not([type="submit"]):not([type="button"]):not([type="reset"]), textarea, select) {
  display: block;
  width: 100%;
  min-height: 44px;
  border: 1px solid var(--paper-rule-strong);
  border-radius: var(--radius-md, 12px);
  background: var(--paper-pane);
  color: var(--paper-ink);
  padding: 10px 12px;
  font: 400 var(--type-body, 15px)/1.4 var(--font-body, system-ui, sans-serif);
  margin: 0 0 8px;
}
@media (pointer: coarse) {
  :where(.field, input:not([type="radio"]):not([type="checkbox"]):not([type="range"]):not([type="hidden"]):not([type="submit"]):not([type="button"]):not([type="reset"]), textarea, select) {
    font-size: 16px;
  }
}
:where(.field, input, textarea)::placeholder {
  color: var(--paper-ink-3);
}
:where(textarea) {
  min-height: 84px;
  resize: vertical;
}
:where(.field, input, textarea, select, button, .btn, a, [tabindex]):focus-visible {
  outline: 2px solid var(--latte-espresso);
  outline-offset: 2px;
}
:where(.note) {
  font-size: 12.5px;
  line-height: 1.45;
  color: var(--paper-ink-3);
  margin: 0 0 12px;
  display: flex;
  align-items: baseline;
  gap: 6px;
}
:where(.lock) {
  color: var(--success);
  font-size: 10px;
  flex: none;
}
:where(.chip) {
  display: inline-flex;
  align-items: center;
  font-size: 12.5px;
  background: var(--paper-card);
  border-radius: var(--radius-pill, 999px);
  padding: 4px 10px;
  color: var(--paper-ink);
  white-space: nowrap;
}
:where(form) {
  margin: 0;
}
#loam-card-err {
  margin: -4px 14px 12px;
  padding: 8px 10px;
  border-radius: 10px;
  border: 1px solid color-mix(in srgb, var(--danger) 42%, var(--paper-rule));
  background: color-mix(in srgb, var(--danger) 10%, var(--paper-pane));
  color: var(--danger);
  font-size: 13px;
  line-height: 1.4;
}
#loam-card-err[hidden] { display: none; }
html[data-busy="1"] #stage { opacity: 0.72; pointer-events: none; }
`.trim()
