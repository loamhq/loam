import { speechGuide } from './guide.js'
import { mount } from './engine.js'
import * as helpers from './dictate.js'
import { createPreferences, dictationStyle } from './settings.js'
import {
  DEFAULT_TALK_TARGET,
  TALK_TARGET_KINDS,
  normalizeTalkTarget,
  orderedAgentsForPicker,
  orderedThreadsForPicker,
  readTalkTarget,
  talkTargetSummary,
  withTalkTarget,
} from './talk-target.js'

const PROVIDER_LABELS = Object.freeze({ google: 'Google', openai: 'OpenAI' })

export function activate(loam) {
  loam.ui.styles.add('page/style.css')
  const store = createPreferences(loam.settings)
  const guide = speechGuide(loam, 'dictation', 'Get better transcripts with a free Gemini key')
  const suggestionKey = 'gemini-suggestion', settingsPath = '/plugins/dictation/settings'
  const talkLocalKey = 'talk-target'
  let provider = null, revision = 0, suggestion = null, slowNotice = null
  let dismissSlowPending = false, dismissingSlow = null
  let disposed = false, launchingTalk = null
  const dismissedKey = 'gemini-suggestion-dismissed'
  let dismissed = loam.settings.get(dismissedKey, false), saving = null, pending = null, settingsRead = 0
  const api = async (...args) => loam.ui.host.api(...args)
  const redraw = () => loam.ui.host.schedule()
  const request = (...args) => (loam.ui.host.fetch ?? fetch)(...args)

  const talkState = {
    loaded: false,
    loading: false,
    saving: false,
    error: '',
    raw: {},
    target: normalizeTalkTarget(loam.settings.get(talkLocalKey, DEFAULT_TALK_TARGET)),
    agents: [],
    threads: [],
  }
  let talkLoadSeq = 0, talkLoadPromise = null

  function seedListsFromHost() {
    const hostAgents = loam.ui.host.state?.agents?.list
    if (Array.isArray(hostAgents) && hostAgents.length) {
      talkState.agents = orderedAgentsForPicker(hostAgents)
    }
    const hostThreads = loam.ui.host.threads?.st?.threads
    if (Array.isArray(hostThreads) && hostThreads.length) {
      talkState.threads = orderedThreadsForPicker(hostThreads)
    }
  }

  async function loadTalkTarget({ force = false } = {}) {
    if (talkState.loaded && !force) return talkState.target
    if (talkLoadPromise && !force) return talkLoadPromise
    const ticket = ++talkLoadSeq
    talkState.loading = true
    talkLoadPromise = (async () => {
      try {
        const res = await loam.data?.state?.get?.('dictation')
        if (disposed || ticket !== talkLoadSeq) return talkState.target
        if (res && typeof res === 'object') {
          const val = res.value && typeof res.value === 'object' ? res.value : {}
          talkState.raw = val
          if (val.talk_target || val.talkTarget) {
            talkState.target = readTalkTarget(val)
            loam.settings.set(talkLocalKey, talkState.target)
          } else {
            talkState.target = normalizeTalkTarget(loam.settings.get(talkLocalKey, DEFAULT_TALK_TARGET))
          }
          talkState.error = ''
        }
      } catch {
        // Keep local/default target if host state is unavailable.
      } finally {
        if (!disposed && ticket === talkLoadSeq) {
          talkState.loaded = true
          talkState.loading = false
          talkLoadPromise = null
          redraw()
        }
      }
      return talkState.target
    })()
    return talkLoadPromise
  }

  async function loadTalkPickerData() {
    seedListsFromHost()
    const tasks = [loadTalkTarget({ force: true })]
    if (loam.data?.request) {
      tasks.push(
        loam.data.request('GET', '/agents')
          .then((res) => {
            if (disposed) return
            const list = Array.isArray(res?.agents) ? res.agents : []
            if (list.length) talkState.agents = orderedAgentsForPicker(list)
          })
          .catch(() => {}),
      )
    }
    if (loam.data?.threads?.list) {
      tasks.push(
        loam.data.threads.list()
          .then((res) => {
            if (disposed) return
            const list = Array.isArray(res?.threads) ? res.threads : []
            talkState.threads = orderedThreadsForPicker(list)
          })
          .catch(() => {}),
      )
    }
    await Promise.all(tasks)
    if (!disposed) redraw()
  }

  async function saveTalkTarget(next) {
    const normalized = normalizeTalkTarget(next)
    talkState.target = normalized
    talkState.error = ''
    loam.settings.set(talkLocalKey, normalized)
    redraw()
    if (!loam.data?.state?.put) return
    talkState.saving = true
    redraw()
    try {
      const merged = withTalkTarget(talkState.raw, normalized)
      const saved = await loam.data.state.put('dictation', merged)
      if (disposed) return
      if (saved?.value && typeof saved.value === 'object') talkState.raw = saved.value
      else talkState.raw = merged
      talkState.loaded = true
      talkState.error = ''
    } catch (err) {
      if (!disposed) talkState.error = err?.message || 'Couldn’t save Talk shortcut target.'
    } finally {
      if (!disposed) {
        talkState.saving = false
        redraw()
      }
    }
  }
  function updateSuggestion() {
    const ticket = ++settingsRead
    return api('GET', settingsPath).then(result => {
      if (ticket !== settingsRead || result.values?.[suggestionKey] !== 'hidden') return
      dismissed = true
      pending = null
      closeSuggestion()
    }).catch(() => {})
  }
  function saveSuggestion() {
    if (saving) return saving
    settingsRead++
    saving = api('PATCH', settingsPath, { values: { [suggestionKey]: 'hidden' } })
      .then(() => loam.settings.set('gemini-dismissal-saved', true))
      .catch(() => {})
      .finally(() => { saving = null })
    return saving
  }
  function closeSuggestion() {
    if (!suggestion) return
    suggestion = null
    redraw()
  }
  function showSuggestion(entry, target) {
    if (dismissed || suggestion || pending || provider !== 'browser') return
    const offer = { entry, target }
    pending = offer
    // Read again so another device's dismissal also follows an already-open tab.
    updateSuggestion().then(() => {
      if (pending !== offer || dismissed || provider !== 'browser') return
      suggestion = offer
      pending = null
      redraw()
    })
  }
  function closeSlowNotice() {
    if (!slowNotice) return
    slowNotice = null
    redraw()
  }
  function persistSlowDismissal() {
    if (dismissingSlow) return dismissingSlow
    dismissSlowPending = true
    dismissingSlow = request('/x/dictation/slow-key/dismiss', { method: 'POST' })
      .then(response => { if (response.ok) dismissSlowPending = false })
      .catch(() => {})
      .finally(() => { dismissingSlow = null })
    return dismissingSlow
  }
  function dismissSlowKey() {
    closeSlowNotice()
    return persistSlowDismissal()
  }
  function reportSlowKey(entry, target, next) {
    if (next && PROVIDER_LABELS[next.provider]) {
      slowNotice = { provider: next.provider, entry, target }
      redraw()
    } else if (slowNotice) {
      closeSlowNotice()
    }
  }
  async function refresh() {
    const id = ++revision
    try {
      const response = await request('/x/dictation/status')
      if (!response.ok) return
      const status = await response.json()
      if (id !== revision) return
      let changed = false
      if (status.provider && provider !== status.provider) {
        provider = status.provider
        if (provider !== 'browser') { pending = null; closeSuggestion() }
        changed = true
      }
      if (slowNotice && (!status.slowKey || status.slowKey.provider !== slowNotice.provider)) {
        slowNotice = null
        changed = true
      }
      if (changed) redraw()
    } catch { /* Keep the last known selection through a connection failure. */ }
  }
  const initialRefresh = refresh()
  updateSuggestion()
  for (const event of ['speech.keys.changed', 'page.visible', 'health.changed', 'plugin.settings.opened']) loam.events.on(event, refresh)
  loam.events.on('page.visible', () => {
    if (loam.settings.get(dismissedKey, false) && !loam.settings.get('gemini-dismissal-saved', false)) saveSuggestion()
    else updateSuggestion()
    if (dismissSlowPending) persistSlowDismissal()
  })
  loam.events.on('plugin.secrets.changed', ({ id }) => { if (id === 'dictation') refresh() })
  const owners = loam.ui.host.panelHosts?.() ?? [loam.ui.host]
  const mounts = new Map(owners.map(owner => {
    const local = { rec: null, takeNotice: null,
      mics: { loaded: false, list: [], named: false, error: '' },
      termsNote: { loaded: false, found: false, path: null, vaultPath: null, terms: [], readAt: null, error: '' } }
    Object.defineProperty(local, 'dictation', { get: () => store.dictation, set: value => { store.dictation = value } })
    const panel = owner.panelId ?? 'main'
    const context = loam.ui.extension({ host: owner, state: local, store, helpers: { ...helpers, provider: () => provider, guide,
      browserTakeLanded: target => showSuggestion(panel, target),
      slowKeyReported: (next, target) => reportSlowKey(panel, target, next),
      captureStarted: () => loam.events.emit('audio.capture', {}),
    } })
    const host = context.host, service = context.attach(mount(host, loam.ui))
    return [panel, { local, host, service }]
  }))
  const at = context => mounts.get(context?.host?.panelId ?? context?.panel ?? 'main')
  loam.places.composer.tool.add({ id: 'dictation.state', slot: 'state', render: context => {
    const take = at(context)?.service.takeIn(context.target)
    return take ? { active: true, phase: take.phase, level: take.levels?.at(-1) ?? 0 } : null
  } })
  loam.places.composer.tool.add({ id: 'dictation.microphone', slot: 'microphone', render: context => {
    const service = at(context)?.service
    return service && (service.dictationMode() || provider === 'browser') ? service.micButton(context.target) : null
  } })
  loam.places.composer.tool.add({ id: 'dictation.take', slot: 'take', render: context => {
    const service = at(context)?.service, take = service?.takeIn(context.target)
    return take ? service.takeSurface(take) : null
  } })
  function suggestionFor(context) {
    if (!suggestion || suggestion.entry !== (context?.host?.panelId ?? context?.panel ?? 'main') || suggestion.target !== context.target) return null
    const { h, icon } = loam.ui
    return h('aside', { class: 'dictation-suggestion', 'aria-label': 'Dictation tip' },
      h('span', { class: 'dictation-suggestion-copy', text: 'No Gemini key, so your browser did this dictation.' }),
      guide.link('Add free key'),
      h('button', { class: 'iconbtn ghost', type: 'button', 'aria-label': 'Don’t show again', title: 'Don’t show again',
        onclick: () => {
          dismissed = true
          loam.settings.set(dismissedKey, true)
          closeSuggestion()
          saveSuggestion()
        } }, icon.close(14)))
  }
  function slowFor(context) {
    if (!slowNotice) return null
    const panel = context?.host?.panelId ?? context?.panel ?? 'main'
    if (slowNotice.entry !== panel || slowNotice.target !== context.target) return null
    const entry = mounts.get(panel)
    if (!entry) return null
    const { local, host, service } = entry
    if (service.dictationMode() !== 'record') return null
    const style = dictationStyle(local.dictation?.style)
    if (style !== 'clean' && style !== 'rewrite') return null
    const activeProvider = slowNotice.provider
    const providerName = PROVIDER_LABELS[activeProvider]
    if (!providerName) return null
    const canLive = service.canLive()
    const { h, icon } = loam.ui
    return h('aside', { key: 'dictation-slow', class: 'dictation-slow', role: 'status', 'aria-label': 'Dictation cleanup is slow' },
      h('div', { class: 'dictation-slow-head' },
        h('p', { class: 'dictation-slow-copy' },
          h('strong', { text: 'Dictation is slow to clean up your words.' }),
          ` Your ${providerName} key is taking a long time to answer, which can come from the plan it’s on.`,
        ),
        h('button', {
          class: 'iconbtn ghost dictation-slow-close',
          type: 'button',
          'aria-label': 'Close',
          title: 'Close',
          onclick: dismissSlowKey,
        }, icon.close(14)),
      ),
      h('div', { class: 'dictation-slow-actions' },
        h('button', {
          class: 'quietlink dictation-slow-action',
          type: 'button',
          text: 'Keep going as is',
          onclick: dismissSlowKey,
        }),
        h('button', {
          class: 'quietlink dictation-slow-action',
          type: 'button',
          text: 'Use a different key',
          onclick: () => host.goSettings?.('api-key', activeProvider),
        }),
        canLive
          ? h('button', {
              class: 'quietlink dictation-slow-action',
              type: 'button',
              text: 'Switch to Live',
              onclick: () => {
                service.setDictation({ mode: 'browser' })
                dismissSlowKey()
              },
            })
          : null,
      ),
      canLive
        ? h('p', { class: 'dictation-slow-note', text: 'Live shows words as you talk and is less accurate.' })
        : null,
    )
  }
  loam.places.composer.tool.add({ id: 'dictation.suggestion', slot: 'advice', render: suggestionFor })
  loam.places.composer.tool.add({ id: 'dictation.slow', slot: 'advice', render: slowFor })
  loam.places.composer.tool.add({ id: 'dictation.notice', slot: 'notice', render: context => {
    const entry = at(context)
    if (!entry) return null
    const { local, host, service } = entry
    if (context.target !== 'file') return service.takeNoticeLine()
    const n = local.takeNotice
    if (!n) return slowFor(context) ?? suggestionFor(context)
    return host.activeThread() ? null : loam.ui.h('div', { class: 'listnotice inline', role: 'status', title: n.detail ?? n.offer?.detail ?? null }, loam.ui.h('span', { text: n.offer ? `${n.text} · ` : n.text }), n.offer ? loam.ui.h('button', { class: 'noticerow-act', type: 'button', text: n.offer.label, onclick: service.actOnNotice }) : null)
  } })
  function renderTalkTargetCard() {
    const { h } = loam.ui
    seedListsFromHost()
    const target = talkState.target
    const agents = talkState.agents
    const threads = talkState.threads
    const quickActions = loam.ui.host.quickActions?.st ?? null
    const summary = talkTargetSummary(target, { agents, threads, quickActions })

    const onKindChange = (event) => {
      const kind = event?.target?.value || 'default-agent'
      if (kind === 'agent') {
        const chosen = agents.find((a) => a.id === target.agent)?.id ?? agents[0]?.id ?? null
        saveTalkTarget({ kind: 'agent', agent: chosen })
        return
      }
      if (kind === 'thread') {
        const chosen = threads.find((t) => t.id === target.thread) ?? threads[0] ?? null
        saveTalkTarget({ kind: 'thread', thread: chosen?.id ?? null, title: chosen?.title ?? null })
        return
      }
      saveTalkTarget({ kind })
    }

    const onAgentChange = (event) => {
      const id = event?.target?.value || null
      saveTalkTarget({ kind: 'agent', agent: id })
    }

    const onThreadChange = (event) => {
      const id = event?.target?.value || null
      const found = threads.find((t) => t.id === id)
      saveTalkTarget({ kind: 'thread', thread: id, title: found?.title ?? null })
    }

    const hasSavedAgent = Boolean(target.agent && agents.some((a) => a.id === target.agent))
    const hasSavedThread = Boolean(target.thread && threads.some((t) => t.id === target.thread))

    return h('div', { class: 'card dictation-talk-card', key: 'dictation-talk-target' },
      h('div', { class: 'dictation-talk-fields' },
        h('div', { class: 'dictation-talk-field' },
          h('label', { class: 'dictation-talk-label', for: 'dictation-talk-kind', text: 'Where Talk opens' }),
          h('select', {
            id: 'dictation-talk-kind',
            class: 'field-input dictation-talk-select',
            value: target.kind,
            disabled: talkState.saving,
            onchange: onKindChange,
          },
          ...TALK_TARGET_KINDS.map((opt) => h('option', {
            value: opt.id,
            selected: opt.id === target.kind,
            text: opt.label,
          })))),
        target.kind === 'agent'
          ? h('div', { class: 'dictation-talk-field', key: 'dictation-talk-agent' },
              h('label', { class: 'dictation-talk-label', for: 'dictation-talk-agent-select', text: 'Agent' }),
              h('select', {
                id: 'dictation-talk-agent-select',
                class: 'field-input dictation-talk-select',
                value: target.agent ?? '',
                disabled: talkState.saving || (agents.length === 0 && !target.agent),
                onchange: onAgentChange,
              },
              !target.agent ? h('option', { value: '', selected: true, text: agents.length ? 'Default agent' : 'No agents available' }) : null,
              target.agent && !hasSavedAgent ? h('option', { value: target.agent, selected: true, text: `${target.agent} (unavailable)` }) : null,
              ...agents.map((a) => h('option', { value: a.id, selected: a.id === target.agent, text: a.name }))))
          : null,
        target.kind === 'thread'
          ? h('div', { class: 'dictation-talk-field', key: 'dictation-talk-thread' },
              h('label', { class: 'dictation-talk-label', for: 'dictation-talk-thread-select', text: 'Thread' }),
              h('select', {
                id: 'dictation-talk-thread-select',
                class: 'field-input dictation-talk-select',
                value: target.thread ?? '',
                disabled: talkState.saving || (threads.length === 0 && !target.thread),
                onchange: onThreadChange,
              },
              !target.thread ? h('option', { value: '', selected: true, text: threads.length ? 'Choose a thread…' : 'No threads yet' }) : null,
              target.thread && !hasSavedThread ? h('option', { value: target.thread, selected: true, text: target.title || target.thread }) : null,
              ...threads.map((t) => h('option', { value: t.id, selected: t.id === target.thread, text: t.pinned ? `★ ${t.title}` : t.title }))))
          : null),
      h('p', { class: 'note dictation-talk-note', text: summary }),
      talkState.error ? h('p', { class: 'note warn', role: 'alert', text: talkState.error }) : null)
  }

  async function waitForFieldConnected(fieldTarget, timeoutMs = 2000) {
    const deadline = Date.now() + timeoutMs
    const host = loam.ui.host
    while (!disposed && Date.now() < deadline) {
      const el = fieldTarget === 'file' ? host.fileField : host.draft
      const loadingThread = fieldTarget === 'draft' && Boolean(host.threads?.st?.open?.loading)
      if (el?.isConnected && !loadingThread) return true
      await new Promise((resolve) => setTimeout(resolve, 25))
    }
    return false
  }

  async function ensureProviderReady(timeoutMs = 3000) {
    if (provider) return provider
    const timeout = new Promise((resolve) => setTimeout(resolve, timeoutMs))
    await Promise.race([initialRefresh.catch(() => {}), timeout])
    if (!provider && !disposed) {
      await Promise.race([refresh().catch(() => {}), new Promise((resolve) => setTimeout(resolve, 1000))])
    }
    return provider
  }

  async function launchTalk() {
    if (disposed) return
    if (launchingTalk) return launchingTalk
    launchingTalk = (async () => {
      const target = await Promise.race([
        loadTalkTarget(),
        new Promise((resolve) => setTimeout(() => resolve(talkState.target), 1500)),
      ])
      if (disposed) return
      let fieldTarget = 'draft'
      if (target.kind === 'daily-note' || target.kind === 'new-note') {
        const cmd = target.kind === 'daily-note' ? 'files.daily-note' : 'files.new-note'
        const opened = await loam.commands.run(cmd, { edit: true, caret: 'end', focus: true }).catch(() => null)
        if (opened) {
          fieldTarget = 'file'
        } else {
          await loam.commands.run('chat.new', { defaultAgent: true }).catch(() => {})
        }
      } else if (target.kind === 'thread' && target.thread) {
        let valid = false
        try {
          const rec = await loam.data?.threads?.get?.(target.thread)
          valid = Boolean(rec && !rec.archived && !rec.thread?.archived)
        } catch {
          valid = false
        }
        if (valid) {
          await loam.commands.run('panel.open', { item: { kind: 'thread', id: target.thread } })
          loam.ui.host.revealSurface?.()
          await waitForFieldConnected('draft', 2000)
        } else {
          await loam.commands.run('chat.new', { defaultAgent: true }).catch(() => {})
        }
      } else if (target.kind === 'agent' && target.agent) {
        let agentId = target.agent
        try {
          const res = await loam.data?.request?.('GET', '/agents')
          const list = Array.isArray(res?.agents) ? res.agents : []
          if (list.length && !list.some((a) => a && a.id === agentId && !a.archived)) agentId = null
        } catch {
          // Proceed with saved agent id if roster read fails.
        }
        await loam.commands.run('chat.new', agentId ? { agent: agentId } : { defaultAgent: true }).catch(() => {})
      } else {
        await loam.commands.run('chat.new', { defaultAgent: true }).catch(() => {})
      }
      if (disposed) return
      await ensureProviderReady(3000)
      if (disposed) return
      const service = mounts.get('main')?.service
      if (!service) return
      await waitForFieldConnected(fieldTarget, 500)
      if (disposed) return
      service.startFromShortcut(fieldTarget)
    })().finally(() => { launchingTalk = null })
    return launchingTalk
  }

  loam.places.settings.section.add({ id: 'dictation', group: 'plugin', worksWithoutKeys: true, title: 'Dictation preferences', render: () => mounts.get('main').service.settingsDictation({ back: false }) })
  loam.places.settings.section.add({ id: 'dictation.talk', group: 'shortcuts', title: 'Talk', render: () => renderTalkTargetCard() })
  loam.events.on('app.shortcut', (detail) => {
    if (detail?.shortcut !== 'dictation.talk') return
    detail.handled = true
    detail.promise = launchTalk()
  })
  loam.events.on('settings.opened', ({ page }) => { if (page === 'shortcuts') loadTalkPickerData() })
  loam.events.on('field.reset', detail => { clearFieldSuggestion(detail); const service = at(detail)?.service; service?.discardTake(); service?.hush() })
  loam.events.on('field.closed', detail => { clearFieldSuggestion(detail); const service = at(detail)?.service; if (service?.takeIn(detail.target)) service.discardTake() })
  function clearFieldSuggestion({ host, target }) {
    const panel = host?.panelId ?? 'main'
    if (pending?.entry === panel && (!target || pending.target === target)) pending = null
    if (suggestion?.entry === panel && (!target || suggestion.target === target)) closeSuggestion()
  }
  loam.events.on('field.input', detail => { clearFieldSuggestion(detail); at(detail)?.service.hush() })
  loam.events.on('key.escape', event => { const entry = at(event); if (entry?.local.rec) { entry.service.discardTake(); event.preventDefault() } })
  loam.events.on('page.visible', () => { for (const { service } of mounts.values()) service.screen.shown() })
  loam.events.on('rendered', () => { for (const { service } of mounts.values()) service.followTake() })
  function loadPreferences() {
    const { service } = mounts.get('main')
    service.loadMicrophones()
    service.loadTermsNote()
  }
  loam.events.on('plugin.settings.opened', ({ id }) => { if (id === 'dictation') loadPreferences() })
  const sheet = loam.ui.host.state.sheet
  if (sheet?.kind === 'settings' && sheet.page === 'plugins' && sheet.provider === 'dictation') loadPreferences()
  if (sheet?.kind === 'settings' && sheet.page === 'shortcuts') loadTalkPickerData()
  const cleanup = () => { disposed = true; revision++; settingsRead++; talkLoadSeq++; pending = null; closeSuggestion(); closeSlowNotice(); guide.close(); for (const { service, local } of mounts.values()) { service.discardTake(); service.stopLive(); service.dispose(); local.takeNotice = null } }
  loam.events.on('page.leaving', cleanup)
  return cleanup
}
