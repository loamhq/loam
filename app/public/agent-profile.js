import { markdown } from './markdown.js'
import { menuSurface } from './menu-surface.js'
import { h, icon, blob } from './ui.js'
import { emptyState } from './empty-state.js'
import { settingsRow } from './chat-ui.js'
import { agentLook } from './sessions.js'
import { recordFaceSlots } from './face-identity.js'
import { modelChoicesOf, effortsOf, effortFits, defaultsOf, modelLabel, listedModelName, parseModelEffort, baseModelId, isVariantModel, resolveVariantModel, providerDisplayName, PROVIDER_CHOICE_NOTE } from './providers.js'
import { askAgentButton, errorActions } from './error-handoff.js'
import { formatDate } from './time.js'
import { runChoiceWords } from './schedules.js'

const enc = encodeURIComponent
export function soulExcerpt(text = '') {
  const prose = String(text).replace(/^---\s*\n[\s\S]*?\n---\s*(?:\n|$)/, '').split('\n').filter(line => !/^\s*#/.test(line)).join(' ').replace(/\s+/g, ' ').trim()
  const parts = typeof Intl.Segmenter === 'function' ? [...new Intl.Segmenter('en', { granularity: 'sentence' }).segment(prose)].map(p => p.segment) : prose.match(/[^.!?]+[.!?]+(?:[”’"']+)?|[^.!?]+$/g) || []
  return parts.slice(0, 2).join('').trim()
}
const when = (value, dated = false) => value ? formatDate(value, { weekday: 'short', ...(dated ? { month: 'short', day: 'numeric' } : {}), hour: 'numeric', minute: '2-digit' }) : null
export function profileStatus(status = {}, { scheduleLoading = false } = {}) {
  const parts = []
  if (status.threads?.length) parts.push(`Working in ${status.threads.length} ${status.threads.length === 1 ? 'thread' : 'threads'}`)
  if (status.box_read === false) parts.push('Jobs unavailable')
  else if (status.jobs?.length) parts.push(`${status.jobs.length} ${status.jobs.length === 1 ? 'job' : 'jobs'} running`)
  if (status.queued?.length) parts.push(`${status.queued.length} queued`)
  if (status.run) parts.push(`${status.run.name || 'Wake'} running`)
  if (status.next_wake) parts.push(`Next wake ${when(status.next_wake)}`)
  else if (scheduleLoading) parts.push(parts.length ? 'Checking next wake…' : 'Checking status…')
  return parts.join(' · ') || 'Ready for a new thread'
}

// One controller for host-owned settings. Tickets prevent a late answer for
// another agent/page from replacing the page the person is now reading.
// An archive or restore response may identify the agent by ID or by an older agent row.
const agentId = agent => typeof agent === 'string' ? agent : agent?.id
const agentRow = agent => agent && typeof agent === 'object' ? agent : {}

const profileTabs = ['Threads', 'Activity', 'Schedules', 'Settings', 'Files']

export function createProfiles({ api, redraw, changedAgent = () => {} }) {
  const st = { target: null, data: null, loading: false, busy: false, error: '', edit: null, activity: false, tab: 'Threads', skillsOpen: false, page: 1, soul: '', soulError: '', archived: null, directoryBusy: false, creatingStarter: false, newAgentError: '',
    scheduleLoading: false, scheduleError: '', scheduleReady: false, statusLoading: false, statusError: '', statusReady: false,
    engineers: null, reviewer: null, attention: null, attentionBusy: false, attentionError: '', directoryError: '', directoryLoading: false }
  let ticket = 0, mutation = 0, scheduleSeq = 0, statusSeq = 0
  const path = target => target.kind === 'agent' ? `/agents/${enc(target.id)}` : target.kind === 'engineer' ? `/engineers/${enc(target.id)}` : '/system/reviewer'
  function applySchedule(res) {
    const hasList = Array.isArray(res?.schedule)
    const rows = hasList ? res.schedule : []
    const err = typeof res?.schedule_error === 'string' ? res.schedule_error : ''
    if (st.data) {
      st.data.schedule = rows
      if (err) st.data.schedule_error = err
      else delete st.data.schedule_error
    }
    st.scheduleError = err
    st.scheduleReady = !err
    st.scheduleLoading = false
    if (st.data?.status) {
      const wake = rows.find(r => r.kind === 'reflection' || r.name === 'reflection')
      if (wake && 'next_fire' in wake) st.data.status.next_wake = wake.next_fire ?? null
      else if (!err && hasList) st.data.status.next_wake = null
    }
  }
  function applyStatus(res) {
    const status = res?.status && typeof res.status === 'object' ? { ...res.status } : {}
    if (st.data) {
      st.data.status = status
      if (Array.isArray(st.data.schedule)) {
        const wake = st.data.schedule.find(r => r.kind === 'reflection' || r.name === 'reflection')
        if (wake && 'next_fire' in wake) st.data.status.next_wake = wake.next_fire ?? null
      }
    }
    st.statusError = ''
    st.statusReady = true
    st.statusLoading = false
  }
  async function directory() {
    if (st.directoryLoading) return
    st.directoryLoading = true; st.directoryError = ''; st.newAgentError = ''; redraw()
    const results = await Promise.allSettled([api('GET', '/engineers'), api('GET', '/system/reviewer'), api('GET', '/system/persona')])
    if (results[0].status === 'fulfilled') st.engineers = results[0].value
    if (results[1].status === 'fulfilled') st.reviewer = results[1].value
    if (results[2].status === 'fulfilled') st.attention = results[2].value
    st.directoryError = results.filter(r => r.status === 'rejected').map(r => r.reason.message).join(' ')
    st.directoryLoading = false; redraw()
  }
  async function load(kind, id, { tab, skills = false } = {}) {
    const current = ++ticket
    const sSeq = ++scheduleSeq, stSeq = ++statusSeq
    const openSkills = kind === 'agent' && Boolean(skills)
    st.lastRead = Date.now(); st.refreshing = false; st.tab = profileTabs.includes(tab) ? tab : (openSkills ? 'Files' : 'Threads'); st.skillsOpen = openSkills; st.page = 1; st.soul = ''; st.soulError = ''; st.menu = false; st.faceMenu = false; st.confirmArchive = false; st.focusField = null; st.manageSchedules = false; st.target = { kind, id }; st.data = null; st.edit = null; st.error = ''; st.activity = false; st.busy = false; st.loading = true
    st.scheduleLoading = kind === 'agent'; st.scheduleError = ''; st.scheduleReady = false
    st.statusLoading = kind === 'agent'; st.statusError = ''; st.statusReady = false
    redraw()
    if (kind !== 'agent') {
      try {
        const data = await api('GET', path(st.target))
        if (current === ticket) st.data = kind === 'engineer' ? { ...data, applies: data.applies || st.engineers?.applies } : data
      } catch (e) { if (current === ticket) st.error = e.message }
      finally { if (current === ticket) { st.loading = false; redraw() } }
      return
    }
    const base = path(st.target)
    let coreDone = false, pendingSchedule = null, pendingStatus = null
    api('GET', `${base}?part=schedule`).then(res => {
      if (current !== ticket || sSeq !== scheduleSeq) return
      if (!coreDone) { pendingSchedule = { ok: true, res }; return }
      if (!st.data) return
      applySchedule(res); redraw()
    }, e => {
      if (current !== ticket || sSeq !== scheduleSeq) return
      if (!coreDone) { pendingSchedule = { ok: false, error: e }; return }
      if (!st.data) return
      st.scheduleLoading = false; st.scheduleError = e.message; redraw()
    })
    api('GET', `${base}?part=status`).then(res => {
      if (current !== ticket || stSeq !== statusSeq) return
      if (!coreDone) { pendingStatus = { ok: true, res }; return }
      if (!st.data) return
      applyStatus(res); redraw()
    }, e => {
      if (current !== ticket || stSeq !== statusSeq) return
      if (!coreDone) { pendingStatus = { ok: false, error: e }; return }
      if (!st.data) return
      st.statusLoading = false; st.statusError = e.message; redraw()
    })
    try {
      const data = await api('GET', `${base}?part=core`)
      if (current !== ticket) return
      coreDone = true
      if (data.agent?.id && data.agent.id !== id && data.identity?.former_ids?.includes(id)) {
        st.target = { kind, id: data.agent.id }
        changedAgent(data.agent, { previousId: id })
      }
      st.data = {
        ...data,
        schedule: Array.isArray(data.schedule) ? data.schedule : [],
        status: data.status && typeof data.status === 'object' ? { ...data.status } : null,
      }
      if (pendingSchedule) {
        if (pendingSchedule.ok) applySchedule(pendingSchedule.res)
        else { st.scheduleLoading = false; st.scheduleError = pendingSchedule.error.message }
      }
      if (pendingStatus) {
        if (pendingStatus.ok) applyStatus(pendingStatus.res)
        else { st.statusLoading = false; st.statusError = pendingStatus.error.message }
      }
      if (data.files?.soul?.root && data.files.soul.exists !== false) {
        const ref = data.files.soul
        api('GET', `/files/read?${new URLSearchParams({ root: ref.root, path: ref.path })}`).then(file => { if (current === ticket) { st.soul = soulExcerpt(file.text); redraw() } }).catch(e => { if (current === ticket) { st.soulError = e.message; redraw() } })
      }
    } catch (e) {
      if (current === ticket) {
        coreDone = true; st.error = e.message
        st.scheduleLoading = false; st.statusLoading = false
      }
    } finally { if (current === ticket) { st.loading = false; redraw() } }
  }
  async function retrySchedule() {
    if (!st.target || st.target.kind !== 'agent' || st.scheduleLoading) return
    const current = ticket, seq = ++scheduleSeq
    st.scheduleLoading = true; st.scheduleError = ''; redraw()
    try {
      const res = await api('GET', `${path(st.target)}?part=schedule`)
      if (current !== ticket || seq !== scheduleSeq || !st.data) return
      applySchedule(res)
    } catch (e) {
      if (current !== ticket || seq !== scheduleSeq) return
      st.scheduleLoading = false; st.scheduleError = e.message
    } finally {
      if (current === ticket && seq === scheduleSeq) redraw()
    }
  }
  async function retryStatus() {
    if (!st.target || st.target.kind !== 'agent' || st.statusLoading) return
    const current = ticket, seq = ++statusSeq
    st.statusLoading = true; st.statusError = ''; redraw()
    try {
      const res = await api('GET', `${path(st.target)}?part=status`)
      if (current !== ticket || seq !== statusSeq || !st.data) return
      applyStatus(res)
    } catch (e) {
      if (current !== ticket || seq !== statusSeq) return
      st.statusLoading = false; st.statusError = e.message
    } finally {
      if (current === ticket && seq === statusSeq) redraw()
    }
  }
  async function patch(body, customPath = null) {
    if (st.busy || !st.target) return false
    const current = ticket, target = st.target
    mutation++
    st.busy = true; st.error = ''; redraw()
    try {
      const result = await api('PATCH', customPath || path(target), body)
      const nextId = target.kind === 'agent' && !customPath ? (result.agent?.id || target.id) : target.id
      const previousId = target.kind === 'agent' && !customPath
        ? (result.renamed_from || (nextId !== target.id ? target.id : null))
        : null
      if (current === ticket && target.kind === 'agent' && !customPath && nextId !== target.id) {
        st.target = { ...target, id: nextId }
      }
      if (target.kind === 'agent' && !customPath) {
        changedAgent(result.agent, previousId ? { previousId } : undefined)
      }
      if (current !== ticket) return true
      if (customPath) {
        if (customPath.startsWith('/plugins/')) st.data.plugins = st.data.plugins.map(p => p.id === result.plugin ? { ...p, values: result.values } : p)
        else if (target.kind === 'agent' && customPath.startsWith('/schedules/')) {
          const seq = ++scheduleSeq
          const updated = await api('GET', `${path(st.target)}?part=schedule`)
          if (current !== ticket || seq !== scheduleSeq) return true
          applySchedule(updated)
        } else {
          const updated = await api('GET', path(st.target))
          if (current !== ticket) return true
          st.data = updated
        }
      } else if (target.kind === 'engineer') {
        st.engineers = result
        st.data = target.id === 'default' ? { project: 'default', ...result.default, applies: result.applies } : { ...result.engineers.find(r => r.project === target.id), applies: result.applies }
      } else if (target.kind === 'agent') {
        const prev = st.data || {}
        st.data = {
          ...prev,
          ...result,
          schedule: Array.isArray(result.schedule) ? result.schedule : (prev.schedule || []),
          status: result.status && typeof result.status === 'object' ? { ...result.status } : (prev.status ?? null),
        }
        if (Array.isArray(result.schedule)) { scheduleSeq++; applySchedule(result) }
        if (result.status && typeof result.status === 'object') { statusSeq++; applyStatus(result) }
      } else { st.data = result; if (target.kind === 'reviewer') st.reviewer = result }
      st.edit = null
      return true
    } catch (e) { if (current === ticket) st.error = e.message; return false }
    finally { if (current === ticket) { st.busy = false; redraw() } }
  }
  async function reviewerInstructions() {
    if (st.edit?.field === 'reviewer-instructions') { st.edit = null; redraw(); return }
    const reading = st.edit = { field: 'reviewer-instructions', loading: true }
    redraw()
    try { reading.text = (await api('GET', '/system/reviewer/instructions')).text }
    catch { reading.text = null }
    finally { reading.loading = false; if (st.edit === reading) redraw() }
  }
  async function refresh() {
    if (!st.data || st.loading || st.busy || st.edit || st.refreshing || st.scheduleLoading || st.statusLoading || Date.now() - st.lastRead < 15000) return
    const current = ticket, version = mutation, target = st.target
    st.refreshing = true; st.lastRead = Date.now()
    if (target.kind === 'agent') {
      const base = path(target)
      try {
        const [coreRes, schedRes, statusRes] = await Promise.allSettled([
          api('GET', `${base}?part=core`),
          api('GET', `${base}?part=schedule`),
          api('GET', `${base}?part=status`),
        ])
        if (current === ticket && version === mutation && !st.busy && !st.edit) {
          if (coreRes.status === 'fulfilled') {
            const data = coreRes.value
            const redirected = data.agent?.id && data.agent.id !== target.id
              && data.identity?.former_ids?.includes(target.id)
            if (redirected) st.target = { ...target, id: data.agent.id }
            if (redirected || JSON.stringify(data.agent) !== JSON.stringify(st.data.agent)) {
              changedAgent(data.agent, redirected ? { previousId: target.id } : undefined)
            }
            st.data = { ...st.data, ...data, schedule: st.data.schedule, status: st.data.status }
            st.error = ''
          } else {
            st.error = coreRes.reason.message
          }
          if (schedRes.status === 'fulfilled') applySchedule(schedRes.value)
          else { st.scheduleError = schedRes.reason.message; st.scheduleLoading = false }
          if (statusRes.status === 'fulfilled') applyStatus(statusRes.value)
          else { st.statusError = statusRes.reason.message; st.statusLoading = false }
        }
      } finally { if (current === ticket) { st.refreshing = false; redraw() } }
      return
    }
    try {
      const data = await api('GET', path(target))
      if (current === ticket && version === mutation && !st.busy && !st.edit) {
        st.data = data
      }
    } catch (e) { if (current === ticket && version === mutation) st.error = e.message }
    finally { if (current === ticket) { st.refreshing = false; redraw() } }
  }
  async function face(file = null) {
    if (st.busy || !st.target) return
    const current = ticket, target = st.target
    mutation++
    st.busy = true; st.error = ''; redraw()
    try {
      const form = new FormData(); if (file) form.append('file', file, file.name)
      const response = await fetch(`/api/agents/${enc(target.id)}/face`, { method: file ? 'PUT' : 'DELETE', ...(file ? { body: form } : {}) })
      const body = await response.json(); if (!response.ok) throw new Error(body.error)
      const data = await api('GET', `${path(target)}?part=core`); changedAgent(data.agent)
      if (current === ticket) {
        st.data = { ...(st.data || {}), ...data, schedule: st.data?.schedule || [], status: st.data?.status ?? null }
        st.edit = null; st.faceMenu = false
      }
    } catch (e) { if (current === ticket) st.error = e.message }
    finally { if (current === ticket) { st.busy = false; redraw() } }
  }
  async function archive() {
    if (st.busy || !st.confirmArchive) return false
    const current = ticket, target = st.target
    mutation++
    st.busy = true; st.error = ''; redraw()
    try {
      const result = await api('POST', `${path(target)}/archive`, {})
      // The host answers the agent as its id, a string (found by the first-day
      // walk, 2026-11-16): spread as an object it carried no id, and Chats kept
      // showing the archived agent until a reload.
      changedAgent({ ...agentRow(result.agent), id: agentId(result.agent) ?? target.id, archived: result.archived })
      if (current === ticket) { st.data.identity.archived = result.archived; st.confirmArchive = false }
      return true
    } catch (e) { if (current === ticket) st.error = e.message; return false }
    finally { if (current === ticket) { st.busy = false; redraw() } }
  }
  async function archived() {
    st.directoryError = ''; redraw()
    try { st.archived = (await api('GET', '/agents?archived=1')).agents.filter(a => a.archived); recordFaceSlots(st.archived) }
    catch (e) { st.directoryError = e.message }
    redraw()
  }
  async function restore(id) {
    if (st.directoryBusy) return
    st.directoryBusy = true; st.directoryError = ''; redraw()
    try {
      const result = await api('POST', `/agents/${enc(id)}/restore`, {})
      const restored = agentId(result.agent) ?? id
      // The answer names the agent by id only; Chats needs its name and face back.
      let row = agentRow(result.agent)
      if (!row.name) { try { row = (await api('GET', `/agents/${enc(restored)}?part=core`)).agent ?? {} } catch { row = {} } }
      changedAgent({ ...row, id: restored, archived: null }); await archived()
    }
    catch (e) { st.directoryError = e.message }
    finally { st.directoryBusy = false; redraw() }
  }
  // Which agent hears when something in Loam needs attention (2026-11-19):
  // one host setting, `system.persona`; null puts the first agent back.
  async function hears(persona) {
    if (st.attentionBusy) return
    st.attentionBusy = true; st.attentionError = ''; redraw()
    try { st.attention = await api('PATCH', '/system/persona', { persona: persona || null }) }
    catch (e) { st.attentionError = e.message }
    finally { st.attentionBusy = false; redraw() }
  }
  return { st, load, retrySchedule, retryStatus, directory, patch, refresh, reviewerInstructions, face, archive, archived, restore, hears }
}

export function mountProfile(host, { controller = host.profiles, activity = host.profileActivity } = {}) {
  const c = controller, { st } = c
  const surface = host.panelId === 'side' ? 'side' : c === host.profiles ? 'page' : 'settings'
  const prefix = surface === 'page' ? 'profile' : `${surface}-profile`
  const providerName = id => providerDisplayName(id, host.state.providers)
  const group = (title, rows, foot = null, limitNote = null) => h('section', { class: 'profile-group', 'aria-label': title }, h('h3', { class: 'kicker', text: title }), h('div', { class: 'rows' }, rows), foot ? h('p', { class: 'footnote', text: foot }) : null, limitNote ? h('p', { class: 'footnote profile-limit-note', text: limitNote }) : null)
  const open = (ref, { folder = false, returnToSettings = false } = {}) => {
    if (!ref?.root || ref.exists === false) return
    if (surface === 'side' && st.target?.kind === 'agent') {
      const item = host.workspaceHistory.current('side')?.data.item
      if (item) { item.profileTab = st.tab; item.profileSkills = Boolean(st.skillsOpen); host.workspaceHistory.save() }
    } else if (c === host.profiles && st.target?.kind === 'agent') {
      const history = globalThis.history
      history?.replaceState?.({ ...history.state, profileReturn: { id: st.target.id, tab: st.tab, skills: Boolean(st.skillsOpen) } }, '')
    }
    host.goFiles(ref.root, ref.path || '', folder ? { isFile: false, panelLink: true } : {
      isFile: true,
      ...(returnToSettings ? { returnToSettings: true, returnProfile: { tab: st.tab, skills: Boolean(st.skillsOpen) } } : {}),
    })
  }
  const closeSkills = () => {
    if (!st.skillsOpen) return
    st.skillsOpen = false
    if (surface === 'side' && st.target?.kind === 'agent') {
      const item = host.workspaceHistory?.current?.('side')?.data?.item
      if (item && item.profileSkills) { item.profileSkills = false; host.workspaceHistory.save() }
    } else if (c === host.profiles && st.target?.kind === 'agent') {
      const history = globalThis.history
      if (history?.state?.profileReturn?.id === st.target.id && history.state.profileReturn.skills) {
        history.replaceState?.({ ...history.state, profileReturn: { ...history.state.profileReturn, skills: false } }, '')
      }
    }
    host.schedule()
  }
  const file = (title, ref, sub = null, right = null, { folder = false, unavailable = 'Not reachable from Files' } = {}) => ref?.root && ref.exists !== false
    ? settingsRow({ title, sub, right, lead: (folder ? icon.folder : icon.file)(18), onclick: () => open(ref, { folder }) })
    : h('div', { class: 'setrow profile-file-unavailable' }, h('div', { class: 'setrow-who' }, h('div', { class: 'setrow-title', text: title }), h('div', { class: 'setrow-sub', text: ref?.exists === false ? 'Not available' : unavailable })))
  function reviewerDocument(ref) {
    if (ref?.exists === false) return file('Reviewer instructions', ref)
    const reading = st.edit?.field === 'reviewer-instructions' ? st.edit : null
    return [
      settingsRow({ title: 'Reviewer instructions', lead: icon.file(18), onclick: c.reviewerInstructions, props: { 'aria-expanded': Boolean(reading) } }),
      reading && (typeof reading.text === 'string'
        ? h('div', { class: 'md reviewer-document' }, markdown(reading.text))
        : reading.loading
          ? h('p', { class: 'note', role: 'status', text: 'Reading instructions…' })
          : h('p', { class: 'note', role: 'status' }, 'Instructions are unavailable.', ' ', askAgentButton({ message: 'Instructions are unavailable.', surface: 'reviewer-instructions', page: 'Settings › Agents › Reviewer', inThread: false, variant: 'inline', compact: true }))),
    ]
  }
  function selectOptions(choices, value) {
    const sources = [...new Set(choices.map(o => o.source).filter(Boolean))]
    const renderOpt = o => h('option', { value: o.id ?? '', selected: (o.id ?? '') === (value ?? ''), disabled: o.disabled, text: o.name || o.label || o.id })
    if (sources.length < 2) return choices.map(renderOpt)
    const ungrouped = choices.filter(o => !o.source)
    return [
      ...ungrouped.map(renderOpt),
      ...sources.map(src => h('optgroup', { label: src }, choices.filter(o => o.source === src).map(renderOpt))),
    ]
  }
  function select(label, value, choices, choose, { fixed = false, hint = null, hintId = null, disabled = false } = {}) {
    if (fixed) return h('div', { class: 'profile-choice', key: label }, h('span', { class: 'setrow-title', text: label }), h('span', { class: 'profile-fixed', text: choices.find(o => o.id === value)?.name || value }))
    return h('label', { class: `profile-choice${label === 'Provider' ? ' profile-choice-provider' : ''}${hint ? ' profile-choice-hinted' : ''}`, key: label }, h('span', { class: 'setrow-title', text: label }),
      h('span', { class: 'settings-select' }, h('select', { 'aria-label': label, 'aria-describedby': hintId, disabled: st.busy || disabled, onchange: e => choose(e.target.value || null) },
        selectOptions(choices, value)), icon.chevronDown(14)),
      hint ? h('span', { class: 'setrow-sub profile-choice-hint', id: hintId, text: hint }) : null)
  }
  function runs(data, kind) {
    const defaults = kind === 'agent' ? data.defaults : data
    const effective = defaults.effective || {}, provider = host.state.providers.find(p => p.id === effective.provider)
    const own = kind === 'agent' ? defaults : kind === 'engineer' ? data.own || {} : data
    const allowed = kind === 'agent' ? ['claude-code', 'codex', 'antigravity', 'opencode'] : data.providers || [effective.provider].filter(Boolean)
    const configured = own.provider ?? (effective.source === 'record' ? effective.provider : null)
    const inherited = effective.source === 'default' ? 'Default' : 'Automatic'
    const reviewer = kind === 'reviewer' ? data.automatic : null
    const automaticProvider = reviewer ? reviewer.provider : effective.provider
    const fallback = reviewer?.fallback
    const providerHint = fallback
      ? `${providerName(configured)} is disconnected. ${automaticProvider ? 'Using Automatic until it reconnects.' : 'Connect a provider to resume reviews.'}`
      : !configured && reviewer ? ({ only_connected: 'Your only connected provider.', different: 'A different provider from your agents.', fewest: 'The provider used by the fewest agents.' })[reviewer?.reason]
      : kind === 'agent' ? (PROVIDER_CHOICE_NOTE[effective.provider] ?? null)
      : null
    const providerHintId = providerHint ? (kind === 'reviewer' ? 'reviewer-provider-hint' : 'agent-provider-hint') : null
    const providerOptions = [
      { id: '', name: automaticProvider ? `${inherited} · ${providerName(automaticProvider)}` : 'No provider connected' },
      ...allowed.map(id => ({ id, name: providerName(id), disabled: !host.state.providers.find(p => p.id === id)?.connected })),
    ]
    const models = modelChoicesOf(provider)
    const activeModel = effective.model || (effective.provider === 'opencode' ? defaultsOf(provider).model : null)
    const isAgy = effective.provider === 'antigravity'
    const activeVariant = isAgy && isVariantModel(provider, activeModel)
    const ownBaseModel = own.model ? baseModelId(provider, own.model) : null
    const activeBaseModel = activeModel ? baseModelId(provider, activeModel) : null
    const activeBaseName = activeBaseModel
      ? (models.find(m => m.id === activeBaseModel)?.name || modelLabel(provider, activeModel).name || activeModel)
      : null
    const activeParsed = isAgy && activeModel ? parseModelEffort(activeModel, listedModelName(provider, activeModel)) : { encoded: false, level: null }
    const efforts = effortsOf(provider, activeModel)
    const showThinking = Boolean(effective.provider) && (efforts.length > 0 || Boolean(own.effort))
    const automatic = [{ id: '', name: `Default${(!own.model || fallback) && activeBaseName ? ` · ${activeBaseName}` : ''}` }]
    const choices = [...automatic, ...models]
    if (ownBaseModel && !models.some(m => m.id === ownBaseModel)) {
      choices.push({ id: ownBaseModel, name: modelLabel(provider, own.model).name || own.model, disabled: true })
    }
    let levels, selectedEffort
    if (activeVariant) {
      const activeLevel = activeParsed.level
      if (own.model && !fallback) {
        selectedEffort = own.effort || activeLevel || null
        levels = [...efforts]
        if (selectedEffort && !levels.some(e => e.id === selectedEffort)) {
          levels.push({ id: selectedEffort, name: selectedEffort, disabled: true })
        }
      } else {
        selectedEffort = fallback ? null : (own.effort || null)
        levels = [{ id: '', name: `Default${activeLevel ? ` · ${activeLevel}` : ''}` }, ...efforts]
      }
    } else {
      selectedEffort = fallback ? null : own.effort
      levels = [{ id: '', name: `Default${!own.effort && effective.effort ? ` · ${effective.effort}` : ''}` }, ...efforts]
      if (own.effort && !efforts.some(e => e.id === own.effort)) levels.push({ id: own.effort, name: own.effort, disabled: true })
    }
    const chooseModel = value => {
      if (!value) {
        c.patch({ model: null, ...(own.effort && !effortFits(provider, null, own.effort) ? { effort: null } : {}) })
        return
      }
      if (isAgy && isVariantModel(provider, value)) {
        const currentLevel = own.effort || activeParsed.level || effective.effort || null
        const concrete = resolveVariantModel(provider, value, currentLevel)
        c.patch({ model: concrete, ...(own.effort ? { effort: null } : {}) })
        return
      }
      c.patch({ model: value, ...(!effortFits(provider, value, own.effort) ? { effort: null } : {}) })
    }
    const chooseEffort = value => {
      if (activeVariant) {
        if (!value) {
          if (own.effort) c.patch({ effort: null })
          return
        }
        const concrete = resolveVariantModel(provider, activeBaseModel, value)
        c.patch({ model: concrete, ...(own.effort ? { effort: null } : {}) })
        return
      }
      c.patch({ effort: value })
    }
    const applies = kind === 'agent' ? 'The default for new threads, wakes and scheduled runs. Any thread can still choose its own.'
      : kind === 'engineer' ? 'Applies to the next job. Running jobs keep their settings.' : 'Applies to the next run.'
    return group('Runs on', [
      select('Provider', configured, providerOptions, value => c.patch({ provider: value }),
        { hint: providerHint, hintId: providerHintId }),
      effective.provider ? select('Model', fallback ? null : ownBaseModel, choices, chooseModel, { disabled: fallback }) : null,
      showThinking ? select('Thinking', selectedEffort, levels, chooseEffort, { disabled: fallback }) : null,
      kind === 'engineer' && effective.provider ? ['quick', 'standard', 'hard'].flatMap(tier => {
        const setting = effective.tiers?.[tier], rawValue = setting?.from === 'tier' ? setting.model : null
        const fallbackModel = setting?.model || activeModel
        const tierModel = rawValue || fallbackModel
        const tierBaseValue = rawValue ? baseModelId(provider, rawValue) : null
        const fallbackBase = fallbackModel ? baseModelId(provider, fallbackModel) : null
        const fallbackBaseName = fallbackBase
          ? (models.find(m => m.id === fallbackBase)?.name || modelLabel(provider, fallbackModel).name || fallbackBase)
          : null
        const options = [{ id: '', name: `Default${setting?.from === 'model' && fallbackBaseName ? ` · ${fallbackBaseName}` : ''}` }, ...models]
        if (tierBaseValue && !models.some(m => m.id === tierBaseValue)) {
          options.push({ id: tierBaseValue, name: modelLabel(provider, rawValue).name || rawValue, disabled: true })
        }
        const tierLabel = tier[0].toUpperCase() + tier.slice(1)
        const modelRow = select(tierLabel, tierBaseValue, options, nextBase => {
          if (!nextBase) {
            c.patch({ tiers: { [tier]: null } })
            return
          }
          if (isAgy && isVariantModel(provider, nextBase)) {
            const prevLevel = parseModelEffort(tierModel, listedModelName(provider, tierModel)).level
            c.patch({ tiers: { [tier]: resolveVariantModel(provider, nextBase, prevLevel) } })
            return
          }
          c.patch({ tiers: { [tier]: nextBase } })
        }, {
          hint: { quick: 'Small mechanical jobs', standard: 'Most work', hard: 'Design-heavy and subtle work' }[tier], hintId: `engineer-tier-${tier}-hint`,
        })
        if (isAgy && tierModel && isVariantModel(provider, tierModel)) {
          const tierEfforts = effortsOf(provider, tierModel)
          const tierLevel = parseModelEffort(tierModel, listedModelName(provider, tierModel)).level
          const tierBase = baseModelId(provider, tierModel)
          const tierLevels = rawValue
            ? [...tierEfforts, ...(tierLevel && !tierEfforts.some(e => e.id === tierLevel) ? [{ id: tierLevel, name: tierLevel, disabled: true }] : [])]
            : [{ id: '', name: `Default${tierLevel ? ` · ${tierLevel}` : ''}` }, ...tierEfforts]
          const effortRow = select(`${tierLabel} thinking`, rawValue ? tierLevel : null, tierLevels, nextLevel => {
            if (!nextLevel) {
              c.patch({ tiers: { [tier]: null } })
              return
            }
            c.patch({ tiers: { [tier]: resolveVariantModel(provider, tierBase, nextLevel) } })
          })
          return [modelRow, effortRow]
        }
        return [modelRow]
      }) : null,
      kind === 'engineer' && data.own && data.project !== 'default' ? settingsRow({ title: data.platform ? 'Use the built-in settings' : 'Use the default engineer settings', onclick: () => c.patch({ provider: null }) }) : null,
    ], applies, defaults.not_honoured?.[0] ?? null)
  }
  function switchRow(title, sub, value, choose) {
    return h('div', { class: 'setrow profile-switch' }, h('div', { class: 'setrow-who' }, h('div', { class: 'setrow-title', text: title }), sub ? h('div', { class: 'setrow-sub', text: sub }) : null),
      h('button', { class: 'schedule-switch', role: 'switch', 'aria-label': title, 'aria-checked': String(value), disabled: st.busy, onclick: () => choose(!value) }, h('span')))
  }
  function editor(field, value, save, { time = false, label = field, help = null } = {}) {
    if (st.edit?.field !== field) return null
    const e = st.edit
    return h('form', { class: 'profile-editor', key: `edit:${field}`, onsubmit: event => { event.preventDefault(); save(e.value) } },
      h('label', { for: `${prefix}-${field}`, text: label }),
      h('input', { id: `${prefix}-${field}`, class: 'field-input', type: time ? 'time' : 'text', value: e.value, disabled: st.busy, required: time, onkeydown: event => { if (event.key === 'Escape' && !st.busy) { event.preventDefault(); event.stopPropagation(); st.edit = null; st.error = ''; host.schedule() } }, maxlength: field === 'display' ? 40 : undefined, oninput: event => { e.value = event.target.value } }),
      help ? h('p', { class: 'note', text: help }) : null,
      h('div', { class: 'profile-actions' }, h('button', { class: 'pillbtn primary', type: 'submit', disabled: st.busy, text: st.busy ? 'Saving…' : 'Save' }), h('button', { class: 'pillbtn', type: 'button', disabled: st.busy, text: 'Cancel', onclick: () => { st.edit = null; st.error = ''; host.schedule() } })))
  }
  const edit = (field, value) => { if (st.busy) return; st.edit = { field, value: value || '' }; st.focusField = field; st.error = ''; host.schedule() }
  function scheduleRows(rows, provider = null) {
    return rows.map(row => {
      const choice = runChoiceWords(row, provider)
      const meta = [row.plain || row.schedule, row.next_fire ? `Next ${when(row.next_fire)}` : 'No next run'].filter(Boolean).join(' · ')
      const sub = choice ? [meta, h('span', { class: 'schedule-run-choice', text: choice })] : meta
      return h('div', { class: 'profile-schedule', key: row.name },
        h('div', { class: 'profile-schedule-top' }, settingsRow({ title: row.label || row.name, sub, onclick: () => st.edit?.field === row.name ? (st.edit = null, host.schedule()) : edit(row.name, row.schedule) }),
          h('button', { class: 'schedule-switch', role: 'switch', 'aria-label': `${row.label || row.name} enabled`, 'aria-checked': String(row.enabled), disabled: st.busy, onclick: () => c.patch({ enabled: !row.enabled }, `/schedules/${enc(st.target.id)}/${enc(row.name)}`) }, h('span'))),
        st.edit?.field === row.name ? h('div', {}, h('p', { class: 'note', text: row.last_fire ? `Last run ${when(row.last_fire.ts, true)} · ${row.last_fire.outcome || 'Result unknown'}` : 'No run yet' }),
          editor(row.name, row.schedule, value => c.patch({ schedule: value }, `/schedules/${enc(st.target.id)}/${enc(row.name)}`), { label: 'Schedule (PT)', help: 'Daily, weekdays, weekends, or Mondays and Thursdays at 05:00 PT.' }), row.file ? file('Instructions', row.file) : null) : null)
    })
  }
  function pluginRows(plugin, agent) {
    return group(plugin.name, plugin.fields.map(field => {
      const save = value => c.patch({ values: { [field.id]: value } }, `/plugins/${enc(plugin.id)}/agents/${enc(agent)}`)
      if (field.choices?.length) return select(field.label, plugin.values?.[field.id] ?? field.default, field.choices, save)
      return h('label', { class: 'profile-choice', key: field.id }, h('span', { class: 'setrow-title', text: field.label }), h('input', { class: 'field-input', 'aria-label': field.label, maxlength: 200, value: plugin.values?.[field.id] ?? field.default ?? '', disabled: st.busy, onchange: e => save(e.target.value) }))
    }))
  }
  function recent(agent, project = null) {
    return group(project ? 'Recent jobs' : 'Recent', [
      activity.view({ embedded: true, compact: !st.activity, limit: st.activity ? null : 4, project }),
      !st.activity ? settingsRow({ title: project ? 'All jobs' : 'All activity', onclick: () => { st.activity = true; host.schedule() } }) : null,
    ])
  }
  function skillsView(agent, data, name) {
    const items = Array.isArray(data.files?.skills?.items) ? data.files.skills.items : []
    const total = data.files?.skills?.count ?? items.length
    const groups = [
      { scope: 'personal', title: `${name}’s skills` },
      { scope: 'shared', title: 'Shared with every agent' },
      { scope: 'loam', title: 'Loam’s own' },
    ].map(({ scope, title }) => {
      const rows = items.filter(item => item.scope === scope)
      if (!rows.length) return null
      return group(title, rows.map(skill => settingsRow({
        key: `${skill.scope}:${skill.name}`,
        title: skill.name,
        sub: skill.description || null,
        lead: icon.file(18),
        onclick: () => open(skill.file, { returnToSettings: surface === 'settings' }),
        props: { class: 'setrow profile-skill-row', type: 'button' },
      })))
    }).filter(Boolean)
    return [h('div', { class: 'agent-profile profile-skills-view', key: `agent-skills:${agent}` },
      h('header', { class: 'sheet-head profile-skills-head' },
        h('div', { class: 'display sheet-title', role: 'heading', 'aria-level': '2', tabindex: '-1', text: 'Skills' }),
        h('div', { class: 'note', text: `${name} · ${total} ${total === 1 ? 'skill' : 'skills'}` })),
      h('div', { class: 'profile-skills-body' },
        ...(groups.length ? groups : [emptyState({ object: 'folder', size: 'small', level: 'h3', title: 'No skills yet', body: `Skills ${name} can use show up here.`, props: { class: 'profile-empty' } })])))]
  }
  function body(agent) {
    if (st.target?.kind !== 'agent' || st.target.id !== agent) return [h('p', { role: 'status', text: 'Loading profile…' })]
    if (!st.data) return loading()
    const data = st.data, look = agentLook(agent, host.state.agents), name = data.identity.display
    if (st.skillsOpen && Array.isArray(data.files?.skills?.items)) return skillsView(agent, data, name)
    const isArchived = Boolean(data.identity.archived)
    const threadSource = host.profileThreads || host.threads
    const threadsSt = threadSource.st || {}
    const threads = (threadsSt.threads || []).filter(t => t.default === agent || t.members?.some(m => m.persona === agent))
    const threadsPending = !threads.length && (Boolean(threadsSt.loading) || threadsSt.checked === false)
    const threadsFailed = !threads.length && !threadsPending && Boolean(threadsSt.error) && !threadsSt.available
    const pageSize = 12, pages = Math.max(1, Math.ceil(threads.length / pageSize))
    st.page = Math.min(st.page, pages)
    const tabs = profileTabs
    const chooseTab = tab => { st.tab = tab; st.edit = null; st.faceMenu = false; st.menu = false; host.schedule() }
    const faceSrc = data.identity.face === null ? null : data.identity.face?.url?.replace(/^\/v1\//, '/api/') || look.imageSrc
    const upload = h('input', { type: 'file', accept: 'image/png,image/jpeg,image/webp,image/gif', hidden: true, 'aria-label': 'Upload face', onchange: e => { const f = e.target.files[0]; if (f) c.face(f); e.target.value = '' } })
    const skillsRow = Array.isArray(data.files.skills?.items)
      ? settingsRow({
          title: 'Skills',
          lead: icon.folder(18),
          right: h('span', { class: 'setrow-value', text: String(data.files.skills.count ?? data.files.skills.items.length) }),
          onclick: () => { st.skillsOpen = true; st.edit = null; st.faceMenu = false; st.menu = false; host.schedule() },
        })
      : file('Skills', data.files.skills, null, h('span', { class: 'setrow-value', text: String(data.files.skills?.count ?? '') }), { folder: true })
    const files = [file('Open workspace', data.files.workspace, null, null, { folder: true }), file('Soul', data.files.soul),
      data.files.understanding && data.files.understanding.exists !== false ? file('Understanding', data.files.understanding) : null,
      data.files.config && data.files.config.exists !== false ? file('Config', data.files.config) : null,
      group('Memory', Object.entries(data.files.memory || {}).map(([key, ref]) => file(({ map: 'Every run', folder: 'Memory folder' })[key] || key, ref, null, null, { folder: key === 'folder' }))),
      skillsRow]
    const statusLine = () => {
      if (isArchived) return h('p', { class: 'profile-status note', text: 'Archived' })
      if (st.statusLoading) return h('p', { class: 'profile-status note', role: 'status', text: 'Checking status…' })
      if (st.statusError) {
        return h('p', { class: 'profile-status note profile-status-error', role: 'alert', 'data-error-handoff': 'own' },
          st.statusError,
          h('button', { class: 'profile-status-retry', type: 'button', text: 'Try again', onclick: () => c.retryStatus?.() }))
      }
      const statusText = profileStatus(data.status || {}, { scheduleLoading: Boolean(st.scheduleLoading) })
      if (data.status?.box_read === false) {
        return h('p', { class: 'profile-status note' },
          statusText,
          h('button', { class: 'profile-status-retry', type: 'button', text: 'Try again', onclick: () => c.retryStatus?.() }))
      }
      return h('p', { class: 'profile-status note', role: st.scheduleLoading ? 'status' : null, text: statusText })
    }
    return [h('div', { class: 'agent-profile', key: `agent-profile:${agent}` },
      h('header', { class: 'profile-hero' },
        upload,
        h('div', { class: 'profile-identity' },
          h('button', { class: 'profile-face', disabled: st.busy, 'data-profile-face': surface, 'aria-label': `Change ${name}’s face`, 'aria-haspopup': 'dialog', 'aria-expanded': String(Boolean(st.faceMenu)), onclick: () => { st.menu = false; st.faceMenu = !st.faceMenu; host.schedule() } }, blob({ ...look, imageSrc: faceSrc }, { size: 64, font: 28 })),
          h('div', {}, st.edit?.field === 'display' ? editor('display', name, value => c.patch({ display: value }), { label: 'Display name' }) : h('button', { class: 'profile-name display', disabled: st.busy, 'aria-label': `Rename ${name}`, text: name, onclick: () => edit('display', name) }),
            statusLine()),
          h('button', { class: 'iconbtn profile-menu-button', 'data-profile-actions': surface, 'aria-label': 'Agent actions', 'aria-haspopup': 'menu', 'aria-expanded': String(Boolean(st.menu)), onclick: () => { st.faceMenu = false; st.menu = !st.menu; host.schedule() } }, icon.dots(20))),
        st.menu ? menuSurface(h('div', { class: 'popover profile-actions-menu', role: 'menu', key: 'profile-menu' },
          settingsRow({ title: 'Archive agent', onclick: () => { st.menu = false; st.confirmArchive = true; host.schedule() }, props: { role: 'menuitem', disabled: st.busy || isArchived } })),
          { title: 'Agent actions', heading: false, anchored: true, width: 220, anchor: `[data-profile-actions="${surface}"]`, close: () => { st.menu = false; host.schedule() } }) : null,
        st.faceMenu ? menuSurface(h('div', { class: 'popover profile-face-menu', key: 'profile-face-menu' },
          h('div', { class: 'profile-face-preview', 'aria-hidden': 'true' },
            blob({ ...look, imageSrc: faceSrc }, { size: 96, font: 40 })),
          h('div', { class: 'popdiv' }),
          h('div', { class: 'profile-face-menu-actions', role: 'menu', 'aria-label': `${name}’s face options` },
            settingsRow({ title: 'Upload a picture', lead: icon.image(18), onclick: () => { st.faceMenu = false; upload.click(); host.schedule() }, props: { role: 'menuitem', disabled: st.busy } }),
            data.identity.face ? settingsRow({ title: 'Use the theme’s face', lead: icon.refresh(18), onclick: () => { st.faceMenu = false; c.face() }, props: { role: 'menuitem', disabled: st.busy } }) : null)),
          { title: `${name}’s face`, heading: false, width: 280, anchor: `[data-profile-face="${surface}"]`, close: () => { st.faceMenu = false; host.schedule() } }) : null,
        st.soul ? h('blockquote', { class: 'profile-soul', cite: data.files.soul?.path }, h('p', { text: st.soul }), h('cite', { text: 'From the soul' })) : null,
        st.soulError ? h('p', { class: 'note', role: 'status' }, st.soulError, ' ', askAgentButton({ message: st.soulError, surface: 'agent-soul', page: 'Agent profile', inThread: false, variant: 'inline', compact: true })) : null,
        h('div', { class: 'profile-actions' },
          h('button', { class: `pillbtn primary${!st.edit && !st.confirmArchive && !(st.tab === 'Schedules' && st.manageSchedules) ? '' : ' quiet-primary'}`, disabled: isArchived, onclick: () => host.threads.create(agent) }, icon.plus(16), 'New thread'),
          h('button', { class: 'pillbtn', text: 'Read soul', disabled: !data.files.soul?.root || data.files.soul.exists === false, onclick: () => open(data.files.soul) }),
          h('button', { class: 'pillbtn', text: 'Change by talking', disabled: isArchived, onclick: async () => { const pending = host.threads.create(agent), opening = host.threads.st.open; await pending; if (host.threads.st.open !== opening || opening?.createFailed) return; const field = host.draft; if (field) { field.value = 'I’d like to change your soul. '; field.focus(); host.schedule() } } })),
        ...notices(),
        st.confirmArchive ? h('div', { class: 'profile-archive-confirm', role: 'alertdialog', 'aria-label': `Archive ${name}?` },
          h('p', { text: `${name} will leave Chats, pickers and mentions. Schedules will stop. Threads and files stay. You can restore this agent from Settings → Agents → Archived.` }),
          h('div', { class: 'profile-actions' }, h('button', { class: 'pillbtn danger', disabled: st.busy, text: st.busy ? 'Archiving…' : 'Archive', onclick: async () => { const target = st.target; if (await c.archive() && st.target === target && (c === host.profiles ? host.state.screen === 'profile' && host.state.profileAgent === agent : host.state.sheet?.detail?.id === agent)) { host.state.sheet = null; host.goHome() } } }), h('button', { class: 'pillbtn', disabled: st.busy, text: 'Cancel', onclick: () => { st.confirmArchive = false; host.schedule() } }))) : null),
      h('div', { class: 'profile-tabs', role: 'tablist', 'aria-label': `${name} profile` }, tabs.map(tab => h('button', { class: 'profile-tab', role: 'tab', id: `${prefix}-tab-${tab}`, 'aria-selected': String(st.tab === tab), 'aria-controls': `${prefix}-content`, tabindex: st.tab === tab ? '0' : '-1', text: tab, onclick: () => chooseTab(tab), onkeydown: e => { if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) { e.preventDefault(); const at = tabs.indexOf(tab); const next = e.key === 'Home' ? tabs[0] : e.key === 'End' ? tabs.at(-1) : tabs[(at + (e.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length]; chooseTab(next); queueMicrotask(() => document.getElementById(`${prefix}-tab-${next}`)?.focus()) } } }))),
      h('div', { class: 'profile-tab-content', key: st.tab, role: 'tabpanel', id: `${prefix}-content`, 'aria-labelledby': `${prefix}-tab-${st.tab}`, tabindex: '0' },
        st.tab === 'Threads' ? [
          threads.length
            ? h('div', { class: 'rows profile-threads' }, threads.slice((st.page - 1) * pageSize, st.page * pageSize).map(t => host.threads.row(t)))
            : threadsPending
              ? h('p', { class: 'note profile-empty', role: 'status', text: 'Loading threads…' })
              : threadsFailed
                ? h('div', { class: 'profile-part-error' },
                    h('p', { class: 'schedule-error', role: 'alert', 'data-error-handoff': 'own', text: threadsSt.error }),
                    errorActions([h('button', { class: 'pillbtn', type: 'button', text: 'Try again', onclick: () => threadSource.load?.() })],
                      { message: threadsSt.error, surface: 'agent-profile-threads', page: 'Agent profile', inThread: false, variant: 'pill' }))
                : emptyState({ object: 'speech', size: 'small', level: 'h3', title: 'No threads yet', body: `Threads with ${name} show up here.`, props: { class: 'profile-empty' } }),
          pages > 1 ? h('nav', { class: 'profile-pagination', 'aria-label': 'Thread pages' }, h('button', { class: 'pillbtn', disabled: st.page === 1, text: 'Previous', onclick: () => { st.page--; host.schedule() } }), h('span', { text: `${st.page} / ${pages}` }), h('button', { class: 'pillbtn', disabled: st.page === pages, text: 'Next', onclick: () => { st.page++; host.schedule() } })) : null]
        : st.tab === 'Activity' ? activity.view({ embedded: true })
        : st.tab === 'Schedules' ? (() => {
          const scheduleProvider = host.state.providers?.find(p => p.id === data.defaults?.effective?.provider) ?? null
          const scheduleBody = st.scheduleLoading
            ? h('p', { class: 'note profile-empty', role: 'status', text: 'Loading schedules…' })
            : st.scheduleError
              ? h('div', { class: 'profile-part-error' },
                  h('p', { class: 'schedule-error', role: 'alert', 'data-error-handoff': 'own', text: st.scheduleError }),
                  errorActions([h('button', { class: 'pillbtn', type: 'button', text: 'Try again', onclick: () => c.retrySchedule?.() })],
                    { message: st.scheduleError, surface: 'agent-profile-schedules', page: 'Agent profile', inThread: false, variant: 'pill' }))
              : data.schedule.length
                ? scheduleRows(data.schedule, scheduleProvider)
                : h('p', { class: 'note profile-empty', text: 'No schedules yet.' })
          return [group('Schedules', [scheduleBody, settingsRow({ title: 'Manage schedules', onclick: () => { host.schedules.load(agent, { seen: true }); st.manageSchedules = true; host.schedule() } })]), st.manageSchedules ? host.schedulePanel(host.schedules, name, scheduleProvider) : null]
        })()
        : st.tab === 'Settings' ? [runs(data, 'agent'), ...data.plugins.filter(p => p.on && p.fields?.length && host.pluginLoader?.st.rows.find(row => row.effective && row.id === p.id)?.on !== false).flatMap(p => {
          const custom = host.registry.entries('agent.profile').filter(entry => entry.owner === p.id)
          return custom.length ? custom.flatMap(entry => host.registry.invoke(entry, 'render', { agent, plugin: p, busy: st.busy, error: st.error,
            save: values => c.patch({ values }, `/plugins/${enc(p.id)}/agents/${enc(agent)}`),
            defaultView: (fields = p.fields) => pluginRows({ ...p, fields }, agent) })) : [pluginRows(p, agent)]
        })] : files))]
  }
  function notices() { return [st.error ? h('p', { class: 'schedule-error', role: 'alert', text: st.error }) : null, st.busy ? h('p', { class: 'note', role: 'status', text: st.confirmArchive ? 'Archiving… This can take up to 20 minutes. Keep this page open.' : 'Saving…' }) : null] }
  function loading() {
    if (st.loading) return [...notices(), h('p', { class: 'note', role: 'status', text: 'Loading…' })]
    return [
      st.error ? h('p', { class: 'schedule-error', role: 'alert', 'data-error-handoff': 'own', text: st.error }) : null,
      errorActions([h('button', { class: 'pillbtn', text: 'Try again', onclick: () => c.load(st.target.kind, st.target.id) })], { message: st.error, surface: 'agent-profile', page: 'Agent profile', inThread: false, variant: 'pill' }),
    ]
  }
  function settingsDetail() {
    const { target, data } = st
    return [...(!data ? loading() : [host.settingsHead(target.kind === 'engineer' ? data.project === 'default' ? 'Every other project' : `${data.project} engineer` : data.name), ...notices(),
        ...(target.kind === 'engineer' ? [runs(data, 'engineer'), data.project === 'default' ? h('p', { class: 'footnote', text: 'Used by projects without their own settings.' }) : null,
          data.deploy_on_land != null ? group('When a job lands', switchRow(data.deploy_label || 'Deploy when a job lands', null, data.deploy_on_land, value => c.patch({ deploy_on_land: value }))) : null,
          data.project !== 'default' ? group('Instructions', file('Project instructions', data.instructions, null, null, { unavailable: "Kept in the project's code, outside Files" })) : null,
          data.project !== 'default' ? recent(null, data.project) : null] : [
          group('Schedule', [settingsRow({ title: data.plain || data.schedule, sub: data.next_fire ? `Next ${when(data.next_fire)}` : 'No next run', onclick: () => edit('reviewer-time', /at (\d\d:\d\d)/.exec(data.schedule)?.[1] || '04:20') }),
            editor('reviewer-time', '', value => c.patch({ schedule: data.schedule.replace(/at \d\d:\d\d/, `at ${value}`) }), { time: true, label: 'Time (PT)' }),
            settingsRow({ title: 'Recurrence', sub: data.schedule, onclick: () => edit('reviewer-schedule', data.schedule) }), editor('reviewer-schedule', '', value => c.patch({ schedule: value }), { label: 'Schedule (PT)', help: 'Daily, weekdays, weekends, or Mondays and Thursdays at 05:00 PT.' })]),
          data.on === false ? h('p', { class: 'note', text: 'The nightly reviewer is off. You can turn it on in Settings → Plugins.' })
            : !data.effective?.provider && !data.automatic?.fallback
              ? h('p', { class: 'note', role: 'status', text: 'Connect a provider in Settings → Connections to run the reviewer.' }) : null,
          runs(data, 'reviewer'), group('Last run', h('p', { class: 'note profile-empty', text: when(data.last_fire, true) || 'No run yet' })), group('Instructions', reviewerDocument(data.instructions)),
        ])])]
  }
  return { body, settingsDetail, closeSkills, syncFocus() {
    if (!st.focusField) return
    const input = globalThis.document?.getElementById(`${prefix}-${st.focusField}`)
    if (!input) return
    input.focus({ preventScroll: true }); if (input.type === 'text') input.select?.()
    st.focusField = null
  } }
}
