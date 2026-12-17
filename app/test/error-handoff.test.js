import test from 'node:test'
import assert from 'node:assert/strict'
import { execFile } from 'node:child_process'
import { promisify } from 'node:util'

// Minimal DOM shim matching app/public/ui.js requirements for pure Node tests.
function makeNode(nodeType, tagOrText) {
  const attrs = new Map()
  const listeners = new Map()
  const node = {
    nodeType,
    tagName: nodeType === 1 ? tagOrText.toUpperCase() : undefined,
    nodeName: nodeType === 1 ? tagOrText.toUpperCase() : '#text',
    nodeValue: nodeType === 3 ? String(tagOrText) : null,
    childNodes: [],
    dataset: {},
    style: {
      setProperty(k, v) { this[k] = v },
      removeProperty(k) { delete this[k] },
    },
    parentNode: null,
    get firstChild() { return this.childNodes[0] ?? null },
    get nextSibling() {
      if (!this.parentNode) return null
      const i = this.parentNode.childNodes.indexOf(this)
      return i >= 0 ? (this.parentNode.childNodes[i + 1] ?? null) : null
    },
    get className() { return attrs.get('class') ?? '' },
    set className(v) { attrs.set('class', String(v)) },
    get textContent() {
      if (this.nodeType === 3) return this.nodeValue ?? ''
      return this.childNodes.map(c => c.textContent).join('')
    },
    set textContent(v) {
      this.childNodes = []
      if (v !== '' && v !== null && v !== undefined) {
        const t = makeNode(3, String(v))
        t.parentNode = this
        this.childNodes.push(t)
      }
    },
    setAttribute(k, v) { attrs.set(k, String(v)) },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null },
    hasAttribute(k) { return attrs.has(k) },
    removeAttribute(k) { attrs.delete(k) },
    append(...items) {
      for (const item of items) {
        const child = typeof item === 'string' ? makeNode(3, item) : item
        if (!child) continue
        child.parentNode = this
        this.childNodes.push(child)
      }
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, [])
      listeners.get(type).push(fn)
    },
    dispatchClick() {
      const ev = { currentTarget: this, target: this, preventDefault() {}, stopPropagation() {} }
      for (const fn of listeners.get('click') ?? []) fn(ev)
    },
    closest() { return null },
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] ?? null
    },
    querySelectorAll(sel) {
      const cls = sel.startsWith('.') ? sel.slice(1) : null
      const out = []
      for (const c of this.childNodes) {
        if (c.nodeType !== 1) continue
        if (cls ? c.className.split(/\s+/).includes(cls) : c.tagName === sel.toUpperCase()) out.push(c)
        out.push(...c.querySelectorAll(sel))
      }
      return out
    },
  }
  return node
}

globalThis.document ??= {
  createElement: tag => makeNode(1, tag),
  createTextNode: text => makeNode(3, text),
  addEventListener() {},
}

const { h } = await import('../public/ui.js')
const {
  buildErrorHandoff,
  canOfferErrorHandoff,
  configureErrorHandoff,
  createErrorTracker,
  detectPluginGatewayError,
  errorBanner,
  askAgentButton,
  formatErrorHandoffRows,
  formatThreadErrorPage,
  isUnreachableError,
  pickTargetAgent,
  redactRequestPath,
  errorThreadTitle,
} = await import('../public/error-handoff.js')

function memoryStorage() {
  const map = new Map()
  return {
    getItem: k => map.has(k) ? map.get(k) : null,
    setItem: (k, v) => map.set(k, String(v)),
    removeItem: k => map.delete(k),
  }
}

const AGENTS = [
  { id: 'iris', name: 'Iris', starter: true, engine: 'claude-code' },
  { id: 'juno', name: 'Juno', engine: 'codex' },
  { id: 'old', name: 'Old', archived: true, engine: 'claude-code' },
]

