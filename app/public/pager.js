import { h } from './ui.js'

// One small shared paging pattern used by both the Chats top message slot
// and the two-row paged agents grid. Touch and trackpad swipe natively with
// CSS scroll-snap; mouse and keyboard use the dots (or arrow keys on the dots).

const trackMeta = new WeakMap()
const boundTracks = new WeakSet()
const latestSpecs = new Map()
let trackObserver = null

function reducedMotion() {
  return Boolean(globalThis.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches)
}

function clamp(index, count) {
  if (count <= 0) return 0
  return Math.max(0, Math.min(Number(index) || 0, count - 1))
}

function pageLeft(track, index, width) {
  const child = track.children?.[index]
  if (child && typeof child.offsetLeft === 'number') return child.offsetLeft
  return index * width
}

function settleScroll(track) {
  const meta = trackMeta.get(track)
  if (!meta) return
  if (meta.scrollTimer) {
    clearTimeout(meta.scrollTimer)
    meta.scrollTimer = null
  }
  const width = track.clientWidth
  if (!width || meta.count <= 1) return
  let next = clamp(Math.round(track.scrollLeft / width), meta.count)
  if (track.children?.length === meta.count) {
    let bestDist = Infinity
    for (let i = 0; i < meta.count; i++) {
      const dist = Math.abs(track.scrollLeft - track.children[i].offsetLeft)
      if (dist < bestDist) {
        bestDist = dist
        next = i
      }
    }
  }
  if (next !== meta.index) {
    meta.index = next
    meta.lastSyncedIndex = next
    meta.onSelect?.(next, { fromScroll: true })
  }
}

function bindTrack(track) {
  if (boundTracks.has(track)) return
  boundTracks.add(track)
  const cancelProgrammatic = () => {
    const meta = trackMeta.get(track)
    if (meta) meta.programmaticUntil = 0
  }
  track.addEventListener?.('pointerdown', cancelProgrammatic, { passive: true })
  track.addEventListener?.('touchstart', cancelProgrammatic, { passive: true })
  track.addEventListener?.('wheel', cancelProgrammatic, { passive: true })
  track.addEventListener?.('scroll', () => {
    const meta = trackMeta.get(track)
    if (!meta || meta.count <= 1) return
    if (Date.now() < (meta.programmaticUntil || 0)) return
    if (meta.scrollTimer) clearTimeout(meta.scrollTimer)
    meta.scrollTimer = setTimeout(() => settleScroll(track), 110)
    meta.scrollTimer.unref?.()
  }, { passive: true })
  track.addEventListener?.('scrollend', () => {
    const meta = trackMeta.get(track)
    if (!meta || meta.count <= 1) return
    if (Date.now() < (meta.programmaticUntil || 0)) {
      meta.programmaticUntil = 0
      return
    }
    settleScroll(track)
  })
  if (globalThis.ResizeObserver) {
    trackObserver ??= new ResizeObserver((entries) => {
      for (const { target } of entries) {
        if (target.isConnected) syncTrack(target, { fromResize: true })
      }
    })
    trackObserver.observe(track)
  }
}

function syncTrack(track, { fromResize = false } = {}) {
  const meta = trackMeta.get(track)
  if (!meta) return
  const width = track.clientWidth
  if (!width) return
  const targetLeft = pageLeft(track, meta.index, width)
  const indexChanged = meta.index !== meta.lastSyncedIndex
  const geometryChanged = fromResize || meta.lastSyncedWidth !== width || meta.lastSyncedCount !== meta.count
  if (indexChanged || geometryChanged) {
    const smooth = Boolean(meta.smooth) && indexChanged && !geometryChanged && !reducedMotion()
    meta.programmaticUntil = Date.now() + (smooth ? 420 : 60)
    if (Math.abs(track.scrollLeft - targetLeft) > 1) {
      if (typeof track.scrollTo === 'function') {
        track.scrollTo({ left: targetLeft, behavior: smooth ? 'smooth' : 'instant' })
      } else {
        track.scrollLeft = targetLeft
      }
    }
  }
  meta.lastSyncedIndex = meta.index
  meta.lastSyncedCount = meta.count
  meta.lastSyncedWidth = width
  meta.smooth = false
}

