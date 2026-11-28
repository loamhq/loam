// Merge enabled plugins' `contributes["web.share_target"]` entries into Loam's
// single PWA Web Share Target (`/_share`), and expose the normalized target
// metadata to the Service Worker and chooser page (`/api/share-targets`).

const PLUGIN_ID = /^[a-z][a-z0-9-]*$/
const SHARE_MIME = /^(?:\*\/\*|[a-z0-9!#$&^_.+-]+\/(?:\*|[a-z0-9!#$&^_.+-]+))$/
const SHARE_EXT = /^\.[a-z0-9][a-z0-9._-]{0,15}$/
const SHARE_FIELD = /^[A-Za-z0-9_.-]{1,64}$/

export const SHARE_ACTION = '/_share'

function safeRelPath(value) {
  if (typeof value !== 'string' || !value || value.length > 200 || !value.startsWith('/')) return false
  if (value.startsWith('//')) return false
  for (let i = 0; i < value.length; i++) {
    const code = value.charCodeAt(i)
    if (code <= 32 || value[i] === '\\') return false
  }
  const pathPart = value.split('#', 1)[0].split('?', 1)[0]
  if (pathPart.includes('//')) return false
  return !pathPart.split('/').includes('..')
}

function safeIconPath(value) {
  if (typeof value !== 'string' || !value || value.startsWith('/') || value.includes('\\')) return false
  return !value.split('/').some(part => !part || part === '.' || part === '..')
}

function normalizeAccept(raw) {
  if (!Array.isArray(raw)) return []
  const out = []
  const seen = new Set()
  for (const item of raw) {
    if (typeof item !== 'string') continue
    const norm = item.trim().toLowerCase()
    if (!SHARE_MIME.test(norm) && !SHARE_EXT.test(norm)) continue
    if (!seen.has(norm)) {
      seen.add(norm)
      out.push(norm)
    }
  }
  return out
}

export function extractShareTargets(plugins) {
  if (!Array.isArray(plugins)) return []
  const active = plugins
    .filter(row =>
      row && typeof row === 'object'
      && typeof row.id === 'string' && PLUGIN_ID.test(row.id)
      && row.effective === true
      && row.on === true
      && !row.broken
      && row.switch === 'plugin'
      && row.has?.server === true
      && Array.isArray(row.contributes?.['web.share_target']),
    )
    .sort((a, b) => a.id.localeCompare(b.id))

  const targets = []
  for (const row of active) {
    const prefix = `/x/${encodeURIComponent(row.id)}`
    const icon = safeIconPath(row.icon)
      ? `/api/plugins/${encodeURIComponent(row.id)}/files/${row.icon.split('/').map(encodeURIComponent).join('/')}`
      : null
    const entries = row.contributes['web.share_target']
    for (let i = 0; i < entries.length; i++) {
      const entry = entries[i]
      if (!entry || typeof entry !== 'object') continue
      if (!safeRelPath(entry.endpoint)) continue
      const accept = normalizeAccept(entry.accept)
      const acceptsText = entry.accepts_text === true
      if (accept.length === 0 && !acceptsText) continue
      const field = typeof entry.field === 'string' && SHARE_FIELD.test(entry.field) ? entry.field : 'file'
      const redirectRel = safeRelPath(entry.redirect) ? entry.redirect : '/'
      const errorRedirectRel = safeRelPath(entry.error_redirect) ? entry.error_redirect : null
      const label = typeof entry.label === 'string' && entry.label.trim()
        ? entry.label.trim()
        : (typeof row.name === 'string' && row.name.trim() ? row.name.trim() : row.id)
      const description = typeof entry.description === 'string' && entry.description.trim()
        ? entry.description.trim()
        : ''
      targets.push({
        id: `${row.id}:${i}`,
        pluginId: row.id,
        pluginName: typeof row.name === 'string' && row.name.trim() ? row.name.trim() : row.id,
        label,
        description,
        icon,
        endpoint: `${prefix}${entry.endpoint}`,
        field,
        accept,
        acceptsText,
        multiple: entry.multiple === true,
        redirect: `${prefix}${redirectRel}`,
        errorRedirect: errorRedirectRel ? `${prefix}${errorRedirectRel}` : null,
      })
    }
  }
  return targets
}

export function mergeManifest(baseManifest, targets) {
  const base = { ...baseManifest }
  if (!Array.isArray(targets) || targets.length === 0) return base

  const accept = []
  const seen = new Set()
  let acceptsText = false
  for (const target of targets) {
    if (target.acceptsText) acceptsText = true
    for (const token of target.accept ?? []) {
      if (!seen.has(token)) {
        seen.add(token)
        accept.push(token)
      }
    }
  }
  if (accept.length === 0 && !acceptsText) return base

  const params = {}
  if (acceptsText) {
    params.title = 'title'
    params.text = 'text'
    params.url = 'url'
  }
  if (accept.length > 0) {
    params.files = [{ name: 'files', accept }]
  }

  return {
    ...base,
    share_target: {
      action: SHARE_ACTION,
      method: 'POST',
      enctype: 'multipart/form-data',
      params,
    },
  }
}
