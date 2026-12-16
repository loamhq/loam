// Merge Loam's own shortcuts and enabled plugins' `contributes["web.shortcut"]`
// entries into `/manifest.webmanifest` (Loam's icon) and each app plugin's own
// `/app-manifests/<id>/manifest.webmanifest` (scope `/x/<id>/`).
//
// Android launchers show up to 4 shortcuts per installed app; desktop Chromium
// (Windows Jump Lists, macOS Dock, Linux) supports up to 10. Each shortcut
// carries 96x96 and 192x192 PNG icons (`purpose: "any"`) rasterised from the
// shortcut's declared icon or its plugin's icon (or Loam's own glyph icons).

const PLUGIN_ID = /^[a-z][a-z0-9-]*$/
const SHORTCUT_ID = /^[a-z][a-z0-9-]{0,30}$/
const SHORTCUT_ICON_BASE = /^\/shortcut-icons\/(?:loam\/[a-z][a-z0-9-]{0,30}|plugin\/[a-z][a-z0-9-]*\/[a-z][a-z0-9-]{0,30})$/

// Android launchers show at most 4 shortcuts; desktop Chromium shows up to 10.
export const SHORTCUTS_MAX = 4
export const DESKTOP_SHORTCUTS_MAX = 10

export const CORE_SHORTCUTS = Object.freeze([
  Object.freeze({
    key: 'loam.new-thread',
    source: 'loam',
    id: 'new-thread',
    name: 'New thread',
    short_name: 'New thread',
    description: 'Start a new chat',
    url: '/?shortcut=loam.new-thread',
    icon_base: '/shortcut-icons/loam/new-thread',
  }),
])

function line(value, most) {
  if (typeof value !== 'string') return null
  const said = value.trim()
  return said && said.length <= most && !/[\u0000-\u001f]/.test(said) ? said : null
}

export function shortcutUrl(pluginId, id) {
  return `/?shortcut=${encodeURIComponent(`${pluginId}.${id}`)}`
}

export function appShortcutUrl(pluginId, id) {
  return `/x/${encodeURIComponent(pluginId)}/?shortcut=${encodeURIComponent(`${pluginId}.${id}`)}`
}

export function shortcutIcons(iconBase) {
  if (typeof iconBase !== 'string' || !SHORTCUT_ICON_BASE.test(iconBase)) return []
  return [
    { src: `${iconBase}-96.png`, sizes: '96x96', type: 'image/png', purpose: 'any' },
    { src: `${iconBase}-192.png`, sizes: '192x192', type: 'image/png', purpose: 'any' },
  ]
}

function pluginPage(pluginId, url) {
  if (typeof url !== 'string' || url.length > 200) return null
  const prefix = `/x/${pluginId}/`
  if (!url.startsWith(prefix)) return null
  if (url === prefix) return url
  const segments = url.slice(prefix.length).replace(/\/$/, '').split('/')
  return segments.every(part => part && !/[^A-Za-z0-9._~-]/.test(part)
    && part !== '.' && part !== '..') ? url : null
}

function validHostUrl(url) {
  if (typeof url !== 'string' || url.length > 260 || !url.startsWith('/') || url.startsWith('//')) return false
  return !/[\u0000-\u001f\s\\]/.test(url)
}

function rawEntriesOf(row) {
  if (Array.isArray(row?.active_shortcuts)) return row.active_shortcuts
  return Array.isArray(row?.contributes?.['web.shortcut']) ? row.contributes['web.shortcut'] : []
}

function pluginTier(row) {
  if (row.layer === 'shipped') return 1
  if (Array.isArray(row.kind) && row.kind.includes('app')) return 3
  return 2
}

// Shortcuts for an installable app plugin's OWN manifest (scope `/x/<id>/`).
export function extractAppShortcuts(plugin) {
  if (!plugin || typeof plugin !== 'object' || typeof plugin.id !== 'string' || !PLUGIN_ID.test(plugin.id)) return []
  if (plugin.effective !== true || plugin.on !== true || plugin.broken) return []
  const out = []
  const seen = new Set()
  for (const entry of rawEntriesOf(plugin)) {
    if (out.length >= SHORTCUTS_MAX) break
    if (!entry || typeof entry !== 'object' || typeof entry.id !== 'string' || !SHORTCUT_ID.test(entry.id)) continue
    if (seen.has(entry.id)) continue
    const name = line(entry.name, 60)
    if (!name) continue
    const url = entry.url === undefined ? appShortcutUrl(plugin.id, entry.id) : pluginPage(plugin.id, entry.url)
    if (!url) continue
    seen.add(entry.id)
    const shortcut = {
      name,
      url,
      icons: shortcutIcons(`/shortcut-icons/plugin/${plugin.id}/${entry.id}`),
    }
    const short = line(entry.short_name, 30)
    if (short) shortcut.short_name = short
    const description = line(entry.description, 160)
    if (description) shortcut.description = description
    out.push(shortcut)
  }
  return out
}

