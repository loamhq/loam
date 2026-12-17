import { h, icon } from './ui.js'
import { askAgentButton } from './error-handoff.js'

function shortcutSubtitle(item) {
  if (!item) return ''
  if (item.source === 'loam' || item.source === 'quick-actions') {
    return item.description || item.source_name || 'Loam'
  }
  const parts = []
  if (item.source_name) parts.push(item.source_name)
  if (item.is_app) parts.push('Also on its own icon')
  else if (item.description) parts.push(item.description)
  return parts.join(' · ')
}

export function createShortcuts({ api, changed } = {}) {
  const st = {
    loaded: false,
    loading: false,
    saving: false,
    saved: false,
    customized: false,
    enabled: null,
    limits: { phone: 4, desktop: 10 },
    shortcuts: [],
    error: '',
  }

  let seq = 0

  function applyAnswer(data) {
    if (!data || typeof data !== 'object') return
    st.customized = Boolean(data.customized)
    st.enabled = Array.isArray(data.enabled) ? [...data.enabled] : null
    if (data.limits && typeof data.limits === 'object') {
      st.limits = {
        phone: Number(data.limits.phone) || 4,
        desktop: Number(data.limits.desktop) || 10,
      }
    }
    st.shortcuts = Array.isArray(data.shortcuts) ? data.shortcuts.map((s) => ({ ...s })) : []
    st.loaded = true
  }

  function applyLocalOrder(nextEnabled, customized = true) {
    const byKey = new Map(st.shortcuts.map((s) => [s.key, s]))
    const activeKeys = nextEnabled.filter((k) => byKey.has(k)).slice(0, st.limits.desktop)
    const activeSet = new Set(activeKeys)
    const ordered = []
    activeKeys.forEach((key, idx) => {
      ordered.push({ ...byKey.get(key), on: true, rank: idx + 1 })
    })
    for (const item of st.shortcuts) {
      if (!activeSet.has(item.key)) ordered.push({ ...item, on: false, rank: null })
    }
    st.customized = customized
    st.enabled = [...activeKeys]
    st.shortcuts = ordered
  }

  async function load({ quiet = false } = {}) {
    const ticket = ++seq
    st.loading = true
    if (!quiet) st.error = ''
    try {
      const data = await api('GET', '/settings/shortcuts')
      if (ticket !== seq) return
      applyAnswer(data)
      st.error = ''
    } catch (e) {
      if (ticket !== seq) return
      if (!quiet) st.error = e?.body?.error || e?.message || 'Shortcuts couldn’t be loaded.'
    } finally {
      if (ticket === seq) {
        st.loading = false
        changed?.()
      }
    }
  }

  async function persist(nextEnabled) {
    if (st.saving) return
    const prev = {
      customized: st.customized,
      enabled: st.enabled ? [...st.enabled] : null,
      shortcuts: st.shortcuts.map((s) => ({ ...s })),
    }
    st.saving = true
    st.saved = false
    st.error = ''
    if (Array.isArray(nextEnabled)) applyLocalOrder(nextEnabled, true)
    changed?.()
    const ticket = ++seq
    try {
      const data = await api('PATCH', '/settings/shortcuts', { enabled: nextEnabled })
      if (ticket !== seq) return
      applyAnswer(data)
      st.saved = true
    } catch (e) {
      if (ticket !== seq) return
      st.customized = prev.customized
      st.enabled = prev.enabled
      st.shortcuts = prev.shortcuts
      st.error = e?.body?.error || e?.message || 'Shortcuts couldn’t be saved.'
    } finally {
      if (ticket === seq) {
        st.saving = false
        changed?.()
      }
    }
  }

  function activeKeysNow() {
    return st.shortcuts.filter((s) => s.on).map((s) => s.key)
  }

  function toggle(key) {
    if (st.saving) return
    const current = activeKeysNow()
    const idx = current.indexOf(key)
    if (idx >= 0) {
      const next = current.filter((k) => k !== key)
      return persist(next)
    }
    if (current.length >= st.limits.desktop) return
    return persist([...current, key])
  }

  function move(key, delta) {
    if (st.saving) return
    const current = activeKeysNow()
    const idx = current.indexOf(key)
    const target = idx + delta
    if (idx < 0 || target < 0 || target >= current.length) return
    const next = [...current]
    ;[next[idx], next[target]] = [next[target], next[idx]]
    return persist(next)
  }

  function reset() {
    if (st.saving) return
    return persist(null)
  }

  function summary() {
    if (!st.loaded) return 'Long-press menu'
    const count = st.shortcuts.filter((s) => s.on).length
    if (count === 0) return 'None on Loam’s icon'
    return `${count} on Loam’s icon`
  }

  function renderIcon(item) {
    return h('span', { class: 'shortcut-icon-wrap', 'aria-hidden': 'true' },
      h('img', {
        class: 'shortcut-icon',
        src: `${item.icon_base}-96.png`,
        alt: '',
        width: 36,
        height: 36,
        decoding: 'async',
      }))
  }

  function renderActiveRow(item, index, total) {
    const canUp = index > 0 && !st.saving
    const canDown = index < total - 1 && !st.saving
    return h('div', { class: 'setrow shortcut-row', key: `shortcut:on:${item.key}`, 'data-shortcut-key': item.key },
      renderIcon(item),
      h('div', { class: 'setrow-who' },
        h('div', { class: 'setrow-title', text: item.name }),
        h('div', { class: 'setrow-sub', text: shortcutSubtitle(item) })),
      h('div', { class: 'shortcut-controls' },
        total > 1 ? h('div', { class: 'shortcut-reorder', role: 'group', 'aria-label': `Reorder ${item.name}` },
          h('button', {
            class: 'iconbtn ghost shortcut-move',
            type: 'button',
            disabled: !canUp,
            title: `Move ${item.name} up`,
            'aria-label': `Move ${item.name} up`,
            onclick: () => move(item.key, -1),
          }, icon.chevronUp(14)),
          h('button', {
            class: 'iconbtn ghost shortcut-move',
            type: 'button',
            disabled: !canDown,
            title: `Move ${item.name} down`,
            'aria-label': `Move ${item.name} down`,
            onclick: () => move(item.key, 1),
          }, icon.chevronDown(14))) : null,
        h('button', {
          class: 'schedule-switch',
          type: 'button',
          role: 'switch',
          'aria-checked': 'true',
          'aria-label': `Show ${item.name} on Loam’s icon`,
          'aria-disabled': st.saving ? 'true' : null,
          disabled: st.saving,
          onclick: () => toggle(item.key),
        }, h('span', { 'aria-hidden': 'true' }))))
  }

  function renderInactiveRow(item, atMax) {
    const disabled = st.saving || atMax
    return h('div', { class: 'setrow shortcut-row off', key: `shortcut:off:${item.key}`, 'data-shortcut-key': item.key },
      renderIcon(item),
      h('div', { class: 'setrow-who' },
        h('div', { class: 'setrow-title', text: item.name }),
        h('div', { class: 'setrow-sub', text: shortcutSubtitle(item) })),
      h('div', { class: 'shortcut-controls' },
        h('button', {
          class: 'schedule-switch',
          type: 'button',
          role: 'switch',
          'aria-checked': 'false',
          'aria-label': `Show ${item.name} on Loam’s icon`,
          'aria-disabled': disabled ? 'true' : null,
          disabled,
          onclick: () => toggle(item.key),
        }, h('span', { 'aria-hidden': 'true' }))))
  }

  function view({ back = true, settingsBack, settingsHead, pluginSlots = [] } = {}) {
    const onItems = st.shortcuts.filter((s) => s.on)
    const offItems = st.shortcuts.filter((s) => !s.on)
    const atMax = onItems.length >= st.limits.desktop

    const activeRows = []
    onItems.forEach((item, idx) => {
      if (idx === st.limits.phone) {
        activeRows.push(h('div', { class: 'shortcuts-limit-rule', key: 'shortcuts:phone-limit', role: 'note' },
          h('span', { text: `Shown on desktop only · phones show the first ${st.limits.phone}` })))
      }
      activeRows.push(renderActiveRow(item, idx, onItems.length))
    })

    const countText = onItems.length === 0
      ? 'None on'
      : `${onItems.length} on`

    return [
      back ? settingsBack('Settings', 'root') : null,
      settingsHead('Shortcuts', 'What you see when you long-press Loam’s icon.'),
      st.error ? h('div', { class: 'appearance-status err', role: 'alert' },
        st.error,
        h('button', { class: 'quietlink', type: 'button', text: 'Try again', onclick: () => load() }),
        askAgentButton({ message: st.error, surface: 'settings-shortcuts', page: 'Settings › Shortcuts', inThread: false, variant: 'inline', compact: true })) : null,
      !st.loaded && st.loading
        ? h('p', { class: 'note', role: 'status', text: 'Reading shortcuts…' })
        : h('div', { class: 'shortcuts-page' },
            h('section', { class: 'settings-section shortcuts-group', 'aria-labelledby': 'shortcuts-on-icon' },
              h('div', { class: 'shortcuts-group-head' },
                h('h3', { class: 'kicker', id: 'shortcuts-on-icon', text: 'On Loam’s icon' }),
                h('div', { class: 'shortcuts-group-meta' },
                  h('span', { class: 'note shortcuts-count', text: countText }),
                  st.customized
                    ? h('button', {
                        class: 'quietlink shortcuts-reset',
                        type: 'button',
                        disabled: st.saving,
                        text: 'Reset',
                        onclick: reset,
                      })
                    : null)),
              activeRows.length
                ? h('div', { class: 'rows shortcuts-rows' }, ...activeRows)
                : h('p', { class: 'note shortcuts-empty', text: 'Nothing is on Loam’s icon right now. Turn any shortcut on below.' }),
              h('p', {
                class: 'note shortcuts-cadence',
                text: `Phones show the first ${st.limits.phone}; desktop shows up to ${st.limits.desktop}. Remove and re-add the icon to see changes right away; otherwise Chrome refreshes it roughly once a day.`,
              })),
            offItems.length
              ? h('section', { class: 'settings-section shortcuts-group', 'aria-labelledby': 'shortcuts-available' },
                  h('h3', { class: 'kicker', id: 'shortcuts-available', text: 'Off' }),
                  h('div', { class: 'rows shortcuts-rows' }, ...offItems.map((item) => renderInactiveRow(item, atMax))))
              : null,
            ...pluginSlots,
            st.saving || st.saved
              ? h('div', { class: 'appearance-status', role: 'status', text: st.saving ? 'Saving…' : 'Changes saved' })
              : null),
    ]
  }

  return { st, load, toggle, move, reset, summary, view }
}
