import test from 'node:test'
import assert from 'node:assert/strict'
import {
  DEFAULT_TALK_TARGET,
  normalizeTalkTarget,
  readTalkTarget,
  withTalkTarget,
  orderedAgentsForPicker,
  orderedThreadsForPicker,
  talkTargetSummary,
} from '../../plugins/_listed/dictation/page/talk-target.js'
import { createCoreRegistry } from '../public/core-registrations.js'
import { createPluginLoader } from '../public/plugin-loader.js'
import { installDom } from './fakedom.js'
import { h } from '../public/ui.js'
import { activate } from '../../plugins/_listed/dictation/page/main.js'

test('talk-target helpers normalize, preserve sibling state keys, order pinned threads first, and summarize', () => {
  assert.deepEqual(normalizeTalkTarget(null), DEFAULT_TALK_TARGET)
  assert.deepEqual(normalizeTalkTarget({ kind: 'bogus', agent: 'iris' }), DEFAULT_TALK_TARGET)
  assert.deepEqual(normalizeTalkTarget({ kind: 'agent', agent: ' iris ', thread: 't-1' }), {
    kind: 'agent', agent: 'iris', thread: null, title: null,
  })
  assert.deepEqual(normalizeTalkTarget({ kind: 'thread', thread: 'general', title: 'General', agent: 'iris' }), {
    kind: 'thread', agent: null, thread: 'general', title: 'General',
  })

  const merged = withTalkTarget({ other: 42 }, { kind: 'daily-note' })
  assert.deepEqual(merged, { other: 42, talk_target: { kind: 'daily-note', agent: null, thread: null, title: null } })
  assert.deepEqual(readTalkTarget(merged), { kind: 'daily-note', agent: null, thread: null, title: null })

  const agents = orderedAgentsForPicker([
    { id: 'sable', name: 'Sable', archived: false },
    { id: 'old', name: 'Old', archived: true },
    { id: 'ada', name: 'Ada', archived: false },
  ])
  assert.deepEqual(agents.map(a => a.id), ['ada', 'sable'])

  const threads = orderedThreadsForPicker([
    { id: 't-2', title: 'Recent', pinned: false, last: { at: '2026-12-16T08:00:00Z' } },
    { id: 'general', title: 'General', pinned: true, last: { at: '2026-12-15T08:00:00Z' } },
    { id: 't-arch', title: 'Old', archived: true, last: { at: '2026-12-16T09:00:00Z' } },
    { id: 't-1', title: 'Older', pinned: false, last: { at: '2026-12-14T08:00:00Z' } },
  ])
  assert.deepEqual(threads.map(t => t.id), ['general', 't-2', 't-1'])

  assert.match(talkTargetSummary({ kind: 'agent', agent: 'ada' }, { agents }), /Ada/)
  assert.match(talkTargetSummary({ kind: 'agent', agent: 'gone' }, { agents }), /fall back/)
  assert.match(talkTargetSummary({ kind: 'thread', thread: 'general' }, { threads }), /General/)
  assert.match(talkTargetSummary({ kind: 'daily-note' }, { quickActions: { dailyFolder: '10_DAILY' } }), /10_DAILY/)
  assert.match(talkTargetSummary({ kind: 'new-note' }, { quickActions: { inboxFolder: '00_INBOX' } }), /00_INBOX/)
})

