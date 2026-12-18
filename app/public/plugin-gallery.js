// A plugin's screenshots (2026-11-19; filmstrip 2026-12-17): what it looks like
// in use, in one fixed-height horizontal filmstrip under its name, each picture
// keeping its own aspect ratio with its caption underneath, opening larger on a
// tap. Drawn on a Market listing (page/market.js) and a plugin's page in
// Settings › Plugins (plugin-settings.js), from `screenshots` in its PLUGIN.md.
//
// `shots` is [{ src, src_dark?, caption }], already addresses the page can
// load; the dark one shows when Loam is dark.
import { h, icon } from './ui.js'
import { openImageView } from './image-view.js'

const edgeState = new Map()
let galleryObserver = null

const reducedMotion = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches

function paddingStart(row) {
  if (typeof getComputedStyle !== 'function') return 0
  const style = getComputedStyle(row)
  return parseFloat(style.scrollPaddingInlineStart) || parseFloat(style.paddingInlineStart) || parseFloat(style.paddingLeft) || 0
}

export function syncGalleryEdges(section) {
  if (!section || section.isConnected === false) return { prev: false, next: false }
  const row = section.querySelector?.('.plugin-gallery-row')
  if (!row) return { prev: false, next: false }
  const key = section.getAttribute?.('data-gallery-key') ?? ''
  const prev = row.scrollLeft > 1
  const next = row.scrollWidth - row.clientWidth - row.scrollLeft > 1
  if (key) {
    edgeState.set(key, { prev, next })
    if (edgeState.size > 64) edgeState.delete(edgeState.keys().next().value)
  }
  const edges = prev && next ? 'both' : prev ? 'left' : next ? 'right' : 'none'
  if (section.getAttribute?.('data-edges') !== edges) section.setAttribute?.('data-edges', edges)
  const prevBtn = section.querySelector?.('.plugin-gallery-step.prev')
  const nextBtn = section.querySelector?.('.plugin-gallery-step.next')
  const active = typeof document !== 'undefined' ? document.activeElement : null
  if (prevBtn) prevBtn.hidden = !prev
  if (nextBtn) nextBtn.hidden = !next
  if (active && active === nextBtn && !next) (prev ? prevBtn : section.querySelector?.('.plugin-shot:last-child .plugin-shot-open'))?.focus?.({ preventScroll: true })
  else if (active && active === prevBtn && !prev) (next ? nextBtn : section.querySelector?.('.plugin-shot-open'))?.focus?.({ preventScroll: true })
  return { prev, next }
}

function stepGallery(section, dir) {
  const row = section?.querySelector?.('.plugin-gallery-row')
  if (!row) return
  const pad = paddingStart(row)
  const maxScroll = Math.max(0, row.scrollWidth - row.clientWidth)
  const shots = [...row.querySelectorAll('.plugin-shot')]
  const viewWidth = Math.max(200, row.clientWidth - pad * 2)
  let target
  if (dir > 0) {
    const viewRight = row.scrollLeft + row.clientWidth - pad
    const nextShot = shots.find(s => s.offsetLeft + s.offsetWidth > viewRight + 4)
    if (nextShot && nextShot.offsetLeft - pad > row.scrollLeft + 4) {
      target = Math.min(maxScroll, nextShot.offsetLeft - pad)
    } else {
      target = Math.min(maxScroll, row.scrollLeft + Math.round(viewWidth * 0.85))
    }
  } else {
    const want = Math.max(0, row.scrollLeft - viewWidth + 48)
    let prevShot = null
    for (const s of shots) {
      if (s.offsetLeft - pad <= want + 4) prevShot = s
    }
    if (prevShot && prevShot.offsetLeft - pad < row.scrollLeft - 4) {
      target = Math.max(0, prevShot.offsetLeft - pad)
    } else {
      target = Math.max(0, row.scrollLeft - Math.round(viewWidth * 0.85))
    }
  }
  if (typeof row.scrollTo === 'function') {
    row.scrollTo({ left: target, behavior: reducedMotion() ? 'auto' : 'smooth' })
  } else {
    row.scrollLeft = target
  }
  syncGalleryEdges(section)
}