// Fallback extraction for Loam's own manifest when `/v1/settings/shortcuts` is
// unavailable (e.g. an older broker or minimal test stub).
export function extractShortcuts(plugins, { includeCore = false, limit = SHORTCUTS_MAX } = {}) {
  const cap = Math.max(0, Math.min(DESKTOP_SHORTCUTS_MAX, Number(limit) || SHORTCUTS_MAX))
  const out = []
  if (includeCore) {
    for (const core of CORE_SHORTCUTS) {
      if (out.length >= cap) return out
      out.push({
        name: core.name,
        short_name: core.short_name,
        description: core.description,
        url: core.url,
        icons: shortcutIcons(core.icon_base),
      })
    }
  }
  if (!Array.isArray(plugins)) return out
  const rows = plugins
    .filter(row => row && typeof row === 'object' && typeof row.id === 'string' && PLUGIN_ID.test(row.id)
      && row.effective === true && row.on === true && !row.broken
      && rawEntriesOf(row).length > 0)
    .sort((a, b) => pluginTier(a) - pluginTier(b) || a.id.localeCompare(b.id))
  for (const row of rows) {
    const isApp = Array.isArray(row.kind) && row.kind.includes('app')
    const hasPageMain = Boolean(row.has?.page_main)
    const seen = new Set()
    for (const entry of rawEntriesOf(row)) {
      if (out.length >= cap) return out
      if (!entry || typeof entry !== 'object' || typeof entry.id !== 'string' || !SHORTCUT_ID.test(entry.id)) continue
      if (seen.has(entry.id)) continue
      const name = line(entry.name, 60)
      if (!name) continue
      const url = entry.url === undefined
        ? (isApp && !hasPageMain ? appShortcutUrl(row.id, entry.id) : shortcutUrl(row.id, entry.id))
        : pluginPage(row.id, entry.url)
      if (!url) continue
      seen.add(entry.id)
      const shortcut = {
        name,
        url,
        icons: shortcutIcons(`/shortcut-icons/plugin/${row.id}/${entry.id}`),
      }
      const short = line(entry.short_name, 30)
      if (short) shortcut.short_name = short
      const description = line(entry.description, 160)
      if (description) shortcut.description = description
      out.push(shortcut)
    }
  }
  return out
}

// Build manifest `shortcuts` directly from broker `GET /v1/settings/shortcuts`.
export function shortcutsFromHostSettings(settings) {
  if (!settings || typeof settings !== 'object' || !Array.isArray(settings.shortcuts)) return null
  const out = []
  for (const entry of settings.shortcuts) {
    if (out.length >= DESKTOP_SHORTCUTS_MAX) break
    if (!entry || typeof entry !== 'object' || entry.on !== true) continue
    const name = line(entry.name, 60)
    if (!name || !validHostUrl(entry.url)) continue
    const icons = shortcutIcons(entry.icon_base)
    const shortcut = {
      name,
      url: entry.url,
      ...(icons.length ? { icons } : {}),
    }
    const short = line(entry.short_name, 30)
    if (short) shortcut.short_name = short
    const description = line(entry.description, 160)
    if (description) shortcut.description = description
    out.push(shortcut)
  }
  return out
}

// Merge shortcuts into a manifest, keeping each shortcut's own icons and
// falling back to the app's own 192px non-maskable icon only when none were set.
export function mergeShortcuts(baseManifest, shortcuts) {
  const base = { ...baseManifest }
  if (!Array.isArray(shortcuts) || shortcuts.length === 0) return base
  const fallbackIcons = (base.icons ?? []).filter(icon => icon?.purpose !== 'maskable' && icon?.sizes === '192x192').slice(0, 1)
  return {
    ...base,
    shortcuts: shortcuts.map(s => {
      if (Array.isArray(s.icons) && s.icons.length > 0) return { ...s }
      return { ...s, ...(fallbackIcons.length ? { icons: fallbackIcons } : {}) }
    }),
  }
}
