import { setOwner } from '../public/owner.js'
setOwner({ id: 'you', name: 'Sam', accepts: ['you', 'owner', 'person'] })
import test from 'node:test'
import assert from 'node:assert/strict'
import { setImmediate as settle } from 'node:timers/promises'
import { createThreads } from '../public/threads.js'
import { createRunning } from '../public/running.js'
import { stoppedTurnInfo } from '../public/thread-experience.js'
import { installDom } from './fakedom.js'
import { h } from '../public/ui.js'
import { all, find, text } from './browser.js'

const AGENTS = [
  { id: 'sprout', name: 'Sprout' },
  { id: 'quill', name: 'Quill' },
  { id: 'barnabas', name: 'Barnabas Montgomery-Featherstone' },
]

const BOX = {
  ram_total_mb: 16384,
  ram_used_mb: 4096,
  can_start: 10,
  sessions: { live: 3 },
  units: { engineer_jobs: { count: 0, mb: 0 }, wakes: { count: 0, mb: 0 } },
}

function liveRow(id, agent, threadId, state = 'working') {
  return {
    id,
    agent,
    engine: agent === 'quill' ? 'codex' : 'claude-code',
    model: null,
    kind: 'thread',
    thread_id: threadId,
    thread_title: 'Two agents at once',
    title: null,
    state,
    rss_mb: 240,
    ending: { loses_work: state === 'working', text: state === 'working' ? 'ends a turn in progress' : 'resumes later' },
  }
}

test('stoppedTurnInfo recognizes durable ended_line messages and ignores unrelated system lines', () => {
  assert.deepEqual(
    stoppedTurnInfo({ id: 'm9', kind: 'system', text: "Sam ended Sprout's turn" }, { agents: AGENTS }),
    { persona: 'sprout', agent: 'Sprout', by: 'Sam', text: "Sam ended Sprout's turn" },
  )
  assert.deepEqual(
    stoppedTurnInfo({ id: 'm10', kind: 'system', text: 'Sam ended Barnabas Montgomery-Featherstone’s turn' }, { agents: AGENTS }),
    { persona: 'barnabas', agent: 'Barnabas Montgomery-Featherstone', by: 'Sam', text: 'Sam ended Barnabas Montgomery-Featherstone’s turn' },
  )
  assert.equal(stoppedTurnInfo({ id: 'm11', kind: 'system', text: "Sprout's turn failed: 500" }, { agents: AGENTS }), null)
  assert.equal(stoppedTurnInfo({ id: 'm12', kind: 'system', text: "Sprout's turn ended without a reply" }, { agents: AGENTS }), null)
  assert.equal(stoppedTurnInfo({ id: 'm13', kind: 'system', text: 'You brought in Quill' }, { agents: AGENTS }), null)
  assert.equal(stoppedTurnInfo({ id: 'm14', kind: 'message', author: 'sprout', text: "Sam ended Sprout's turn" }, { agents: AGENTS }), null)
})

test('running.stopMember ends only the matching (thread, agent) session quietly without opening Activity', async () => {
  const calls = []
  let sessions = [
    liveRow('sess-sprout-t1', 'sprout', 't1', 'working'),
    liveRow('sess-quill-t1', 'quill', 't1', 'working'),
    liveRow('sess-sprout-t2', 'sprout', 't2', 'working'),
  ]
  let openedPanel = 0
  const running = createRunning({
    agents: () => AGENTS,
    redraw() {},
    openPanel: () => { openedPanel++ },
    openConversation() {},
    api: async (method, path) => {
      calls.push([method, path])
      if (path === '/sessions/live') return { sessions, box: BOX }
      if (method === 'DELETE') {
        const sid = path.split('/').at(-1)
        sessions = sessions.filter((s) => s.id !== sid)
        return { session_id: sid, ended_turn_in: 't1' }
      }
      throw new Error(`unexpected ${method} ${path}`)
    },
  })
  await running.load()

  const res = await running.stopMember('t1', 'sprout')
  assert.equal(res.ok, true)
  assert.equal(res.ended, true)
  assert.deepEqual(
    calls.filter(([m]) => m === 'DELETE'),
    [['DELETE', '/sessions/sess-sprout-t1']],
    'only Sprout in t1 is deleted; Quill in t1 and Sprout in t2 remain live',
  )
  assert.equal(openedPanel, 0, 'inline stop does not open Activity panel')
  assert.equal(running.st.toast, null, 'inline stop does not raise Activity toast')
  assert.equal(running.forMember('t1', 'sprout'), undefined)
  assert.equal(running.forMember('t1', 'quill')?.id, 'sess-quill-t1')
  assert.equal(running.forMember('t2', 'sprout')?.id, 'sess-sprout-t2')

  // Activity's requestEnd still asks for confirmation on a working session.
  running.requestEnd(running.forMember('t1', 'quill'))
  assert.equal(running.st.confirm, 'sess-quill-t1')
  assert.equal(openedPanel, 1)
  running.stop()
})