function revealShot(row, shot) {
  if (!row || !shot || !row.clientWidth || row.scrollWidth <= row.clientWidth + 1) return
  const pad = paddingStart(row)
  const left = shot.offsetLeft - pad
  const right = shot.offsetLeft + shot.offsetWidth + pad
  const behavior = reducedMotion() ? 'auto' : 'smooth'
  if (left < row.scrollLeft) {
    const to = Math.max(0, left)
    if (typeof row.scrollTo === 'function') row.scrollTo({ left: to, behavior })
    else row.scrollLeft = to
  } else if (right > row.scrollLeft + row.clientWidth) {
    const to = Math.min(Math.max(0, row.scrollWidth - row.clientWidth), right - row.clientWidth)
    if (typeof row.scrollTo === 'function') row.scrollTo({ left: to, behavior })
    else row.scrollLeft = to
  }
}

export function fitPluginGalleries(root) {
  if (!root?.querySelectorAll) return
  if (!galleryObserver && globalThis.ResizeObserver) {
    galleryObserver = new ResizeObserver((entries) => {
      const seen = new Set()
      for (const { target } of entries) {
        const section = target.closest?.('.plugin-gallery')
        if (section && !seen.has(section)) {
          seen.add(section)
          syncGalleryEdges(section)
        }
      }
    })
  }
  galleryObserver?.disconnect()
  for (const section of root.querySelectorAll('.plugin-gallery')) {
    syncGalleryEdges(section)
    const row = section.querySelector?.('.plugin-gallery-row')
    if (row && galleryObserver) {
      galleryObserver.observe(row)
      for (const shot of row.querySelectorAll?.('.plugin-shot') ?? []) galleryObserver.observe(shot)
    }
  }
}

export function pluginGallery({ shots = [], dark = false, name = '', key = 'gallery', failed = new Set(), redraw = () => {} } = {}) {
  const list = shots.map(s => ({ ...s, src: (dark && s.src_dark) || s.src })).filter(s => s.src && !failed.has(s.src))
  if (!list.length) return null
  const one = list.length === 1
  const edges = one ? { prev: false, next: false } : (edgeState.get(key) ?? { prev: false, next: false })
  const edgeAttr = edges.prev && edges.next ? 'both' : edges.prev ? 'left' : edges.next ? 'right' : 'none'
  const open = i => openImageView(list.map(s => ({ src: s.src, name: s.caption || name })), i, { download: false, label: `${name} screenshots` })
  return h('section', { class: `plugin-gallery${one ? ' plugin-gallery-one' : ''}`, 'aria-label': `${name} in use`, 'data-gallery-key': key, 'data-edges': edgeAttr, key },
    h('div', { class: 'plugin-gallery-stage' },
      h('ul', {
        class: 'plugin-gallery-row',
        onscroll: event => syncGalleryEdges(event.currentTarget.closest?.('.plugin-gallery')),
      }, ...list.map((s, i) => h('li', { class: 'plugin-shot', key: s.src },
        h('button', {
          type: 'button',
          class: 'plugin-shot-open',
          'aria-label': s.caption ? `${s.caption}: see it larger` : `Screenshot ${i + 1}: see it larger`,
          onfocus: event => {
            const shot = event.currentTarget.closest?.('.plugin-shot')
            const row = event.currentTarget.closest?.('.plugin-gallery-row')
            revealShot(row, shot)
          },
          onclick: () => open(i),
        },
          h('img', {
            class: 'plugin-shot-img',
            src: s.src,
            alt: s.caption || '',
            loading: 'lazy',
            decoding: 'async',
            onload: event => syncGalleryEdges(event.currentTarget.closest?.('.plugin-gallery')),
            onerror: () => { failed.add(s.src); redraw() },
          })),
        s.caption ? h('p', { class: 'plugin-shot-caption', text: s.caption }) : null))),
      one ? null : h('button', {
        type: 'button',
        class: 'plugin-gallery-step prev',
        'aria-label': 'Previous screenshots',
        title: 'Previous screenshots',
        hidden: !edges.prev,
        onclick: event => stepGallery(event.currentTarget.closest?.('.plugin-gallery'), -1),
      }, icon.chevronLeft(16)),
      one ? null : h('button', {
        type: 'button',
        class: 'plugin-gallery-step next',
        'aria-label': 'Next screenshots',
        title: 'Next screenshots',
        hidden: !edges.next,
        onclick: event => stepGallery(event.currentTarget.closest?.('.plugin-gallery'), 1),
      }, icon.chevronLeft(16))))
}
