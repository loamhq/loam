import { h, icon } from './ui.js'
import { askAgentButton, pickDefaultAgent } from './error-handoff.js'
import { themeUpdateIconURLs } from './theme-image.js'

const MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const FILES_SHOW_ME_ROOTS = new Set(['vault', 'spaces', 'loam'])

export function resolveWhatsNewAgent({ agents = [], catalog = [], attentionPersona = null } = {}) {
  const activeOf = list => (Array.isArray(list) ? list : []).filter(a => a && !a.archived && typeof a.id === 'string' && a.id)
  const fromAgents = activeOf(agents)
  const list = fromAgents.length ? fromAgents : activeOf(catalog)
  return pickDefaultAgent(list, attentionPersona)?.id ?? null
}

export function createWhatsNewActions({
  getAgents = () => [],
  getCatalog = () => [],
  getAttentionPersona = () => null,
  isAgentsReady = () => true,
  loadAgents = null,
  closeSheet = () => {},
  leaveModal = () => {},
  goSettings = () => {},
  openPlace = () => {},
  browseFiles = () => {},
  openMarket = () => {},
  createThread = () => {},
  schedule = () => {},
} = {}) {
  const pickAgent = () => resolveWhatsNewAgent({
    agents: getAgents(),
    catalog: getCatalog(),
    attentionPersona: getAttentionPersona(),
  })

  function openAgentThread(options = {}) {
    const start = (persona) => {
      closeSheet()
      leaveModal()
      openPlace('chats')
      createThread(persona, options)
      schedule()
    }
    const immediate = pickAgent()
    if (immediate || isAgentsReady() || typeof loadAgents !== 'function') {
      start(immediate)
      return
    }
    return Promise.resolve(loadAgents()).catch(() => {}).then(() => {
      start(pickAgent())
    })
  }

  function showMe(target) {
    if (typeof target !== 'string') return false
    const clean = target.trim()
    if (!clean) return false
    if (clean.startsWith('settings:')) {
      const section = clean.slice('settings:'.length).trim()
      if (!section) return false
      goSettings(section)
      return true
    }
    if (clean === 'chat:new') {
      openAgentThread()
      return true
    }
    if (clean === 'files' || clean.startsWith('files:')) {
      const root = clean === 'files' ? 'vault' : clean.slice('files:'.length).trim()
      if (!FILES_SHOW_ME_ROOTS.has(root)) return false
      closeSheet()
      leaveModal()
      browseFiles(root, '')
      return true
    }
    if (clean === 'apps') {
      closeSheet()
      leaveModal()
      openPlace('apps')
      return true
    }
    if (clean === 'market') {
      openMarket()
      return true
    }
    return false
  }

  function askAgent(prompt) {
    if (typeof prompt !== 'string' || !prompt.trim()) return false
    openAgentThread({ draft: prompt.trim() })
    return true
  }

  return { showMe, askAgent, pickAgent }
}

// Default rendered 3D sprout icon (growing from a small block of loam).
// Themes that declare `update_icon` in PLUGIN.md override this when any
// optional `when` option conditions match; everything else gets the sprout.
export const DEFAULT_UPDATE_ICON = Object.freeze({
  id: 'default',
  still: '/assets/update-icon/sprout-still.webp',
  loop: '/assets/update-icon/sprout-loop.webp',
  arrival: '/assets/update-icon/sprout-arrival.webp',
  arrivalMs: 4000,
})

function iconSpecKey(spec) {
  return `${spec.id}|${spec.still}|${spec.loop}|${spec.arrival ?? ''}|${spec.arrivalMs ?? 1500}`
}

function withPlayQuery(url, seq) {
  if (!url) return ''
  const sep = url.includes('?') ? '&' : '?'
  return `${url}${sep}play=${seq}`
}

// Resolve the effective update icon for the active theme (including a Market
// theme being tried via `theme.trying`) and its current option values.
export function resolveUpdateIcon(theme) {
  const installed = Array.isArray(theme?.installed) ? theme.installed : []
  const value = theme?.value ?? null
  const lookId = theme?.trying ?? value?.theme ?? null
  if (!lookId || typeof lookId !== 'string') return DEFAULT_UPDATE_ICON
  const manifest = installed.find(t => t?.id === lookId)
  if (!manifest) return DEFAULT_UPDATE_ICON
  const candidate = themeUpdateIconURLs(manifest)
  if (!candidate) return DEFAULT_UPDATE_ICON
  if (candidate.when) {
    const chosen = value?.options?.[lookId] ?? {}
    for (const [optId, wanted] of Object.entries(candidate.when)) {
      const effective = chosen[optId] ?? manifest.options?.find(o => o.id === optId)?.default ?? null
      if (effective !== wanted) return DEFAULT_UPDATE_ICON
    }
  }
  return {
    id: candidate.id,
    still: candidate.still,
    loop: candidate.loop,
    arrival: candidate.arrival,
    arrivalMs: candidate.arrivalMs,
  }
}