function setupThreadTest(t) {
  installDom()
  document.querySelector = () => null
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const originalFetch = globalThis.fetch

  const threadId = 't-two'
  const state = {
    sessions: [
      liveRow('sess-sprout-t-two', 'sprout', threadId, 'working'),
      liveRow('sess-quill-t-two', 'quill', threadId, 'working'),
      liveRow('sess-sprout-other', 'sprout', 't-other', 'working'),
    ],
    members: [
      { persona: 'sprout', engine: 'claude-code', model: null, running: true, busy: true, working: true, background: 0, background_tasks: [] },
      { persona: 'quill', engine: 'codex', model: null, running: true, busy: true, working: true, background: 0, background_tasks: [] },
    ],
    turns: [
      { persona: 'sprout', engine: 'claude-code', model: null, started_at: '2026-12-21T16:00:00Z' },
      { persona: 'quill', engine: 'codex', model: null, started_at: '2026-12-21T16:00:01Z' },
    ],
    messages: [
      { id: 'm1', author: 'you', kind: 'message', at: '2026-12-21T16:00:00Z', text: '@sprout @quill Compare both approaches.' },
    ],
    deletes: [],
    holdDelete: null,
    emitEndedLine: true,
    nextId: 2,
  }

  let threadStream = null
  globalThis.fetch = async (href, { signal } = {}) => {
    const s = { href: String(href), closed: false }
    return new Response(new ReadableStream({
      start(controller) {
        const enc = new TextEncoder()
        const push = (raw) => { if (!s.closed) controller.enqueue(enc.encode(raw)) }
        s.emit = (ev) => push(`data: ${JSON.stringify(ev)}\n\n`)
        signal?.addEventListener('abort', () => {
          if (!s.closed) { s.closed = true; try { controller.close() } catch {} }
        })
        if (String(href).includes(`/threads/${threadId}/events`)) {
          threadStream = s
          push(': open ping=15000\n\n')
          s.emit({
            type: 'thread.snapshot',
            thread: threadId,
            turn: state.turns[0] ?? null,
            turns: structuredClone(state.turns),
            marks: [],
            pending: [],
            members: structuredClone(state.members),
          })
        } else if (String(href).includes('/sessions/live/events')) {
          s.emit({ type: 'sessions.live', sessions: structuredClone(state.sessions), box: BOX })
        }
      },
    }), { headers: { 'content-type': 'text/event-stream' } })
  }

  const summary = () => ({
    id: threadId,
    title: 'Two agents at once',
    default: 'sprout',
    members: structuredClone(state.members),
    unread: 0,
    working: state.members.filter((m) => m.working).length,
    background: 0,
    last: state.messages.at(-1),
  })

  const api = async (method, path, body) => {
    if (path === '/sessions/live') return { sessions: structuredClone(state.sessions), box: BOX }
    if (method === 'DELETE' && path.startsWith('/sessions/')) {
      const sid = path.split('/').at(-1)
      state.deletes.push(sid)
      if (state.holdDelete) {
        const gate = state.holdDelete
        state.holdDelete = null
        await gate
      }
      const target = state.sessions.find((s) => s.id === sid)
      state.sessions = state.sessions.filter((s) => s.id !== sid)
      if (target && target.thread_id === threadId) {
        const persona = target.agent
        const agentName = AGENTS.find((a) => a.id === persona)?.name ?? persona
        const draft = threads.st.open?.messages.find((m) => m.id === `draft:${persona}`)
        if (draft?.text) {
          const partial = {
            id: `m${state.nextId++}`,
            author: persona,
            kind: 'message',
            engine: target.engine,
            at: '2026-12-21T16:00:10Z',
            text: draft.text,
          }
          state.messages.push(partial)
          threadStream?.emit({ type: 'message.done', message: partial })
        }
        if (state.emitEndedLine) {
          const endedLine = {
            id: `m${state.nextId++}`,
            author: 'system',
            kind: 'system',
            at: '2026-12-21T16:00:11Z',
            text: `Sam ended ${agentName}'s turn`,
          }
          state.messages.push(endedLine)
          threadStream?.emit({ type: 'message.done', message: endedLine })
        }
        state.turns = state.turns.filter((turn) => turn.persona !== persona)
        state.members = state.members.map((m) => m.persona === persona ? { ...m, working: false, busy: false, running: false } : m)
        threadStream?.emit({ type: 'turn.finished', persona })
        threadStream?.emit({ type: 'members', thread: threadId, members: structuredClone(state.members), working: state.members.filter((m) => m.working).length, background: 0 })
      }
      return { session_id: sid, ended_turn_in: threadId }
    }
    if (path === '/threads' || path.startsWith('/threads?')) return { threads: [summary()], agents: AGENTS }
    if (path === `/threads/${threadId}` || path.startsWith(`/threads/${threadId}?`)) {
      return { thread: summary(), messages: structuredClone(state.messages), has_more: false, turn: state.turns[0] ?? null, turns: structuredClone(state.turns), marks: [], pending: [] }
    }
    if (method === 'POST' && path === `/threads/${threadId}/messages`) {
      const msg = { id: `m${state.nextId++}`, author: 'you', kind: 'message', at: '2026-12-21T16:01:00Z', text: body.text }
      state.messages.push(msg)
      threadStream?.emit({ type: 'message.done', message: msg })
      return { accepted: true, message: msg }
    }
    if (method === 'POST' && path.endsWith('/seen')) return { ok: true }
    if (path.includes('/drafts')) return { drafts: [] }
    return {}
  }

  let running
  running = createRunning({
    api,
    redraw() {},
    agents: () => AGENTS,
    openPanel() {},
    openConversation() {},
  })

  const field = { value: '' }
  const compose = {
    field: () => field,
    files: () => [],
    restore() {},
    clear() { field.value = '' },
    leave() {},
    dragProps: () => ({}),
    render: () => h('div', { class: 'composer' }),
    sync() {},
    dictating: () => false,
  }

  const threads = createThreads({
    api,
    redraw() {},
    agents: () => AGENTS,
    agentsReady: () => true,
    providers: () => [{ id: 'claude-code', name: 'Claude', connected: true, models: [] }, { id: 'codex', name: 'Codex', connected: true, models: [] }],
    running,
    rail: () => h('nav'),
    nav: () => h('nav'),
    enter() {},
    leave() {},
    compose,
  })

  t.after(() => {
    threads.close()
    running.stop()
    globalThis.fetch = originalFetch
  })

  return { state, running, threads, threadId, stream: () => threadStream }
}