test('redactRequestPath strips origin and masks secret query parameters', () => {
  const out = redactRequestPath('https://example.test/api/files/resolve?ref=%2Fetc%2Fpasswd&token=abc&api_key=123&code=zzz&state=ok')
  assert.equal(out.startsWith('/api/files/resolve?'), true)
  assert.equal(out.includes('example.test'), false)
  assert.equal(out.includes('abc'), false)
  assert.equal(out.includes('123'), false)
  assert.equal(out.includes('zzz'), false)
  assert.equal(out.includes('ref=%2Fetc%2Fpasswd'), true)
  assert.equal(out.includes('token=%5Bredacted%5D'), true)
})

test('error tracker counts repeated occurrences without inflating on redraws and persists in sessionStorage', () => {
  const storage = memoryStorage()
  let clock = Date.parse('2026-12-04T17:28:01.250Z')
  const tracker = createErrorTracker({ storage, now: () => clock })
  tracker.recordInteraction('Tapped link "/etc/passwd"')

  const msg = "/etc/passwd cannot be opened: outside Files' roots."
  // First tap: api() fails with 403, then refNotice logs same message in same tick -> counts as 1
  tracker.recordFailedRequest({ method: 'GET', path: '/api/files/resolve?ref=%2Fetc%2Fpasswd', status: 403, message: msg })
  tracker.recordErrorEvent({ message: msg, surface: 'thread-banner' })
  assert.equal(tracker.lookup(msg).count, 1)

  // Ten heartbeat redraws while banner remains visible -> still 1
  for (let i = 0; i < 10; i += 1) {
    clock += 5000
    tracker.beginRenderPass()
    tracker.observeVisible(msg, 'thread-banner')
    tracker.endRenderPass()
  }
  assert.equal(tracker.lookup(msg).count, 1)

  // Owner taps the broken link 7 more times -> count reaches 8
  for (let i = 0; i < 7; i += 1) {
    clock += 2000
    tracker.recordFailedRequest({ method: 'GET', path: '/api/files/resolve?ref=%2Fetc%2Fpasswd', status: 403, message: msg })
  }
  const info = tracker.lookup(msg)
  assert.equal(info.count, 8)
  assert.equal(info.firstAt, '2026-12-04T17:28:01Z')
  assert.equal(info.request.status, 403)
  assert.equal(info.action, 'Tapped link "/etc/passwd"')

  // Soft reload in the same tab keeps sessionStorage repeat count
  const reloaded = createErrorTracker({ storage, now: () => clock })
  assert.equal(reloaded.lookup(msg).count, 8)
})

test('buildErrorHandoff carries complete structured error context and no notes/other threads', () => {
  const storage = memoryStorage()
  const t0 = Date.parse('2026-12-04T17:30:00Z')
  let clock = t0
  const tracker = createErrorTracker({ storage, now: () => clock })
  tracker.recordInteraction('Tapped link "/x/missing/"')
  tracker.recordFailedRequest({
    method: 'GET',
    path: '/api/files/resolve?ref=%2Fx%2Fmissing%2F&token=secret99',
    status: 403,
    message: '/x/missing/ cannot be opened: outside Files’ roots.',
  })
  clock += 4000
  tracker.recordFailedRequest({
    method: 'GET',
    path: '/api/files/resolve?ref=%2Fx%2Fmissing%2F&token=secret99',
    status: 403,
    message: '/x/missing/ cannot be opened: outside Files’ roots.',
  })

  const built = buildErrorHandoff({
    message: '/x/missing/ cannot be opened: outside Files’ roots.',
    surface: 'thread-banner',
    page: 'Thread',
    route: '/threads/t-1234abcd',
    detail: 'root check refused',
  }, {
    tracker,
    version: '0.2.50',
    agent: { id: 'iris', name: 'Iris' },
    now: () => clock,
  })

  assert.equal(built.text, 'You asked Iris about an error')
  assert.deepEqual(built.error_handoff, {
    message: '/x/missing/ cannot be opened: outside Files’ roots.',
    page: 'Thread',
    route: '/threads/t-1234abcd',
    surface: 'thread-banner',
    action: 'Tapped link "/x/missing/"',
    request: {
      method: 'GET',
      path: '/api/files/resolve?ref=%2Fx%2Fmissing%2F&token=%5Bredacted%5D',
      status: 403,
    },
    occurred_at: '2026-12-04T17:30:04Z',
    first_seen_at: '2026-12-04T17:30:00Z',
    version: '0.2.50',
    session_count: 2,
    agent: 'iris',
    detail: 'root check refused',
  })
  assert.equal(JSON.stringify(built).includes('secret99'), false)
  const rows = formatErrorHandoffRows(built.error_handoff)
  assert.equal(rows.some(r => r.label === 'Shown' && r.value.includes('outside Files')), true)
  assert.equal(rows.some(r => r.label === 'Loam' && r.value === '0.2.50'), true)
  assert.equal(rows.some(r => r.label === 'This session' && r.value.includes('Seen 2 times')), true)
})