export function syncPagerTracks(root) {
  return syncMountedPagers(root, latestSpecs)
}

export function renderPager({
  key,
  className = '',
  label,
  dotsLabel = null,
  pages = [],
  activeIndex = 0,
  smooth = false,
  onSelect = () => {},
  props = {},
} = {}) {
  if (!pages.length) return null
  const count = pages.length
  const idx = clamp(activeIndex, count)
  const track = h(
    'div',
    {
      class: 'pager-track',
      key: `${key}:track`,
      'data-pager-track': key,
    },
    ...pages.map((page, i) => h(
      'div',
      {
        class: `pager-page${i === idx ? ' on' : ''}`,
        key: page.key,
        'data-pager-page': String(i),
        'aria-hidden': count > 1 && i !== idx ? 'true' : null,
        inert: count > 1 && i !== idx ? true : null,
      },
      page.node,
    )),
  )
  const spec = { index: idx, count, smooth, onSelect }
  track.__pagerSpec = spec
  latestSpecs.set(key, spec)

  const onDotsKeyDown = (event) => {
    if (count <= 1) return
    let next = null
    if (event.key === 'ArrowRight') next = (idx + 1) % count
    else if (event.key === 'ArrowLeft') next = (idx - 1 + count) % count
    else if (event.key === 'Home') next = 0
    else if (event.key === 'End') next = count - 1
    if (next === null) return
    event.preventDefault()
    onSelect(next, { smooth: true, focusDot: true })
    const tabs = event.currentTarget?.querySelectorAll?.('[role="tab"]')
    tabs?.[next]?.focus?.({ preventScroll: true })
  }

  return h(
    'div',
    {
      ...props,
      class: `pager${className ? ` ${className}` : ''}`,
      key,
      role: 'region',
      'aria-roledescription': count > 1 ? 'carousel' : null,
      'aria-label': label,
      'data-pager-index': String(idx),
      'data-pager-count': String(count),
    },
    track,
    count > 1
      ? h(
          'div',
          {
            class: 'pager-dots',
            role: 'tablist',
            'aria-label': dotsLabel || label,
            onkeydown: onDotsKeyDown,
          },
          ...pages.map((page, i) => h(
            'button',
            {
              type: 'button',
              key: `dot:${page.key}`,
              class: `pager-dot${i === idx ? ' on' : ''}`,
              role: 'tab',
              'aria-selected': String(i === idx),
              tabindex: i === idx ? '0' : '-1',
              'aria-label': page.dotLabel || `Page ${i + 1} of ${count}`,
              title: page.dotLabel || `Page ${i + 1} of ${count}`,
              onclick: () => onSelect(i, { smooth: true }),
            },
            h('span', { class: 'pager-dot-pip', 'aria-hidden': 'true' }),
          )),
        )
      : null,
  )
}

// Carry the latest pager spec onto the live DOM track node (morph() preserves
// the original element when keys match, so copy __pagerSpec from the freshly
// constructed track or read data attributes + callbacks).
export function syncMountedPagers(root, registry = null) {
  if (!root?.querySelectorAll) return
  for (const track of root.querySelectorAll('[data-pager-track]')) {
    const key = track.getAttribute('data-pager-track')
    const host = track.closest?.('[data-pager-index]')
    const index = Number(host?.getAttribute('data-pager-index') ?? 0)
    const count = Number(host?.getAttribute('data-pager-count') ?? 0)
    const spec = registry?.get(key) ?? track.__pagerSpec ?? null
    let meta = trackMeta.get(track)
    if (!meta) {
      meta = {
        index,
        count,
        smooth: Boolean(spec?.smooth),
        onSelect: spec?.onSelect ?? null,
        lastSyncedIndex: -1,
        lastSyncedCount: -1,
        lastSyncedWidth: -1,
        programmaticUntil: 0,
        scrollTimer: null,
      }
      trackMeta.set(track, meta)
    } else {
      meta.index = index
      meta.count = count
      if (spec?.smooth) meta.smooth = true
      if (spec?.onSelect) meta.onSelect = spec.onSelect
    }
    bindTrack(track)
    syncTrack(track)
  }
}