test('dictation.talk app.shortcut routes to each configured target, falls back on missing thread, and shows Tap to talk on NotAllowedError', async (t) => {
  installDom()
  const previousNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator')
  const previousMediaRecorder = globalThis.MediaRecorder
  let nextStreamError = null
  let micStarts = 0
  Object.defineProperty(globalThis, 'navigator', {
    configurable: true,
    value: {
      mediaDevices: {
        getUserMedia: async () => {
          micStarts += 1
          if (nextStreamError) throw nextStreamError
          return { getTracks: () => [{ stop() {} }] }
        },
        addEventListener() {},
        removeEventListener() {},
      },
    },
  })
  globalThis.MediaRecorder = class {
    static isTypeSupported() { return true }
    constructor() { this.state = 'inactive' }
    addEventListener() {}
    start() { this.state = 'recording' }
    stop() { this.state = 'inactive' }
  }
  t.after(() => {
    if (previousNavigator) Object.defineProperty(globalThis, 'navigator', previousNavigator)
    else delete globalThis.navigator
    if (previousMediaRecorder === undefined) delete globalThis.MediaRecorder
    else globalThis.MediaRecorder = previousMediaRecorder
  })

  let savedState = { talk_target: { kind: 'default-agent', agent: null, thread: null, title: null } }
  const existingThreads = new Map([['general', { thread: { id: 'general', title: 'General', archived: false } }]])
  const commandsRun = []
  let activeService = null

  const host = {
    panelId: 'main',
    state: { agents: { list: [{ id: 'ada', name: 'Ada' }, { id: 'iris', name: 'Iris' }] } },
    audioSessionType() {},
    schedule() {},
    revealSurface() {},
    growDraft() {},
    activeThread: () => null,
    draft: { value: '', isConnected: true, focus() {}, setSelectionRange() {} },
    fileField: { value: '', isConnected: true, focus() {}, setSelectionRange() {} },
    fetch: async (url) => {
      if (url === '/x/dictation/status') return Response.json({ provider: 'google', slowKey: null })
      if (url === '/x/dictation/terms') return Response.json({ error: 'none' }, { status: 404 })
      return Response.json({})
    },
  }
  const registry = createCoreRegistry()
  const loader = createPluginLoader({
    registry,
    request: async (method, reqPath, body) => {
      if (reqPath === '/plugins/dictation/data' && method === 'GET') return { value: savedState, revision: 'r1' }
      if (reqPath === '/plugins/dictation/data' && method === 'PUT') { savedState = body.value; return { value: savedState, revision: 'r2' } }
      if (reqPath === '/agents') return { agents: host.state.agents.list }
      if (reqPath.startsWith('/threads/')) {
        const tid = decodeURIComponent(reqPath.slice('/threads/'.length))
        if (existingThreads.has(tid)) return existingThreads.get(tid)
        const err = new Error('not found'); err.status = 404; throw err
      }
      return {}
    },
    ui: { host, h },
  })
  const coreScope = loader.scope({ id: 'core' })
  for (const id of ['chat.new', 'panel.open', 'files.daily-note', 'files.new-note']) {
    coreScope.commands.register({
      id,
      run: async (ctx) => {
        commandsRun.push({ id, ctx })
        return { ok: true }
      },
    })
  }
  const scope = loader.scope({ id: 'dictation' })
  const extend = scope.ui.extension
  scope.ui.extension = (options) => {
    Object.assign(options.helpers, { readField: () => ({ caret: 0 }), caretPoint: () => null, setMarkdown() {}, h })
    const context = extend(options), attach = context.attach
    context.attach = (value) => { activeService = value; return attach(value) }
    return context
  }
  const cleanup = activate(scope)
  t.after(async () => { cleanup(); scope.dispose(); await loader.dispose() })

  // 1. Default agent
  const d1 = { shortcut: 'dictation.talk', handled: false, promise: null }
  registry.emit('app.shortcut', d1)
  assert.equal(d1.handled, true)
  await d1.promise
  assert.deepEqual(commandsRun.at(-1), { id: 'chat.new', ctx: { defaultAgent: true } })
  assert.equal(micStarts, 1)
  activeService.discardTake()

  // 2. Chosen existing thread ('general')
  savedState = { talk_target: { kind: 'thread', thread: 'general', title: 'General' } }
  // Force reload via settings.opened
  registry.emit('settings.opened', { page: 'shortcuts' })
  await new Promise(r => setTimeout(r, 20))
  const d2 = { shortcut: 'dictation.talk', handled: false, promise: null }
  registry.emit('app.shortcut', d2)
  await d2.promise
  assert.deepEqual(commandsRun.at(-1), { id: 'panel.open', ctx: { item: { kind: 'thread', id: 'general' } } })
  assert.equal(micStarts, 2)
  activeService.discardTake()

  // 3. Deleted thread falls back cleanly to new thread with default agent
  savedState = { talk_target: { kind: 'thread', thread: 'deleted-thread', title: 'Gone' } }
  registry.emit('settings.opened', { page: 'shortcuts' })
  await new Promise(r => setTimeout(r, 20))
  const d3 = { shortcut: 'dictation.talk', handled: false, promise: null }
  registry.emit('app.shortcut', d3)
  await d3.promise
  assert.deepEqual(commandsRun.at(-1), { id: 'chat.new', ctx: { defaultAgent: true } })
  activeService.discardTake()

  // 4. Daily note target starts recording in 'file' target
  savedState = { talk_target: { kind: 'daily-note' } }
  registry.emit('settings.opened', { page: 'shortcuts' })
  await new Promise(r => setTimeout(r, 20))
  const d4 = { shortcut: 'dictation.talk', handled: false, promise: null }
  registry.emit('app.shortcut', d4)
  await d4.promise
  assert.equal(commandsRun.at(-1).id, 'files.daily-note')
  assert.equal(activeService.takeIn('file')?.phase, 'recording')
  activeService.discardTake()

  // 5. NotAllowedError on shortcut launch offers one-tap "Tap to talk" recovery
  nextStreamError = Object.assign(new Error('gesture required'), { name: 'NotAllowedError' })
  savedState = { talk_target: { kind: 'agent', agent: 'iris' } }
  registry.emit('settings.opened', { page: 'shortcuts' })
  await new Promise(r => setTimeout(r, 20))
  const d5 = { shortcut: 'dictation.talk', handled: false, promise: null }
  registry.emit('app.shortcut', d5)
  await d5.promise
  await new Promise(r => setTimeout(r, 20))
  assert.deepEqual(commandsRun.at(-1), { id: 'chat.new', ctx: { agent: 'iris' } })
  const notice = registry.draw('composer.tool', { slot: 'notice', target: 'draft', host })
  assert.ok(notice.length > 0, 'notice rendered')
})