test('isUnreachableError and canOfferErrorHandoff suppress handoff when server cannot be reached', () => {
  assert.equal(isUnreachableError({ message: 'Something failed', online: false }), true)
  assert.equal(isUnreachableError({ message: 'Something failed', authExpired: true }), true)
  assert.equal(isUnreachableError({ message: 'Something failed', serverReachable: false }), true)
  assert.equal(isUnreachableError({ message: 'Something failed', brokerDown: true }), true)
  assert.equal(isUnreachableError({ message: 'Something failed', connectionDown: true }), true)
  assert.equal(isUnreachableError({ message: 'Something failed', networkError: true }), true)
  assert.equal(isUnreachableError({ message: 'Something failed', status: 0 }), true)
  assert.equal(isUnreachableError({ message: 'Something failed', status: 401 }), true)
  assert.equal(isUnreachableError({ message: 'Offline — updates will resume when you’re back online.' }), true)
  assert.equal(isUnreachableError({ message: 'Can’t reach the server — still trying.' }), true)
  assert.equal(isUnreachableError({ message: 'Reconnecting…' }), true)
  assert.equal(isUnreachableError({ message: 'The send took too long.' }), true)
  assert.equal(isUnreachableError({ message: 'Loam is restarting. We’ll pick up progress as soon as it returns.' }), true)
  assert.equal(isUnreachableError({ message: 'Failed to fetch' }), true)
  assert.equal(isUnreachableError({ message: 'The sign-in code couldn’t be read. We’ll try again in a moment.' }), true)

  // Reachable core errors and plugin-server 502s ARE offered
  assert.equal(isUnreachableError({ message: 'outside Files roots', status: 403, online: true }), false)
  assert.equal(isUnreachableError({ message: "reading's server is not answering", status: 502, isPlugin: true, online: true }), false)
  assert.equal(isUnreachableError({ message: 'The Market can’t be reached right now.', requestPath: '/api/marketplace', status: 502, online: true }), false)

  // Tracker marks server unreachable on network failure & core 502, NOT on plugin 502, and recovers on reachable call
  const tracker = createErrorTracker({ storage: memoryStorage() })
  tracker.recordFailedRequest({ method: 'GET', path: '/x/reading/', status: 502, message: 'plugin down' })
  assert.equal(tracker.serverReachable, true)
  tracker.recordFailedRequest({ method: 'GET', path: '/api/threads', status: 0, message: 'Failed to fetch', networkError: true })
  assert.equal(tracker.serverReachable, false)

  const baseHost = {
    tracker,
    state: () => ({
      online: true,
      authExpired: false,
      brokerDown: false,
      connectionDown: false,
      onboarding: false,
      agentsCanRun: true,
      agents: AGENTS,
      attentionPersona: 'juno',
      version: '0.2.50',
      inThread: false,
      page: 'Files',
      route: '/files/vault',
    }),
    send: async () => {},
  }
  assert.equal(canOfferErrorHandoff({ message: 'Could not read folder.' }, baseHost), null)

  tracker.recordServerReachable()
  const ready = canOfferErrorHandoff({ message: 'Could not read folder.' }, baseHost)
  assert.equal(ready?.target.agent.id, 'juno')

  // Core 502 makes tracker unreachable
  tracker.recordFailedRequest({ method: 'GET', path: '/api/threads', status: 502, message: 'Bad Gateway' })
  assert.equal(tracker.serverReachable, false)
  assert.equal(canOfferErrorHandoff({ message: 'Could not read folder.' }, baseHost), null)
  tracker.recordServerReachable()

  // Onboarding, agents_can_run=false, trivial validation, and non-error notices are suppressed
  assert.equal(canOfferErrorHandoff({ message: 'Providers failed.' }, { ...baseHost, state: () => ({ ...baseHost.state(), onboarding: true }) }), null)
  assert.equal(canOfferErrorHandoff({ message: 'Something broke.' }, { ...baseHost, state: () => ({ ...baseHost.state(), agentsCanRun: false }) }), null)
  assert.equal(canOfferErrorHandoff({ message: 'A password needs at least 6 characters.' }, baseHost), null)
  assert.equal(canOfferErrorHandoff({ message: 'A name, without slashes.' }, baseHost), null)
  assert.equal(canOfferErrorHandoff({ message: 'Link copied · vault' }, baseHost), null)
  assert.equal(canOfferErrorHandoff({ message: 'Not sent yet' }, baseHost), null)
})

