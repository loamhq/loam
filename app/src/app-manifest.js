// Per-plugin Web App Manifest and PNG icon rasterisation for installable Loam
// apps (`/app-manifests/<id>/manifest.webmanifest` and `icon-*.png`).
//
// Any app plugin (`/x/<id>/`) becomes independently installable on Android
// (WebAPK) and desktop Chrome without plugin-side manifest work. Icons are
// rasterised to 192x192 and 512x512 PNGs (both `any` and `maskable` variants)
// from the plugin's declared icon, falling back to a letter tile (or Loam's
// bundled PNGs if no rasteriser binary is available).

import { spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { StringDecoder } from 'node:string_decoder'
import { iconType } from './app-icons.js'
import { extractAppShortcuts } from './web-shortcuts.js'

export const PLUGIN_ID_RE = /^[a-z][a-z0-9-]*$/
export const APP_ALIAS_ID_RE = /^[a-z](?:[a-z0-9-]{0,57}[a-z0-9])?$/
export const ICON_SIZES = new Set([96, 192, 512])
export const DEFAULT_LIGHT_GROUND = '#E6E1DA'
export const DEFAULT_DARK_GROUND = '#1A1917'

const TILE_PALETTE = [
  '#4F6373', // slate
  '#636B46', // olive
  '#AE4A24', // rust
  '#6F4E69', // plum
  '#2F6E6E', // teal
  '#9A4654', // rose
  '#9E7630', // gold
  '#3A5F8A', // blue
  '#6F635B', // taupe
  '#4E7559', // sage
  '#7A546C', // mauve
]

const HEX_RE = /^#[0-9a-fA-F]{3,8}$/

export function isInstallableAppPlugin(row) {
  return Boolean(
    row
    && typeof row === 'object'
    && typeof row.id === 'string'
    && PLUGIN_ID_RE.test(row.id)
    && row.effective === true
    && row.on === true
    && !row.broken
    && Array.isArray(row.kind)
    && row.kind.includes('app'),
  )
}

export function safeIconPath(value) {
  if (typeof value !== 'string' || !value || value.startsWith('/') || value.includes('\\')) return false
  return !value.split('/').some((part) => !part || part === '.' || part === '..')
}

export function safeManifestSubpath(value) {
  if (
    typeof value !== 'string'
    || !value
    || value.length > 256
    || value.startsWith('/')
    || value.includes('\\')
    || value.includes('?')
    || value.includes('#')
    || /[\u0000-\u001f\u007f]/.test(value)
  ) {
    return false
  }
  return !value.split('/').some((part) => !part || part === '.' || part === '..')
}

export function shortAppName(name) {
  const clean = String(name || '').trim().replace(/\s+/g, ' ')
  if (clean.length <= 15) return clean || 'App'
  const words = clean.split(' ')
  let out = ''
  for (const word of words) {
    const next = out ? `${out} ${word}` : word
    if (next.length > 15) break
    out = next
  }
  return out || clean.slice(0, 15).trim()
}

function escapeRegExp(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

function extractPaperPage(css, selectorRe) {
  if (typeof css !== 'string' || !css) return null
  const clean = css.replace(/\/\*[\s\S]*?\*\//g, '')
  let found = null
  const blockRe = /([^{}]+)\{([^{}]*)\}/g
  for (const match of clean.matchAll(blockRe)) {
    const selectors = match[1].split(',').map((s) => s.trim())
    if (!selectors.some((sel) => selectorRe.test(sel))) continue
    const prop = /--paper-page\s*:\s*(#[0-9a-fA-F]{3,8})\b/.exec(match[2])
    if (prop) found = prop[1]
  }
  return found
}

export function resolveThemeGround(themesCss = '', tokensCss = '', { look = 'latte', mode = 'light' } = {}) {
  const dark = mode === 'dark'
  const slug = PLUGIN_ID_RE.test(look || '') ? look : 'latte'
  const esc = escapeRegExp(slug)
  if (dark) {
    const darkRe = new RegExp(`^:root\\[data-look=["']?${esc}["']?\\]\\[data-theme=["']?dark["']?\\]$`)
    const fromTheme = extractPaperPage(themesCss, darkRe)
    if (fromTheme) return fromTheme
  } else {
    const lightRe = new RegExp(`^:root\\[data-look=["']?${esc}["']?\\]\\[data-theme=["']?light["']?\\]$`)
    const fromLight = extractPaperPage(themesCss, lightRe)
    if (fromLight) return fromLight
    const lookRe = new RegExp(`^:root\\[data-look=["']?${esc}["']?\\]$`)
    const fromTheme = extractPaperPage(themesCss, lookRe)
    if (fromTheme) return fromTheme
  }
  const tokenRe = dark ? /^:root\[data-theme=["']?dark["']?\]$/ : /^:root$/
  const fromTokens = extractPaperPage(tokensCss, tokenRe)
  if (fromTokens && slug === 'plain') return fromTokens
  return dark ? DEFAULT_DARK_GROUND : DEFAULT_LIGHT_GROUND
}

const RESOLVE_ORIGIN = 'https://loam.invalid'

function nonEmptyString(value) {
  return typeof value === 'string' && value.trim().length > 0
}

export function pluginAliasHost(
  hostHeader,
  { appsDomain = '', appAliasPrefix = 'app-', proto = 'https' } = {},
) {
  if (typeof hostHeader !== 'string' || !hostHeader.trim()) return null
  const raw = hostHeader.trim().toLowerCase()
  if (/\s/.test(raw)) return null
  let hostname = raw
  let port = ''
  const colon = raw.indexOf(':')
  if (colon >= 0) {
    hostname = raw.slice(0, colon)
    port = raw.slice(colon + 1)
    if (!/^\d{1,5}$/.test(port)) return null
  }
  const dom = String(appsDomain || '').trim().toLowerCase()
  const prefix = String(appAliasPrefix || 'app-').trim().toLowerCase()
  if (!dom || dom === 'example.com' || !prefix || !hostname.endsWith(`.${dom}`)) return null
  const label = hostname.slice(0, -(dom.length + 1))
  if (!label || label.includes('.') || !label.startsWith(prefix) || label.length > 63) return null
  const pid = label.slice(prefix.length)
  if (!APP_ALIAS_ID_RE.test(pid)) return null
  const scheme = proto === 'http' ? 'http' : 'https'
  const omitPort = !port || (scheme === 'https' && port === '443') || (scheme === 'http' && port === '80')
  return {
    pid,
    label,
    hostname,
    origin: `${scheme}://${hostname}${omitPort ? '' : `:${port}`}`,
  }
}

function normalizeOrigin(origin) {
  if (typeof origin !== 'string' || !origin.trim()) return null
  try {
    const u = new URL(origin.trim())
    if (!['https:', 'http:'].includes(u.protocol) || u.username || u.password) return null
    return u.origin
  } catch {
    return null
  }
}

export function defaultPluginIcons(id, origin = null) {
  const cleanOrigin = normalizeOrigin(origin)
  const base = `${cleanOrigin ?? ''}/app-manifests/${encodeURIComponent(id)}`
  return [
    { src: `${base}/icon-192.png`, sizes: '192x192', type: 'image/png', purpose: 'any' },
    { src: `${base}/icon-512.png`, sizes: '512x512', type: 'image/png', purpose: 'any' },
    { src: `${base}/icon-maskable-192.png`, sizes: '192x192', type: 'image/png', purpose: 'maskable' },
    { src: `${base}/icon-maskable-512.png`, sizes: '512x512', type: 'image/png', purpose: 'maskable' },
  ]
}

export function resolveManifestUrl(value, basePath, origin = null, mainOrigin = null) {
  if (typeof value !== 'string') return value
  const trimmed = value.trim()
  if (!trimmed) return value
  const cleanOrigin = normalizeOrigin(origin)
  const cleanMain = normalizeOrigin(mainOrigin)
  if (trimmed.startsWith('/')) {
    return cleanOrigin ? `${cleanOrigin}${trimmed}` : value
  }
  if (/^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(trimmed)) {
    if (cleanOrigin && cleanMain) {
      try {
        const u = new URL(trimmed)
        if (u.origin === cleanMain) {
          return `${cleanOrigin}${u.pathname}${u.search}${u.hash}`
        }
      } catch { /* leave unchanged */ }
    }
    return value
  }
  try {
    const resolved = new URL(trimmed, `${cleanOrigin ?? RESOLVE_ORIGIN}${basePath}`)
    if (cleanOrigin) {
      if (resolved.origin !== cleanOrigin) return value
      return `${cleanOrigin}${resolved.pathname}${resolved.search}${resolved.hash}`
    }
    if (resolved.origin !== RESOLVE_ORIGIN) return value
    return `${resolved.pathname}${resolved.search}${resolved.hash}`
  } catch {
    return value
  }
}

function parseIconSizes(sizes) {
  if (typeof sizes !== 'string') return []
  const out = []
  for (const token of sizes.trim().split(/\s+/)) {
    const m = /^(\d+)[xX](\d+)$/.exec(token)
    if (!m) continue
    const w = Number(m[1])
    const h = Number(m[2])
    if (w > 0 && h > 0) out.push(Math.min(w, h))
  }
  return out
}

function parseIconPurposes(purpose) {
  if (typeof purpose !== 'string' || !purpose.trim()) return new Set(['any'])
  return new Set(purpose.trim().toLowerCase().split(/\s+/).filter(Boolean))
}

function isSvgIcon(icon) {
  const type = typeof icon?.type === 'string' ? icon.type.trim().toLowerCase() : ''
  if (type === 'image/svg+xml' || type.includes('svg')) return true
  const sizes = typeof icon?.sizes === 'string' ? icon.sizes.trim().toLowerCase() : ''
  if (sizes === 'any') return true
  const src = typeof icon?.src === 'string' ? icon.src.trim().toLowerCase() : ''
  if (src.startsWith('data:image/svg+xml')) return true
  const pathPart = src.split(/[?#]/)[0]
  return pathPart.endsWith('.svg')
}

function isUsableRasterIcon(icon) {
  if (!icon || typeof icon !== 'object' || Array.isArray(icon) || !nonEmptyString(icon.src)) return false
  if (isSvgIcon(icon)) return false
  const type = typeof icon.type === 'string' ? icon.type.trim().toLowerCase() : ''
  if (type && !['image/png', 'image/webp'].includes(type)) return false
  if (!type) {
    const trimmed = icon.src.trim().toLowerCase()
    const pathPart = trimmed.split(/[?#]/)[0]
    if (
      !pathPart.endsWith('.png')
      && !pathPart.endsWith('.webp')
      && !trimmed.startsWith('data:image/png')
      && !trimmed.startsWith('data:image/webp')
    ) {
      return false
    }
  }
  return parseIconSizes(icon.sizes).length > 0
}

function resolveIconList(icons, basePath, origin = null, mainOrigin = null) {
  if (!Array.isArray(icons)) return icons
  return icons.map((icon) => {
    if (!icon || typeof icon !== 'object' || Array.isArray(icon)) return icon
    if (typeof icon.src !== 'string') return { ...icon }
    const nextSrc = resolveManifestUrl(icon.src, basePath, origin, mainOrigin)
    return nextSrc === icon.src ? { ...icon } : { ...icon, src: nextSrc }
  })
}

export function manifestBackgroundHex(manifest) {
  const bg = typeof manifest?.background_color === 'string' ? manifest.background_color.trim() : ''
  return HEX_RE.test(bg) ? bg : null
}

export function buildPluginManifest(
  row,
  { backgroundColor = DEFAULT_LIGHT_GROUND, themeColor = backgroundColor, origin = null } = {},
) {
  const id = row.id
  const name = typeof row.name === 'string' && row.name.trim() ? row.name.trim() : id
  const description = typeof row.description === 'string' && row.description.trim() ? row.description.trim() : ''
  const bg = HEX_RE.test(backgroundColor || '') ? backgroundColor : DEFAULT_LIGHT_GROUND
  const theme = HEX_RE.test(themeColor || '') ? themeColor : bg
  const cleanOrigin = normalizeOrigin(origin)
  const root = `${cleanOrigin ?? ''}/x/${id}/`
  const basePath = `/x/${id}/manifest.webmanifest`
  const rawShortcuts = extractAppShortcuts(row)
  const shortcuts = cleanOrigin
    ? rawShortcuts.map((item) => ({
        ...item,
        ...(typeof item.url === 'string' ? { url: resolveManifestUrl(item.url, basePath, cleanOrigin) } : {}),
        ...(Array.isArray(item.icons) ? { icons: resolveIconList(item.icons, basePath, cleanOrigin) } : {}),
      }))
    : rawShortcuts
  return {
    name,
    short_name: shortAppName(name),
    ...(description ? { description } : {}),
    id: root,
    start_url: root,
    scope: root,
    display: 'standalone',
    background_color: bg,
    theme_color: theme,
    icons: defaultPluginIcons(id, cleanOrigin),
    ...(shortcuts.length ? { shortcuts } : {}),
  }
}

function ensureOriginMember(value, fallback, origin) {
  if (!origin) return value
  if (typeof value === 'string' && value.startsWith(`${origin}/`)) return value
  return fallback
}

export function mergePluginManifest(
  pluginManifest,
  row,
  { backgroundColor = DEFAULT_LIGHT_GROUND, themeColor = backgroundColor, manifestBase = null, origin = null, mainOrigin = null } = {},
) {
  const cleanOrigin = normalizeOrigin(origin)
  const cleanMain = normalizeOrigin(mainOrigin)
  if (!pluginManifest || typeof pluginManifest !== 'object' || Array.isArray(pluginManifest)) {
    return buildPluginManifest(row, { backgroundColor, themeColor, origin: cleanOrigin })
  }
  const pid = row.id
  const defaultPath = `/x/${pid}/`
  const defaultRoot = `${cleanOrigin ?? ''}${defaultPath}`
  const basePath = typeof manifestBase === 'string' && manifestBase.startsWith('/')
    ? manifestBase
    : `/x/${pid}/manifest.webmanifest`

  const merged = { ...pluginManifest }

  if (!nonEmptyString(merged.name) && !nonEmptyString(merged.short_name)) {
    const fallbackName = nonEmptyString(row.name) ? row.name.trim() : pid
    merged.name = fallbackName
    merged.short_name = shortAppName(fallbackName)
  }

  if (nonEmptyString(merged.start_url)) {
    merged.start_url = ensureOriginMember(
      resolveManifestUrl(merged.start_url, basePath, cleanOrigin, cleanMain),
      defaultRoot,
      cleanOrigin,
    )
  } else {
    merged.start_url = defaultRoot
  }

  if (nonEmptyString(merged.id)) {
    if (cleanOrigin) {
      merged.id = ensureOriginMember(
        resolveManifestUrl(merged.id, basePath, cleanOrigin, cleanMain),
        merged.start_url,
        cleanOrigin,
      )
    }
  } else {
    merged.id = merged.start_url
  }

  if (nonEmptyString(merged.scope)) {
    merged.scope = ensureOriginMember(
      resolveManifestUrl(merged.scope, basePath, cleanOrigin, cleanMain),
      defaultRoot,
      cleanOrigin,
    )
    if (cleanOrigin && !merged.start_url.startsWith(merged.scope)) {
      merged.scope = defaultRoot
    }
  } else if (typeof merged.start_url === 'string' && merged.start_url.startsWith(defaultRoot)) {
    merged.scope = defaultRoot
  } else if (typeof merged.start_url === 'string' && (cleanOrigin ? merged.start_url.startsWith(`${cleanOrigin}/`) : merged.start_url.startsWith('/'))) {
    try {
      const u = new URL('.', cleanOrigin ? merged.start_url : `${RESOLVE_ORIGIN}${merged.start_url}`)
      merged.scope = cleanOrigin ? `${cleanOrigin}${u.pathname}` : u.pathname
    } catch {
      merged.scope = defaultRoot
    }
  } else {
    merged.scope = defaultRoot
  }

  if (!nonEmptyString(merged.display)) {
    merged.display = 'standalone'
  }

  if (merged.share_target && typeof merged.share_target === 'object' && !Array.isArray(merged.share_target)) {
    if (nonEmptyString(merged.share_target.action)) {
      const nextAction = resolveManifestUrl(merged.share_target.action, basePath, cleanOrigin, cleanMain)
      if (nextAction !== merged.share_target.action) {
        merged.share_target = { ...merged.share_target, action: nextAction }
      }
    }
  }

  if (Array.isArray(merged.screenshots)) {
    merged.screenshots = resolveIconList(merged.screenshots, basePath, cleanOrigin, cleanMain)
  }

  if (Array.isArray(merged.shortcuts)) {
    merged.shortcuts = merged.shortcuts.map((item) => {
      if (!item || typeof item !== 'object' || Array.isArray(item)) return item
      const next = { ...item }
      if (typeof next.url === 'string') next.url = resolveManifestUrl(next.url, basePath, cleanOrigin, cleanMain)
      if (Array.isArray(next.icons)) next.icons = resolveIconList(next.icons, basePath, cleanOrigin, cleanMain)
      return next
    })
  } else {
    const contributedShortcuts = extractAppShortcuts(row)
    if (contributedShortcuts.length) {
      merged.shortcuts = cleanOrigin
        ? contributedShortcuts.map((item) => ({
            ...item,
            ...(typeof item.url === 'string' ? { url: resolveManifestUrl(item.url, basePath, cleanOrigin, cleanMain) } : {}),
            ...(Array.isArray(item.icons) ? { icons: resolveIconList(item.icons, basePath, cleanOrigin, cleanMain) } : {}),
          }))
        : contributedShortcuts
    }
  }

  if (Array.isArray(merged.file_handlers)) {
    merged.file_handlers = merged.file_handlers.map((item) => {
      if (!item || typeof item !== 'object' || Array.isArray(item)) return item
      const next = { ...item }
      if (typeof next.action === 'string') next.action = resolveManifestUrl(next.action, basePath, cleanOrigin, cleanMain)
      if (Array.isArray(next.icons)) next.icons = resolveIconList(next.icons, basePath, cleanOrigin, cleanMain)
      return next
    })
  }

  if (Array.isArray(merged.protocol_handlers)) {
    merged.protocol_handlers = merged.protocol_handlers.map((item) => {
      if (!item || typeof item !== 'object' || Array.isArray(item)) return item
      if (typeof item.url !== 'string') return { ...item }
      return { ...item, url: resolveManifestUrl(item.url, basePath, cleanOrigin, cleanMain) }
    })
  }

  if (merged.note_taking && typeof merged.note_taking === 'object' && !Array.isArray(merged.note_taking)) {
    if (typeof merged.note_taking.new_note_url === 'string') {
      const nextUrl = resolveManifestUrl(merged.note_taking.new_note_url, basePath, cleanOrigin, cleanMain)
      if (nextUrl !== merged.note_taking.new_note_url) {
        merged.note_taking = { ...merged.note_taking, new_note_url: nextUrl }
      }
    }
  }

  const defaults = defaultPluginIcons(pid, cleanOrigin)
  const resolvedIcons = Array.isArray(pluginManifest.icons)
    ? resolveIconList(pluginManifest.icons, basePath, cleanOrigin, cleanMain)
    : []
  const usableRaster = resolvedIcons.filter(isUsableRasterIcon)

  if (usableRaster.length === 0) {
    merged.icons = defaults
  } else {
    let hasAny192 = false
    let hasAny512 = false
    let hasMaskable192 = false
    let hasMaskable512 = false
    for (const icon of usableRaster) {
      const purposes = parseIconPurposes(icon.purpose)
      const sizes = parseIconSizes(icon.sizes)
      const maxDim = Math.max(...sizes)
      if (purposes.has('any')) {
        if (maxDim >= 192) hasAny192 = true
        if (maxDim >= 512) hasAny512 = true
      }
      if (purposes.has('maskable')) {
        if (maxDim >= 192) hasMaskable192 = true
        if (maxDim >= 512) hasMaskable512 = true
      }
    }
    const nextIcons = [...resolvedIcons]
    if (!hasAny192) nextIcons.push(defaults[0])
    if (!hasAny512) nextIcons.push(defaults[1])
    if (!hasMaskable192) nextIcons.push(defaults[2])
    if (!hasMaskable512) nextIcons.push(defaults[3])
    merged.icons = nextIcons
  }

  return merged
}

function pigmentFor(id) {
  let hash = 2166136261
  for (const ch of String(id || 'app')) hash = Math.imul(hash ^ ch.codePointAt(0), 16777619) >>> 0
  return TILE_PALETTE[hash % TILE_PALETTE.length]
}

function initialFor(name, id) {
  const raw = String(name || id || 'A').trim()
  const match = /[A-Za-z0-9]/.exec(raw)
  return (match ? match[0] : [...raw][0] || 'A').toUpperCase()
}

function xmlEscape(text) {
  return String(text)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&apos;')
}

export function buildLetterTileSvg({ name, id, size = 512, maskable = false } = {}) {
  const pigment = pigmentFor(id)
  const letter = xmlEscape(initialFor(name, id))
  const fontSize = Math.round(size * (maskable ? 0.42 : 0.48))
  const rx = maskable ? 0 : Math.round(size * 0.22)
  const y = Math.round(size * 0.53)
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}">`
    + `<rect width="${size}" height="${size}"${rx ? ` rx="${rx}"` : ''} fill="${pigment}"/>`
    + `<text x="${size / 2}" y="${y}" text-anchor="middle" dominant-baseline="central" font-family="system-ui, -apple-system, sans-serif" font-weight="700" font-size="${fontSize}" fill="#FFFBF5">${letter}</text>`
    + '</svg>'
}

export function buildIconSvg({
  iconBytes = null,
  iconMime = null,
  name = '',
  id = 'app',
  size = 512,
  maskable = false,
  backgroundColor = DEFAULT_LIGHT_GROUND,
} = {}) {
  const supported = iconBytes && iconBytes.length > 0 && ['image/svg+xml', 'image/png', 'image/jpeg', 'image/webp', 'image/gif'].includes(iconMime)
  if (!supported) {
    return buildLetterTileSvg({ name, id, size, maskable })
  }
  const b64 = Buffer.from(iconBytes).toString('base64')
  const bg = HEX_RE.test(backgroundColor || '') ? backgroundColor : DEFAULT_LIGHT_GROUND
  if (maskable) {
    // Android's adaptive icon safe zone is the central 80% circle (radius 40%).
    // Holding the plugin icon at 68% centered keeps rounded tiles inside it.
    const pad = Math.round(size * 0.16)
    const inner = size - 2 * pad
    return `<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}">`
      + `<rect width="${size}" height="${size}" fill="${bg}"/>`
      + `<image href="data:${iconMime};base64,${b64}" x="${pad}" y="${pad}" width="${inner}" height="${inner}" preserveAspectRatio="xMidYMid meet"/>`
      + '</svg>'
  }
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}">`
    + `<image href="data:${iconMime};base64,${b64}" width="${size}" height="${size}" preserveAspectRatio="xMidYMid meet"/>`
    + '</svg>'
}

export function isValidPng(buf, expectedSize = null) {
  if (!Buffer.isBuffer(buf) || buf.length < 24) return false
  if (!buf.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]))) return false
  if (buf.subarray(12, 16).toString('ascii') !== 'IHDR') return false
  if (expectedSize !== null) {
    const w = buf.readUInt32BE(16)
    const h = buf.readUInt32BE(20)
    if (w !== expectedSize || h !== expectedSize) return false
  }
  return true
}

function rasterizeWithRsvg(svgText, size, rsvgBin = 'rsvg-convert') {
  return new Promise((resolve, reject) => {
    const child = spawn(rsvgBin, ['-w', String(size), '-h', String(size), '-f', 'png'], {
      stdio: ['pipe', 'pipe', 'pipe'],
      env: { PATH: process.env.PATH, LANG: 'C.UTF-8' },
    })
    const out = []
    let outLen = 0
    const timer = setTimeout(() => {
      try { child.kill('SIGKILL') } catch {}
      reject(new Error('rsvg-convert timed out'))
    }, 5000)
    child.stdout.on('data', (chunk) => {
      outLen += chunk.length
      if (outLen > 4 * 1024 * 1024) {
        try { child.kill('SIGKILL') } catch {}
        return
      }
      out.push(chunk)
    })
    child.on('error', (err) => {
      clearTimeout(timer)
      reject(err)
    })
    child.on('close', (code) => {
      clearTimeout(timer)
      if (code !== 0) return reject(new Error(`rsvg-convert exited ${code}`))
      const buf = Buffer.concat(out)
      if (!isValidPng(buf, size)) return reject(new Error('rsvg-convert did not produce a valid PNG'))
      resolve(buf)
    })
    child.stdin.on('error', () => {})
    child.stdin.end(svgText, 'utf8')
  })
}

async function rasterizeWithChrome(svgText, size, { maskable = false, executable = 'chromium-headless-shell', oomScoreAdj = null } = {}) {
  const profile = await mkdtemp(path.join(os.tmpdir(), 'loam-icon-'))
  let child, timer, next = 0, buffered = '', failed = false
  const pending = new Map()
  const decoder = new StringDecoder('utf8')
  const fail = (err) => {
    failed = true
    for (const task of pending.values()) task.reject(err)
    pending.clear()
  }
  try {
    const env = { PATH: process.env.PATH, LANG: 'C.UTF-8', TMPDIR: profile, XDG_CACHE_HOME: profile, XDG_CONFIG_HOME: profile }
    for (const key of ['LD_LIBRARY_PATH', 'FONTCONFIG_PATH', 'FONTCONFIG_FILE']) if (process.env[key]) env[key] = process.env[key]
    const args = [
      '--headless', '--no-sandbox', '--disable-dev-shm-usage', '--hide-scrollbars', '--mute-audio',
      '--disable-background-networking', '--disable-component-update', '--disable-sync', '--disable-extensions',
      '--no-first-run', '--no-default-browser-check', `--user-data-dir=${profile}`,
      '--remote-debugging-pipe', 'about:blank',
    ]
    child = oomScoreAdj === null
      ? spawn(executable, args, { detached: true, stdio: ['ignore', 'ignore', 'ignore', 'pipe', 'pipe'], env })
      : spawn('choom', ['-n', String(oomScoreAdj), '--', executable, ...args], { detached: true, stdio: ['ignore', 'ignore', 'ignore', 'pipe', 'pipe'], env })
    child.on('error', () => fail(new Error('Icon rasteriser browser unavailable.')))
    child.on('exit', () => fail(new Error('Icon rasteriser browser ended.')))
    child.stdio[3].on('error', () => fail(new Error('Icon rasteriser pipe closed.')))
    child.stdio[4].on('error', () => fail(new Error('Icon rasteriser pipe closed.')))
    child.stdio[4].on('data', (chunk) => {
      buffered += decoder.write(chunk)
      let end
      while ((end = buffered.indexOf('\0')) >= 0) {
        const raw = buffered.slice(0, end)
        buffered = buffered.slice(end + 1)
        let msg
        try { msg = JSON.parse(raw) } catch { continue }
        if (msg.id) {
          const task = pending.get(msg.id)
          pending.delete(msg.id)
          if (msg.error) task?.reject(new Error('Icon rasteriser command failed.'))
          else task?.resolve(msg.result)
        }
      }
    })
    const command = (method, params = {}, sessionId) => new Promise((resolve, reject) => {
      if (failed) return reject(new Error('Icon rasteriser unavailable.'))
      const id = ++next
      pending.set(id, { resolve, reject })
      child.stdio[3].write(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }) + '\0', (err) => {
        if (err) fail(new Error('Icon rasteriser pipe closed.'))
      })
    })
    timer = setTimeout(() => fail(new Error('Icon rasteriser timed out.')), 10000)
    await command('Browser.getVersion')
    const { targetId } = await command('Target.createTarget', { url: 'about:blank' })
    const { sessionId } = await command('Target.attachToTarget', { targetId, flatten: true })
    const send = (method, params) => command(method, params, sessionId)
    await send('Page.enable')
    await send('Emulation.setDeviceMetricsOverride', { width: size, height: size, deviceScaleFactor: 1, mobile: false })
    if (!maskable) {
      await send('Emulation.setDefaultBackgroundColorOverride', { color: { r: 0, g: 0, b: 0, a: 0 } })
    }
    const html = `<!doctype html><html><head><style>html,body{margin:0;padding:0;width:${size}px;height:${size}px;overflow:hidden;background:transparent}img{display:block;width:${size}px;height:${size}px}</style></head><body><img src="data:image/svg+xml;base64,${Buffer.from(svgText, 'utf8').toString('base64')}"></body></html>`
    await send('Page.setDocumentContent', { frameId: targetId, html })
    await send('Runtime.evaluate', {
      expression: 'new Promise(r=>{const img=document.querySelector("img");if(!img||img.complete)return requestAnimationFrame(()=>requestAnimationFrame(r));img.onload=img.onerror=()=>requestAnimationFrame(()=>requestAnimationFrame(r));setTimeout(r,2000)})',
      awaitPromise: true,
    })
    const shot = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false })
    const buf = Buffer.from(shot.data, 'base64')
    if (!isValidPng(buf, size)) throw new Error('Chrome did not produce a valid PNG')
    return buf
  } finally {
    clearTimeout(timer)
    fail(new Error('Icon rasteriser finished.'))
    if (child?.pid) { try { process.kill(-child.pid, 'SIGKILL') } catch {} }
    await rm(profile, { recursive: true, force: true }).catch(() => {})
  }
}

export function createAppManifestIcons({
  publicDir,
  chrome = 'chromium-headless-shell',
  oomScoreAdj = null,
  rsvgBin = 'rsvg-convert',
  cacheMax = 64,
} = {}) {
  const cache = new Map()

  function remember(key, value) {
    cache.delete(key)
    cache.set(key, value)
    while (cache.size > cacheMax) {
      const oldest = cache.keys().next().value
      cache.delete(oldest)
    }
    return value
  }

  async function rasterize(svgText, size, maskable) {
    const key = createHash('sha256').update(`${size}:${maskable ? 1 : 0}:`).update(svgText).digest('hex')
    if (cache.has(key)) {
      const hit = cache.get(key)
      cache.delete(key)
      cache.set(key, hit)
      return hit
    }
    try {
      const buf = await rasterizeWithRsvg(svgText, size, rsvgBin)
      return remember(key, buf)
    } catch { /* Fall back to headless Chromium or bundled PNGs below. */ }
    if (chrome) {
      try {
        const buf = await rasterizeWithChrome(svgText, size, { maskable, executable: chrome, oomScoreAdj })
        return remember(key, buf)
      } catch { /* Fall back to bundled Loam PNG icons below. */ }
    }
    const bundledSize = size === 512 ? 512 : 192
    const fallbackName = maskable ? `icon-maskable-${bundledSize}.png` : `icon-${bundledSize}.png`
    return await readFile(path.join(publicDir, fallbackName))
  }

  return async function renderIcon({ iconBytes = null, name = '', id = 'app', size = 192, maskable = false, backgroundColor = DEFAULT_LIGHT_GROUND } = {}) {
    const mime = iconBytes && iconBytes.length > 0 ? iconType(iconBytes) : null
    const svg = buildIconSvg({ iconBytes, iconMime: mime, name, id, size, maskable, backgroundColor })
    try {
      return await rasterize(svg, size, maskable)
    } catch {
      // If a supplied icon failed to decode, fall back to a clean letter tile.
      const tileSvg = buildLetterTileSvg({ name, id, size, maskable })
      return await rasterize(tileSvg, size, maskable)
    }
  }
}
