// Theme assets stay inside their package, including installed Yours themes.
const IMAGE_PATH = /^(?:[a-zA-Z0-9_-]+\/)*[a-zA-Z0-9_-]+\.(?:webp|avif|jpe?g|png)$/i
const SLUG = /^[a-z][a-z0-9-]{0,47}$/
const THEME_ID = /^[a-z][a-z0-9-]*$/
const UPDATE_ICON_WHEN_MAX = 8
const UPDATE_ICON_ARRIVAL_MIN_MS = 200
const UPDATE_ICON_ARRIVAL_MAX_MS = 5000
const UPDATE_ICON_ARRIVAL_DEFAULT_MS = 1500

export function themeImage(manifest) {
  if (manifest.image == null) {
    if (manifest.image_dark != null || manifest.image_position_dark != null) throw new Error('A dark theme image needs a default image.')
    return {}
  }
  const image = value => {
    if (typeof value !== 'string' || !IMAGE_PATH.test(value)) {
      throw new Error('Theme image must be a relative image path inside the theme folder.')
    }
    return value
  }
  const position = value => {
    if (typeof value !== 'string' || !/^\d{1,3}(?:\.\d+)?% \d{1,3}(?:\.\d+)?%$/.test(value) || value.split(' ').some(v => parseFloat(v) > 100)) {
      throw new Error('Theme image_position must be two percentages between 0% and 100%.')
    }
    return value
  }
  return { image: image(manifest.image), image_position: position(manifest.image_position ?? '50% 50%'),
    ...(manifest.image_dark != null ? { image_dark: image(manifest.image_dark) } : {}),
    ...(manifest.image_position_dark != null ? { image_position_dark: position(manifest.image_position_dark) } : {}) }
}

export function themeImageURL(theme, mode = 'light') {
  if (!theme.image) return null
  const metadata = themeImage(theme), image = mode === 'dark' ? metadata.image_dark ?? metadata.image : metadata.image
  if (!THEME_ID.test(theme.id)) throw new Error('Invalid theme image id.')
  return theme.layer === 'yours' ? `/api/plugins/${theme.id}/files/${image}` : `/themes/${theme.id}/${image}`
}

export function themeImagePosition(theme, mode = 'light') {
  const metadata = themeImage(theme)
  return (mode === 'dark' ? metadata.image_position_dark : null) ?? metadata.image_position ?? '50% 50%'
}

// Optional theme-supplied post-update icon (2026-12-05). A malformed field is
// dropped rather than failing the whole theme so Appearance stays safe and the
// banner falls back to the default sprout.
export function themeUpdateIcon(manifest) {
  const raw = manifest?.update_icon
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {}
  if (typeof raw.still !== 'string' || !IMAGE_PATH.test(raw.still)) return {}
  const out = { still: raw.still }
  if (raw.loop != null) {
    if (typeof raw.loop !== 'string' || !IMAGE_PATH.test(raw.loop)) return {}
    out.loop = raw.loop
  }
  if (raw.arrival != null) {
    if (typeof raw.arrival !== 'string' || !IMAGE_PATH.test(raw.arrival)) return {}
    out.arrival = raw.arrival
  }
  if (raw.arrival_ms != null) {
    if (!Number.isInteger(raw.arrival_ms) || raw.arrival_ms < UPDATE_ICON_ARRIVAL_MIN_MS || raw.arrival_ms > UPDATE_ICON_ARRIVAL_MAX_MS) return {}
    out.arrival_ms = raw.arrival_ms
  }
  if (raw.when != null) {
    if (typeof raw.when !== 'object' || Array.isArray(raw.when)) return {}
    const entries = Object.entries(raw.when)
    if (!entries.length || entries.length > UPDATE_ICON_WHEN_MAX) return {}
    const when = {}
    for (const [opt, choice] of entries) {
      if (typeof opt !== 'string' || !SLUG.test(opt) || typeof choice !== 'string' || !SLUG.test(choice)) return {}
      when[opt] = choice
    }
    out.when = when
  }
  return { update_icon: out }
}

export function themeUpdateIconURLs(theme) {
  if (!theme || typeof theme.id !== 'string' || !THEME_ID.test(theme.id)) return null
  const icon = themeUpdateIcon(theme).update_icon
  if (!icon) return null
  const base = theme.layer === 'yours' ? `/api/plugins/${theme.id}/files/` : `/themes/${theme.id}/`
  const still = `${base}${icon.still}`
  return {
    id: theme.id,
    still,
    loop: icon.loop ? `${base}${icon.loop}` : still,
    arrival: icon.arrival ? `${base}${icon.arrival}` : null,
    arrivalMs: icon.arrival_ms ?? UPDATE_ICON_ARRIVAL_DEFAULT_MS,
    ...(icon.when ? { when: icon.when } : {}),
  }
}