test('pickTargetAgent always starts a new thread while preserving agent choice and avoidEngine', () => {
  const thread = { id: 't-1', default: 'iris', members: [{ persona: 'iris', engine: 'claude-code' }, { persona: 'juno', engine: 'codex' }] }
  const inThreadPick = pickTargetAgent({ inThread: true, thread, agents: AGENTS, attentionPersona: 'juno' })
  assert.equal(inThreadPick?.agent.id, 'iris')
  assert.equal(inThreadPick?.inThread, false)
  assert.equal(inThreadPick?.threadId, null)
  assert.equal(inThreadPick?.sourceThreadId, 't-1')

  const outsidePick = pickTargetAgent({ inThread: false, thread, agents: AGENTS, attentionPersona: 'juno' })
  assert.equal(outsidePick?.agent.id, 'juno')
  assert.equal(outsidePick?.inThread, false)
  assert.equal(outsidePick?.threadId, null)
  assert.equal(outsidePick?.sourceThreadId, null)

  assert.equal(
    pickTargetAgent({ inThread: false, agents: AGENTS, attentionPersona: null })?.agent.id,
    'iris',
  )
  // Thread unusable (deleted / createFailed / readFailed) routes to attention agent in a new thread
  const outside = pickTargetAgent({ inThread: true, thread, threadUsable: false, agents: AGENTS, attentionPersona: 'juno' })
  assert.equal(outside?.inThread, false)
  assert.equal(outside?.threadId, null)
  assert.equal(outside?.agent.id, 'juno')

  // Unaddressed note thread with a member prefers attention agent if member, still in a new thread
  const noteThread = { id: 't-2', default: null, members: [{ persona: 'juno' }] }
  const pickedNote = pickTargetAgent({ inThread: true, thread: noteThread, agents: AGENTS, attentionPersona: 'juno' })
  assert.equal(pickedNote?.inThread, false)
  assert.equal(pickedNote?.threadId, null)
  assert.equal(pickedNote?.sourceThreadId, 't-2')
  assert.equal(pickedNote?.agent.id, 'juno')

  // Empty unaddressed note thread falls back to attention agent in a new thread
  const emptyNote = { id: 't-empty', default: null, members: [] }
  const pickedEmpty = pickTargetAgent({ inThread: true, thread: emptyNote, agents: AGENTS, attentionPersona: 'juno' })
  assert.equal(pickedEmpty?.inThread, false)
  assert.equal(pickedEmpty?.threadId, null)
  assert.equal(pickedEmpty?.agent.id, 'juno')

  // Failed turn on claude-code limit switches target to codex agent if available
  const alt = pickTargetAgent({
    inThread: true,
    thread,
    agents: AGENTS,
    attentionPersona: 'juno',
    avoidEngine: 'claude-code',
    providers: [{ id: 'claude-code', connected: true }, { id: 'codex', connected: true }],
  })
  assert.equal(alt?.agent.id, 'juno')
  assert.equal(alt?.inThread, false)
  assert.equal(alt?.threadId, null)

  // Avoid checks the agent's default engine (which a new thread uses), even if old thread overrode member.engine
  const overriddenThread = { id: 't-ovr', default: 'iris', members: [{ persona: 'iris', engine: 'codex' }, { persona: 'juno', engine: 'codex' }] }
  const altOverridden = pickTargetAgent({
    inThread: true,
    thread: overriddenThread,
    agents: AGENTS,
    attentionPersona: 'juno',
    avoidEngine: 'claude-code',
    providers: [{ id: 'claude-code', connected: true }, { id: 'codex', connected: true }],
  })
  assert.equal(altOverridden?.agent.id, 'juno')

  // Returns null if every awake agent uses the unavailable provider
  const none = pickTargetAgent({
    inThread: true,
    thread: { id: 't-3', default: 'iris', members: [{ persona: 'iris', engine: 'claude-code' }] },
    agents: [{ id: 'iris', name: 'Iris', engine: 'claude-code' }],
    avoidEngine: 'claude-code',
  })
  assert.equal(none, null)
})

