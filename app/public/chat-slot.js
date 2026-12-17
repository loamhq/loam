import { h, icon } from './ui.js'
import { renderPager } from './pager.js'

// Shared top-of-Chats message slot (2026-12-17).
// Holds up to three pages in one fixed-size band above the agents:
//   - "Waiting on you · N" (pending cards + held plugin updates)
//   - "Loam updated to X" (What's new banner)
//   - Plugin line (`thread.list.line`)
// Newest message is in front; closing or answering the front page brings the
// next forward; hidden pages are never marked seen or closed.

export const CHAT_SLOT_HEIGHT = 76
export const CHAT_SLOT_RADIUS = 14

export function waitingBannerView({ count = 0, onOpen = () => {}, onClose = () => {} } = {}) {
  const total = Math.max(0, Number(count) || 0)
  if (!total) return null
  const label = `Waiting on you · ${total}`
  return h(
    'div',
    {
      class: 'waiting-banner',
      key: 'waiting-banner',
      role: 'region',
      'aria-label': label,
    },
    h(
      'button',
      {
        type: 'button',
        class: 'waiting-banner-main',
        'aria-label': `${label}. Open Activity`,
        onclick: () => onOpen(),
      },
      h(
        'span',
        { class: 'waiting-banner-icon', 'aria-hidden': 'true' },
        h(
          'span',
          { class: 'waiting-banner-mark' },
          icon.clock(20),
          h('span', { class: 'waiting-banner-badge', text: total > 99 ? '99+' : String(total) }),
        ),
      ),
      h(
        'span',
        { class: 'waiting-banner-copy' },
        h('span', { class: 'waiting-banner-title', text: label }),
        h('span', { class: 'waiting-banner-sub', text: 'Activity' }),
      ),
      h('span', { class: 'waiting-banner-chevron', 'aria-hidden': 'true' }, icon.chevronRight(12)),
    ),
    h('button', {
      type: 'button',
      class: 'waiting-banner-close',
      'aria-label': 'Dismiss Waiting on you notice',
      text: '×',
      onclick: () => onClose(),
    }),
  )
}

export function createChatSlot({ changed = () => {} } = {}) {
  let seq = 0
  let seenAny = false
  const meta = new Map()
  let presentIds = new Set()
  let lastOrder = []
  let activeId = null
  let nextSmooth = false

  function reconcile(items = []) {
    const valid = items.filter((item) => item && item.id && item.node)
    if (!valid.length) {
      presentIds = new Set()
      lastOrder = []
      activeId = null
      nextSmooth = false
      return { ordered: [], activeIndex: 0, activeId: null, smooth: false }
    }

    let maxRank = 0
    for (const m of meta.values()) {
      if (m.rank > maxRank) maxRank = m.rank
    }

    const newestArrivals = []
    for (const item of valid) {
      const prev = meta.get(item.id)
      const wasPresent = presentIds.has(item.id)
      const ts = Number.isFinite(item.ts) && item.ts > 0 ? item.ts : 0
      const itemIds = Array.isArray(item.itemIds) ? item.itemIds : null
      let isNew = false
      if (!wasPresent) {
        isNew = true
      } else if (itemIds) {
        const prevIds = prev?.itemIds ?? new Set()
        if (itemIds.some((id) => !prevIds.has(id))) isNew = true
      } else if (item.signature !== prev?.signature) {
        isNew = true
      }
      if (isNew) {
        const nextSeq = ++seq
        const rank = ts > 0 ? ts : (seenAny ? Math.max(Date.now(), maxRank + 1) : 0)
        if (rank > maxRank) maxRank = rank
        meta.set(item.id, {
          seq: nextSeq,
          rank,
          signature: item.signature ?? '',
          itemIds: itemIds ? new Set(itemIds) : null,
        })
        newestArrivals.push(item.id)
      } else if (prev) {
        if (ts > prev.rank) prev.rank = ts
        if (itemIds) prev.itemIds = new Set(itemIds)
      }
    }
    seenAny = true

    const ordered = [...valid].sort((a, b) => {
      const ma = meta.get(a.id)
      const mb = meta.get(b.id)
      if (mb.rank !== ma.rank) return mb.rank - ma.rank
      return mb.seq - ma.seq
    })

    const orderedIds = ordered.map((item) => item.id)
    if (newestArrivals.length && newestArrivals.includes(orderedIds[0])) {
      activeId = orderedIds[0]
      nextSmooth = false
    } else if (!activeId || !orderedIds.includes(activeId)) {
      const prevIdx = activeId ? lastOrder.indexOf(activeId) : 0
      const fallbackIdx = prevIdx >= 0 ? Math.min(prevIdx, orderedIds.length - 1) : 0
      activeId = orderedIds[fallbackIdx]
      nextSmooth = false
    }

    presentIds = new Set(orderedIds)
    lastOrder = orderedIds
    const activeIndex = Math.max(0, orderedIds.indexOf(activeId))
    const smooth = nextSmooth
    nextSmooth = false
    return { ordered, activeIndex, activeId, smooth }
  }

  function select(index, { fromScroll = false, smooth = false } = {}) {
    if (!lastOrder.length) return
    const clamped = Math.max(0, Math.min(Number(index) || 0, lastOrder.length - 1))
    const nextId = lastOrder[clamped]
    if (!nextId || nextId === activeId) return
    activeId = nextId
    nextSmooth = !fromScroll && Boolean(smooth)
    changed()
  }

  function view(items = [], { key = 'chat-message-slot' } = {}) {
    const state = reconcile(items)
    if (!state.ordered.length) return null
    return renderPager({
      key,
      className: 'chat-slot',
      label: 'Notices',
      dotsLabel: 'Notice pages',
      activeIndex: state.activeIndex,
      smooth: state.smooth,
      onSelect: select,
      pages: state.ordered.map((item) => ({
        key: item.key || item.id,
        dotLabel: item.dotLabel || item.id,
        node: item.node,
      })),
    })
  }

  return {
    reconcile,
    select,
    view,
    activeId: () => activeId,
    order: () => [...lastOrder],
  }
}