export function formatReleaseDate(isoDay) {
  if (typeof isoDay !== 'string') return ''
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(isoDay.trim())
  if (!match) return ''
  const year = Number(match[1])
  const month = Number(match[2])
  const day = Number(match[3])
  if (month < 1 || month > 12 || day < 1 || day > 31) return ''
  return `${MONTH_NAMES[month - 1]} ${day}, ${year}`
}

function safeExternalHref(raw) {
  if (typeof raw !== 'string') return null
  try {
    const url = new URL(raw.trim())
    return url.protocol === 'https:' || url.protocol === 'http:' ? url.href : null
  } catch {
    return null
  }
}

const IMAGE_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.(?:png|webp|jpe?g)$/i

export function releaseImageSrc(name) {
  if (typeof name !== 'string') return null
  const clean = name.trim()
  if (!IMAGE_NAME_RE.test(clean)) return null
  return `/api/update/releases/image/${encodeURIComponent(clean)}`
}

// Render inline Markdown (**bold**, `code`, [label](https://...)) into safe DOM
// nodes without innerHTML.
export function renderInlineMarkdown(text) {
  const input = String(text ?? '')
  if (!input) return []
  const out = []
  const tokenRe = /(\*\*([^*]+?)\*\*|`([^`]+?)`|\[([^\]]+?)\]\(((?:[^()\s]|\([^()\s]*\))+)\))/g
  let last = 0
  let match
  while ((match = tokenRe.exec(input)) !== null) {
    if (match.index > last) out.push(input.slice(last, match.index))
    if (match[2] !== undefined) {
      out.push(h('strong', {}, ...renderInlineMarkdown(match[2])))
    } else if (match[3] !== undefined) {
      out.push(h('code', { class: 'whats-new-code', text: match[3] }))
    } else if (match[4] !== undefined) {
      const href = safeExternalHref(match[5])
      if (href) {
        out.push(h('a', {
          class: 'quietlink',
          href,
          target: '_blank',
          rel: 'noopener noreferrer',
          text: match[4],
        }))
      } else {
        out.push(match[4])
      }
    }
    last = tokenRe.lastIndex
  }
  if (last < input.length) out.push(input.slice(last))
  return out
}

// Build a CSP-safe rendered 3D update icon element (zero inline style
// attributes). In `still` mode (e.g. prefers-reduced-motion), renders only the
// static frame; otherwise mounts the one-shot arrival WebP (with an instance
// `?play=N` query so every fresh arrival starts at frame 0) above the
// preloaded continuous loop WebP and crossfades cleanly when arrival finishes.
export function updateBannerGlyph(spec = DEFAULT_UPDATE_ICON, {
  phase = 'still',
  playSeq = 1,
  slot = 'banner',
  size = 56,
  className = '',
  onArrivalLoad = null,
  onLoopLoad = null,
  onError = null,
} = {}) {
  const active = spec && typeof spec === 'object' && spec.still ? spec : DEFAULT_UPDATE_ICON
  const stageClass = className ? `wn-icon-stage ${className}` : 'wn-icon-stage'
  const common = {
    alt: '',
    width: String(size),
    height: String(size),
    decoding: 'async',
    draggable: 'false',
    'aria-hidden': 'true',
  }
  if (phase === 'still' || !active.arrival && active.loop === active.still) {
    return h('span', {
      class: stageClass,
      key: `wn-icon:${slot}`,
      'data-update-icon': active.id,
      'data-phase': 'still',
      'aria-hidden': 'true',
    },
      h('img', {
        ...common,
        class: 'wn-icon-img wn-icon-still',
        key: `still:${active.still}`,
        src: active.still,
        ...(onError ? { onerror: onError } : {}),
      }))
  }
  if (!active.arrival) {
    return h('span', {
      class: stageClass,
      key: `wn-icon:${slot}`,
      'data-update-icon': active.id,
      'data-phase': 'loop',
      'aria-hidden': 'true',
    },
      h('img', {
        ...common,
        class: 'wn-icon-img wn-icon-loop',
        key: `loop:${active.loop}`,
        src: active.loop,
        ...(onLoopLoad ? { onload: onLoopLoad } : {}),
        ...(onError ? { onerror: onError } : {}),
      }))
  }
  const effectivePhase = phase === 'loop' ? 'loop' : 'arrival'
  return h('span', {
    class: stageClass,
    key: `wn-icon:${slot}`,
    'data-update-icon': active.id,
    'data-phase': effectivePhase,
    'aria-hidden': 'true',
  },
    h('img', {
      ...common,
      class: 'wn-icon-img wn-icon-loop',
      key: `loop:${active.loop}`,
      src: active.loop,
      ...(onLoopLoad ? { onload: onLoopLoad } : {}),
      ...(onError ? { onerror: onError } : {}),
    }),
    h('img', {
      ...common,
      class: 'wn-icon-img wn-icon-arrival',
      key: `arrival:${active.arrival}:${playSeq}`,
      src: withPlayQuery(active.arrival, playSeq),
      ...(onArrivalLoad ? { onload: onArrivalLoad } : {}),
      ...(onError ? { onerror: onError } : {}),
    }))
}

export function createWhatsNew({
  api,
  theme = null,
  reducedMotion = null,
  changed,
  openSettings,
  showMe = null,
  askAgent = null,
}) {
  const st = {
    data: null,
    loading: false,
    loaded: false,
    error: '',
    dismissedVersion: null,
    seenInFlight: null,
  }
  let loadPromise = null
  let nextPlaySeq = 0
  const motionQuery = reducedMotion ?? globalThis.matchMedia?.('(prefers-reduced-motion: reduce)') ?? null
  const isReducedMotion = () => Boolean(motionQuery?.matches)

  const makeSlot = name => ({
    name,
    specKey: null,
    versionKey: null,
    phase: 'still',
    playSeq: 0,
    timer: null,
    safetyTimer: null,
    timerDone: false,
    arrivalLoaded: false,
    loopLoaded: false,
    fallback: false,
  })
  const slots = {
    banner: makeSlot('banner'),
    settings: makeSlot('settings'),
  }

  function clearSlotTimers(slot) {
    if (slot.timer) { clearTimeout(slot.timer); slot.timer = null }
    if (slot.safetyTimer) { clearTimeout(slot.safetyTimer); slot.safetyTimer = null }
  }

  function effectiveSpec(slot) {
    const raw = resolveUpdateIcon(theme)
    const key = iconSpecKey(raw)
    const specChanged = slot.specKey !== key
    if (specChanged) {
      slot.specKey = key
      slot.fallback = false
    }
    return { spec: slot.fallback ? DEFAULT_UPDATE_ICON : raw, specChanged }
  }

  function finishArrival(slot, seq) {
    if (slot.playSeq !== seq || slot.phase !== 'arrival') return
    slot.timerDone = true
    if (slot.loopLoaded) {
      clearSlotTimers(slot)
      slot.phase = 'loop'
      changed()
    }
  }

  function armArrivalTimer(slot, seq, arrivalMs) {
    if (slot.playSeq !== seq || slot.phase !== 'arrival' || slot.timer) return
    const delay = Number.isInteger(arrivalMs) && arrivalMs > 0 ? arrivalMs : 1500
    slot.timer = setTimeout(() => {
      slot.timer = null
      finishArrival(slot, seq)
    }, delay)
    slot.timer.unref?.()
  }

  function startSlot(slot, spec) {
    clearSlotTimers(slot)
    slot.timerDone = false
    slot.arrivalLoaded = false
    slot.loopLoaded = false
    if (isReducedMotion()) {
      slot.phase = 'still'
      return
    }
    if (!spec.arrival) {
      slot.phase = spec.loop === spec.still ? 'still' : 'loop'
      return
    }
    const seq = ++nextPlaySeq
    slot.playSeq = seq
    slot.phase = 'arrival'
    // Safety transition in case a cached/stalled decode never raises `load`.
    const delay = Number.isInteger(spec.arrivalMs) && spec.arrivalMs > 0 ? spec.arrivalMs : 1500
    slot.safetyTimer = setTimeout(() => {
      slot.safetyTimer = null
      if (slot.playSeq !== seq || slot.phase !== 'arrival') return
      slot.loopLoaded = true
      finishArrival(slot, seq)
    }, delay + 1800)
    slot.safetyTimer.unref?.()
  }

  function renderIconSlot(name, { size = 56, className = '', versionKey = null } = {}) {
    const slot = slots[name]
    const { spec, specChanged } = effectiveSpec(slot)
    const versionChanged = versionKey !== null && slot.versionKey !== versionKey
    if (versionChanged) slot.versionKey = versionKey
    const reduced = isReducedMotion()
    if (specChanged || versionChanged || (reduced && slot.phase !== 'still') || (!reduced && slot.phase === 'still' && (spec.arrival || spec.loop !== spec.still))) {
      startSlot(slot, spec)
    }
    const seq = slot.playSeq
    return updateBannerGlyph(spec, {
      slot: name,
      size,
      className,
      phase: reduced ? 'still' : slot.phase,
      playSeq: seq,
      onArrivalLoad: () => {
        if (slot.playSeq !== seq) return
        slot.arrivalLoaded = true
        armArrivalTimer(slot, seq, spec.arrivalMs)
      },
      onLoopLoad: () => {
        if (slot.playSeq !== seq) return
        slot.loopLoaded = true
        if (slot.timerDone && slot.phase === 'arrival') {
          clearSlotTimers(slot)
          slot.phase = 'loop'
          changed()
        }
      },
      onError: spec.id !== DEFAULT_UPDATE_ICON.id
        ? () => {
            if (slot.fallback) return
            slot.fallback = true
            startSlot(slot, DEFAULT_UPDATE_ICON)
            changed()
          }
        : null,
    })
  }

  function replaySlot(name) {
    const slot = slots[name]
    if (!slot) return
    const { spec } = effectiveSpec(slot)
    startSlot(slot, spec)
  }

  motionQuery?.addEventListener?.('change', () => {
    for (const slot of Object.values(slots)) {
      if (slot.specKey !== null) {
        const { spec } = effectiveSpec(slot)
        startSlot(slot, spec)
      }
    }
    changed()
  })

  function activeBanner() {
    const banner = st.data?.banner ?? null
    if (!banner?.version) return null
    if (st.dismissedVersion && st.dismissedVersion === banner.version) return null
    return banner
  }

  async function load({ quiet = false } = {}) {
    if (loadPromise) return loadPromise
    st.loading = true
    if (!quiet) st.error = ''
    loadPromise = (async () => {
      try {
        const next = await api('GET', '/update/releases')
        st.data = next && typeof next === 'object' ? next : null
        st.loaded = true
        st.error = ''
        if (st.data?.banner?.version && st.dismissedVersion === st.data.banner.version) {
          st.data = { ...st.data, banner: null }
        }
      } catch (err) {
        if (!quiet) {
          st.error = [404, 405].includes(err?.status)
            ? 'Release notes aren’t available on this server yet.'
            : (err?.message || 'Couldn’t load release notes.')
        }
      } finally {
        st.loading = false
        loadPromise = null
        changed()
      }
      return st.data
    })()
    return loadPromise
  }

  async function markSeen(reason = 'opened', version = null) {
    const target = version || st.data?.banner?.version || st.data?.current_version || null
    if (!target) return
    st.dismissedVersion = target
    if (st.data?.banner?.version === target) {
      st.data = { ...st.data, banner: null, seen_version: target }
    }
    changed()
    if (st.seenInFlight === `${target}:${reason}`) return
    st.seenInFlight = `${target}:${reason}`
    try {
      const updated = await api('POST', '/update/releases/seen', { version: target, reason })
      if (updated && typeof updated === 'object') {
        st.data = updated
        st.loaded = true
      }
    } catch {
      // Keep the banner dismissed locally; next focus/load reconciles with host.
    } finally {
      if (st.seenInFlight === `${target}:${reason}`) st.seenInFlight = null
      changed()
    }
  }

  async function opened() {
    replaySlot('settings')
    changed()
    if (!st.loaded) await load({ quiet: false })
    const banner = activeBanner()
    if (banner?.version) {
      await markSeen('opened', banner.version)
    }
  }

  function applyEvent(event) {
    if (!event || event.type !== 'update.whats_new') return
    if (!st.data) {
      load({ quiet: true })
      return
    }
    const nextBanner = event.banner && typeof event.banner === 'object' ? event.banner : null
    const nextSeen = typeof event.seen_version === 'string' ? event.seen_version : st.data.seen_version
    if (!nextBanner) st.dismissedVersion = nextSeen || st.dismissedVersion
    else st.dismissedVersion = null
    st.data = { ...st.data, seen_version: nextSeen, banner: nextBanner }
    changed()
  }

  function summary() {
    const version = st.data?.current_version
    return version ? `Loam ${version}` : 'Release notes'
  }

  function bannerView() {
    const banner = activeBanner()
    if (!banner) {
      if (slots.banner.versionKey !== null) {
        clearSlotTimers(slots.banner)
        slots.banner.versionKey = null
      }
      return null
    }
    return h('div', {
      class: 'update-banner',
      key: `update-banner:${banner.version}`,
      role: 'region',
      'aria-label': `Loam updated to ${banner.version}`,
    },
      h('button', {
        type: 'button',
        class: 'update-banner-main',
        'aria-label': `Loam updated to ${banner.version}. See what’s new`,
        onclick: () => {
          openSettings?.('whats-new')
        },
      },
        h('span', { class: 'update-banner-icon', 'aria-hidden': 'true' },
          renderIconSlot('banner', { size: 56, className: 'wn-icon-banner', versionKey: banner.version })),
        h('span', { class: 'update-banner-copy' },
          h('span', { class: 'update-banner-title', text: `Loam updated to ${banner.version}` }),
          h('span', { class: 'update-banner-sub', text: 'See what’s new' })),
        h('span', { class: 'update-banner-chevron', 'aria-hidden': 'true' }, icon.chevronRight(12))),
      h('button', {
        type: 'button',
        class: 'update-banner-close',
        'aria-label': `Dismiss update notice for Loam ${banner.version}`,
        text: '×',
        onclick: () => markSeen('dismissed', banner.version),
      }))
  }

  function renderMajorItem(item, idx, hasAppNotes) {
    if (!hasAppNotes) {
      return h('li', { class: 'whats-new-item whats-new-fallback-item', key: `fb:${idx}` },
        item.audience ? h('div', { class: 'whats-new-audience', text: item.audience }) : null,
        h('p', { class: 'whats-new-fallback-title', text: item.title || item.text || '' }))
    }
    const imgSrc = releaseImageSrc(item.image)
    const canShow = Boolean(item.show_me && showMe)
    const canAsk = Boolean(item.ask && askAgent)
    return h('li', { class: 'whats-new-major-item', key: `major:${idx}` },
      h('h5', { class: 'whats-new-item-title', text: item.title || '' }),
      item.summary ? h('p', { class: 'whats-new-item-summary' }, ...renderInlineMarkdown(item.summary)) : null,
      item.where ? h('p', { class: 'whats-new-where' },
        h('span', { class: 'whats-new-where-label', text: 'Where' }),
        h('span', { class: 'whats-new-where-text', text: item.where })) : null,
      imgSrc ? h('figure', { class: 'whats-new-shot' },
        h('img', {
          class: 'whats-new-shot-img',
          src: imgSrc,
          alt: item.title || 'Feature preview',
          loading: 'lazy',
          decoding: 'async',
        })) : null,
      (canShow || canAsk) ? h('div', { class: 'whats-new-actions' },
        canShow ? h('button', {
          type: 'button',
          class: 'pillbtn account-action whats-new-action-btn whats-new-show-btn',
          text: 'Show me',
          onclick: () => showMe(item.show_me),
        }) : null,
        canAsk ? h('button', {
          type: 'button',
          class: 'pillbtn account-action whats-new-action-btn whats-new-ask-btn',
          text: 'Ask my agent about it',
          onclick: () => askAgent(item.ask),
        }) : null) : null)
  }

  function renderSmallItem(item, idx, hasAppNotes) {
    if (!hasAppNotes) {
      return h('li', { class: 'whats-new-item whats-new-fallback-item', key: `sfb:${idx}` },
        item.audience ? h('div', { class: 'whats-new-audience', text: item.audience }) : null,
        h('p', { class: 'whats-new-text', text: item.title || item.text || '' }))
    }
    return h('li', { class: 'whats-new-item whats-new-small-item', key: `small:${idx}` },
      h('p', { class: 'whats-new-text' },
        item.title ? h('strong', { text: item.title }) : null,
        item.title && item.summary ? ' — ' : null,
        item.summary ? renderInlineMarkdown(item.summary) : null))
  }

  function renderRelease(release) {
    const dateText = formatReleaseDate(release.date)
    const hasAppNotes = release.has_app_notes !== false
    const major = Array.isArray(release.major) ? release.major : []
    const small = release.latest && Array.isArray(release.small) ? release.small : []
    const fullHref = safeExternalHref(release.url)
    return h('article', {
      class: `card whats-new-release${release.latest ? ' whats-new-latest' : ' whats-new-earlier'}${hasAppNotes ? '' : ' whats-new-fallback'}`,
      key: `release:${release.version}`,
    },
      h('header', { class: 'whats-new-release-head' },
        h('div', { class: 'whats-new-release-meta' },
          release.latest ? h('span', { class: 'kicker whats-new-badge', text: 'Current release' }) : null,
          h('div', { class: 'whats-new-version-row' },
            h('h3', {
              class: release.latest ? 'display whats-new-version' : 'whats-new-version-sub',
              text: `Loam ${release.version}`,
            }),
            dateText ? h('time', { class: 'note whats-new-date', datetime: release.date, text: dateText }) : null)),
        fullHref ? h('a', {
          class: 'quietlink whats-new-full-link',
          href: fullHref,
          target: '_blank',
          rel: 'noopener noreferrer',
          'aria-label': `Full notes for Loam ${release.version} on GitHub`,
        }, 'Full notes', icon.external(13)) : null),
      major.length ? h('div', { class: 'whats-new-group whats-new-group-major' },
        release.latest ? h('h4', { class: 'kicker whats-new-group-label', text: 'Major updates' }) : null,
        h('ul', {
          class: hasAppNotes ? 'whats-new-major-list' : 'whats-new-list whats-new-fallback-list',
        }, ...major.map((item, i) => renderMajorItem(item, i, hasAppNotes)))) : null,
      small.length ? h('div', { class: `whats-new-group whats-new-group-small${major.length ? ' has-divider' : ''}` },
        h('h4', { class: 'kicker whats-new-group-label', text: 'Smaller improvements' }),
        h('ul', { class: 'whats-new-list whats-new-small' }, ...small.map((item, i) => renderSmallItem(item, i, hasAppNotes)))) : null,
      !major.length && !small.length
        ? h('p', { class: 'note whats-new-empty-release', text: 'Maintenance and behind-the-scenes improvements.' })
        : null)
  }

  function view({ back = true, settingsBack, settingsHead } = {}) {
    const data = st.data
    const releases = Array.isArray(data?.releases) ? data.releases : []
    const latest = releases.find(r => r.latest) ?? releases[0] ?? null
    const earlier = releases.filter(r => r !== latest)
    const allHref = safeExternalHref(data?.all_url)
    const subtitle = data?.current_version
      ? `Running Loam ${data.current_version}.`
      : 'Recent releases on this Loam.'

    return [
      back ? settingsBack('Settings', 'root') : null,
      h('div', { class: 'whats-new-hero-head', key: 'whats-new-hero-head' },
        h('span', { class: 'whats-new-hero-icon', 'aria-hidden': 'true' },
          renderIconSlot('settings', { size: 64, className: 'wn-icon-hero' })),
        settingsHead('What’s new', subtitle)),
      st.loading && !st.loaded
        ? h('p', { class: 'note', role: 'status', text: 'Reading release notes…' })
        : st.error && !releases.length
          ? h('section', { class: 'card whats-new-error', role: 'status' },
              h('p', { text: st.error }),
              askAgentButton({
                message: st.error,
                surface: 'settings-whats-new',
                page: 'Settings › What’s new',
                inThread: false,
                variant: 'pill',
              }))
          : !releases.length
            ? h('section', { class: 'card whats-new-empty' },
                h('p', { class: 'note', text: 'No release notes are bundled on this install yet.' }))
            : h('div', { class: 'whats-new-feed' },
                latest ? renderRelease(latest) : null,
                earlier.length ? h('section', { class: 'whats-new-earlier-section', 'aria-labelledby': 'whats-new-earlier-heading' },
                  h('h3', { class: 'kicker whats-new-section-label', id: 'whats-new-earlier-heading', text: 'Earlier major updates' }),
                  h('div', { class: 'whats-new-earlier-list' }, ...earlier.map(renderRelease))) : null,
                allHref ? h('p', { class: 'whats-new-foot' },
                  h('a', {
                    class: 'quietlink whats-new-all-link',
                    href: allHref,
                    target: '_blank',
                    rel: 'noopener noreferrer',
                  }, 'All release notes on GitHub', icon.external(13))) : null),
    ]
  }

  return { st, load, opened, markSeen, applyEvent, activeBanner, summary, bannerView, view, currentIcon: () => resolveUpdateIcon(theme) }
}