test('formatThreadErrorPage and errorThreadTitle carry source thread titles and cap cleanly', () => {
  assert.equal(formatThreadErrorPage('Thread', 'Release Checklist'), 'Thread — Release Checklist')
  assert.equal(formatThreadErrorPage('Thread › Providers & models', 'Release Checklist'), 'Thread — Release Checklist › Providers & models')
  assert.equal(formatThreadErrorPage('Thread › Details', 'Release Checklist'), 'Thread — Release Checklist › Details')
  assert.equal(formatThreadErrorPage('Thread', 'New thread'), 'Thread')
  assert.equal(formatThreadErrorPage('Thread', 'Opening…'), 'Thread')
  assert.equal(formatThreadErrorPage('Files', 'Release Checklist'), 'Files')

  assert.equal(errorThreadTitle('Settings › Plugins'), 'Error in Settings')
  assert.equal(errorThreadTitle('Files'), 'Error in Files')
  assert.equal(errorThreadTitle('Thread'), 'Error in Loam')
  assert.equal(errorThreadTitle('Thread — Release Checklist'), 'Error in Release Checklist')
  assert.equal(errorThreadTitle('Thread — Release Checklist › Providers & models'), 'Error in Release Checklist')
  assert.equal(errorThreadTitle('Thread — Release (v2)'), 'Error in Release (v2)')
  assert.equal(errorThreadTitle('Thread — Error in Release Checklist'), 'Error in Release Checklist')
  assert.equal(errorThreadTitle('Thread — New thread'), 'Error in Loam')
  assert.equal(errorThreadTitle('Thread › Details', 'Settings › Alerts'), 'Error in Settings › Alerts')

  const longTitle = 'A very long conversation title about debugging deployment pipelines and browser state across views'
  const capped = errorThreadTitle(`Thread — ${longTitle}`)
  assert.equal(capped.startsWith('Error in '), true)
  assert.equal(capped.endsWith('…'), true)
  assert.equal(capped.length <= 57, true)

  const built = buildErrorHandoff({
    message: 'Something broke.',
    surface: 'thread-banner',
    page: 'Thread',
    route: '/threads/t-1234abcd',
  }, {
    threadTitle: 'Release Checklist',
    version: '0.2.50',
    agent: { id: 'iris', name: 'Iris' },
  })
  assert.equal(built.error_handoff.page, 'Thread — Release Checklist')
  const rows = formatErrorHandoffRows(built.error_handoff)
  assert.equal(rows.some(r => r.label === 'Where' && r.value === 'Thread — Release Checklist (/threads/t-1234abcd)'), true)
})