test('stopping one running agent ends only its session, prevents double-tap, keeps partial text + Stopped mark across reload, and lets it answer again', async (t) => {
  const { state, running, threads, threadId, stream } = setupThreadTest(t)
  await running.load()
  await threads.open(threadId)
  await settle()

  // Sprout streams partial text; Quill is still Thinking.
  stream().emit({ type: 'message.delta', persona: 'sprout', draft: 'Here is the first half of the comparison.' })
  await settle()

  const before = threads.view(true)
  const stopBtns = all(before, 'tt-stop-btn')
  assert.equal(stopBtns.length, 2, 'both running agents render their own Stop pill')
  assert.deepEqual(
    stopBtns.map((b) => b.getAttribute('data-stop-persona')),
    ['sprout', 'quill'],
  )

  // Hold DELETE to verify pending state and double-tap protection.
  let releaseDelete
  state.holdDelete = new Promise((resolve) => { releaseDelete = resolve })

  const sproutStop = stopBtns[0]
  sproutStop.click()
  // Second tap while pending must be ignored.
  sproutStop.click()
  await settle()

  const pendingView = threads.view(true)
  const pendingBtn = all(pendingView, 'tt-stop-btn').find((b) => b.getAttribute('data-stop-persona') === 'sprout')
  const quillBtnWhilePending = all(pendingView, 'tt-stop-btn').find((b) => b.getAttribute('data-stop-persona') === 'quill')
  assert.equal(pendingBtn.hasAttribute('disabled'), true, 'stopping pill is disabled while ending')
  assert.match(text(pendingBtn), /Stopping…/)
  assert.equal(quillBtnWhilePending.hasAttribute('disabled'), false, 'other agent Stop pill stays active')

  releaseDelete()
  await settle()
  await settle()

  assert.deepEqual(state.deletes, ['sess-sprout-t-two'], 'DELETE was called once and only for Sprout in this thread')
  assert.equal(running.forMember(threadId, 'quill')?.id, 'sess-quill-t-two', 'Quill session is untouched')
  assert.equal(running.forMember('t-other', 'sprout')?.id, 'sess-sprout-other', 'Sprout in another thread is untouched')

  const afterStop = threads.view(true)
  const remainingStops = all(afterStop, 'tt-stop-btn')
  assert.equal(remainingStops.length, 1, 'only Quill still has a Stop pill')
  assert.equal(remainingStops[0].getAttribute('data-stop-persona'), 'quill')

  const runs = all(afterStop, 'tt-author-run')
  const sproutRun = runs.find((r) => r.getAttribute('data-author') === 'sprout')
  assert.ok(sproutRun, 'Sprout author run stays in thread')
  assert.match(text(sproutRun), /Here is the first half of the comparison\./, 'partial text stays')
  const stoppedMark = find(sproutRun, 'tt-stopped')
  assert.ok(stoppedMark, 'grey Stopped mark sits inside Sprout run')
  assert.equal(text(stoppedMark).trim(), 'Stopped')
  assert.equal(all(sproutRun, 'tt-author-pill').length, 1, 'partial reply and Stopped mark share one author header')

  // Simulate reload: close and reopen thread from durable messages.
  threads.close()
  await threads.open(threadId)
  await settle()

  const reloaded = threads.view(true)
  const reloadedStops = all(reloaded, 'tt-stop-btn')
  assert.equal(reloadedStops.length, 1, 'after reload, Sprout is not running and Quill is still running')
  assert.equal(reloadedStops[0].getAttribute('data-stop-persona'), 'quill')
  const reloadedSprout = all(reloaded, 'tt-author-run').find((r) => r.getAttribute('data-author') === 'sprout')
  assert.match(text(reloadedSprout), /Here is the first half of the comparison\./)
  assert.equal(text(find(reloadedSprout, 'tt-stopped')).trim(), 'Stopped', 'Stopped mark survives reload')

  // Messaging Sprout again starts a fresh turn and answers cleanly.
  state.members = state.members.map((m) => m.persona === 'sprout' ? { ...m, working: true, busy: true, running: true } : m)
  state.turns.push({ persona: 'sprout', engine: 'claude-code', model: null, started_at: '2026-12-21T16:01:00Z' })
  state.sessions.push(liveRow('sess-sprout-t-two-2', 'sprout', threadId, 'working'))
  stream().emit({ type: 'turn.started', persona: 'sprout', engine: 'claude-code', started_at: '2026-12-21T16:01:00Z' })
  stream().emit({ type: 'members', thread: threadId, members: structuredClone(state.members), working: 2, background: 0 })
  await settle()
  assert.equal(all(threads.view(true), 'tt-stop-btn').length, 2, 'Sprout gets a Stop pill again on its new turn')

  const freshReply = { id: 'm99', author: 'sprout', kind: 'message', engine: 'claude-code', at: '2026-12-21T16:01:05Z', text: 'Here is the right comparison.' }
  state.messages.push(freshReply)
  state.turns = state.turns.filter((turn) => turn.persona !== 'sprout')
  state.members = state.members.map((m) => m.persona === 'sprout' ? { ...m, working: false, busy: false, running: false } : m)
  stream().emit({ type: 'message.done', message: freshReply })
  stream().emit({ type: 'turn.finished', persona: 'sprout' })
  await settle()
  assert.match(text(threads.view(true)), /Here is the right comparison\./)
})

test('live tool step before prose shows Stop beside the step fold without duplicating awaiting-words', async (t) => {
  const { running, threads, threadId, stream } = setupThreadTest(t)
  await running.load()
  await threads.open(threadId)
  await settle()

  stream().emit({ type: 'turn.step', persona: 'sprout', label: 'Read: plan.md', steps: 1 })
  await settle()

  const view = threads.view(true)
  const sproutDraft = all(view, 'tt-message').find((el) => el.getAttribute('data-message-id') === 'draft:sprout')
  assert.ok(sproutDraft)
  assert.equal(all(sproutDraft, 'awaiting-words').length, 0, 'no duplicate awaiting-words during live step fold')
  assert.equal(all(sproutDraft, 'tt-stop-btn').length, 1, 'live step fold still offers Stop')
  assert.equal(all(sproutDraft, 'tt-stop-btn')[0].getAttribute('data-stop-persona'), 'sprout')
})