test('detectPluginGatewayError detects plain-text gateway failures and ignores HTML apps', () => {
  assert.deepEqual(
    detectPluginGatewayError({
      contentType: 'text/plain',
      body: { textContent: "reading's server is not answering: it is off, starting or failing (Settings > Plugins shows which)" },
    }),
    { message: "reading's server is not answering: it is off, starting or failing (Settings > Plugins shows which)", status: 502 },
  )
  assert.deepEqual(
    detectPluginGatewayError({
      contentType: 'text/plain; charset=utf-8',
      body: { textContent: "no plugin 'ghost' has a server here" },
    }),
    { message: "no plugin 'ghost' has a server here", status: 404 },
  )
  assert.equal(
    detectPluginGatewayError({ contentType: 'text/html', body: { textContent: "reading's server is not answering: demo" } }),
    null,
  )
})

test('shared errorBanner puts existing action first and ui.js auto-attaches to role=alert', async () => {
  const sent = []
  const tracker = createErrorTracker({ storage: memoryStorage() })
  configureErrorHandoff({
    tracker,
    redraw() {},
    state: () => ({
      online: true,
      authExpired: false,
      brokerDown: false,
      connectionDown: false,
      onboarding: false,
      agentsCanRun: true,
      agents: AGENTS,
      attentionPersona: 'juno',
      version: '0.2.50',
      inThread: true,
      thread: { id: 't-demo', title: 'Demo Chat', default: 'iris', members: [{ persona: 'iris' }] },
      threadTitle: 'Demo Chat',
      threadUsable: true,
      page: 'Thread',
      route: '/threads/t-demo',
    }),
    async send(payload) { sent.push(payload) },
  })
  try {
    const banner = errorBanner({
      message: '/x/foo/ failed.',
      surface: 'thread-banner',
      inThread: true,
      actions: [h('button', { type: 'button', class: 'pillbtn', text: 'Refresh thread' })],
    })
    const buttons = banner.querySelectorAll('button')
    assert.equal(buttons.length, 2)
    assert.equal(buttons[0].textContent, 'Refresh thread')
    assert.equal(buttons[1].textContent, 'Ask Iris about this')

    buttons[1].dispatchClick()
    await new Promise(r => setTimeout(r, 10))
    assert.equal(sent.length, 1)
    assert.equal(sent[0].text, 'You asked Iris about an error')
    assert.equal(sent[0].target.inThread, false)
    assert.equal(sent[0].target.threadId, null)
    assert.equal(sent[0].target.sourceThreadId, 't-demo')
    assert.equal(sent[0].sourceThreadTitle, 'Demo Chat')
    assert.equal(sent[0].error_handoff.message, '/x/foo/ failed.')
    assert.equal(sent[0].error_handoff.page, 'Thread — Demo Chat')
    assert.equal(sent[0].error_handoff.route, '/threads/t-demo')
    assert.equal(sent[0].error_handoff.version, '0.2.50')

    // Automatic role="alert" attachment via h()
    const autoAlert = h('p', { role: 'alert', class: 'note warn', text: 'Key check failed.' })
    assert.equal(autoAlert.querySelectorAll('.ask-agent-btn').length, 1)
    assert.equal(autoAlert.querySelector('.ask-agent-btn').textContent, 'Ask Juno about this')

    // Opt-out via data-error-handoff="skip" or "own"
    const skipped = h('p', { role: 'alert', 'data-error-handoff': 'skip', text: 'Key check failed.' })
    assert.equal(skipped.querySelectorAll('.ask-agent-btn').length, 0)
  } finally {
    configureErrorHandoff(null)
  }
  assert.equal(askAgentButton({ message: 'No host configured' }), null)
})

test('in-thread and outside-thread error handoffs always open a new dedicated thread in Chromium', { skip: !process.env.LOAM_PLAYWRIGHT, timeout: 90000 }, async t => {
  const { stdout } = await promisify(execFile)(process.execPath, ['test/journey-error-handoff-browser.mjs'], { timeout: 80000 })
  assert.match(stdout, /PASS journey-error-handoff 1440 light/)
  assert.match(stdout, /PASS journey-error-handoff 390 dark/)
  t.diagnostic(stdout.trim())
})
