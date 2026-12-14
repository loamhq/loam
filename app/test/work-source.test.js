// Work-only models (lib/loam_work_scope.py) as one source in the pickers:
// Houshcode's OpenCode models and its Claude Code models listed together,
// each saving the runtime it really runs on; offered only in a work thread;
// a thread's Work or personal mark; the agent's work model. Fixtures only.
import test from 'node:test'
import assert from 'node:assert/strict'
import { createThreads } from '../public/threads.js'
import { modelChoicesOf, effortsOf, workModelsOf, workSourceOf, isWorkPick, WORK_SOURCE } from '../public/providers.js'
import { installDom } from './fakedom.js'
import { all, find, text } from './browser.js'

const PROVIDERS = [
  { id: 'claude-code', name: 'Claude Code', connected: true, models: [
    { id: 'opus', name: 'Opus' },
    { id: 'hooshcode/opus', name: 'Opus (Houshcode)', source: 'Houshcode', per_chat: true, work_only: true, agent_ok: false },
  ] },
  { id: 'opencode', name: 'OpenCode', connected: true, models: [
    { id: 'fireworks-ai/kimi-k3', name: 'Kimi K3', source: 'Fireworks AI' },
    { id: 'hooshcode/glm-5.3', name: 'Houshcode · GLM-5.3', source: 'Houshcode', unofficial: true, work_only: true, agent_ok: true },
    { id: 'hooshcode-gpt/gpt-6-luna', name: 'Houshcode · GPT-6-Luna', source: 'Houshcode', unofficial: true, work_only: true, agent_ok: true },
  ] },
  { id: 'codex', name: 'Codex', connected: true, models: [{ id: 'gpt-x', name: 'GPT X' }] },
]

test('the work-only models of both runtimes are one source, each saying where it runs', () => {
  const source = workSourceOf(PROVIDERS)
  assert.equal(source.id, WORK_SOURCE); assert.equal(source.connected, true)
  assert.deepEqual(source.models.map((m) => [m.id, m.runtime, m.name, m.agent_ok ?? false]), [
    ['hooshcode/opus', 'claude-code', 'Opus', false],
    ['hooshcode/glm-5.3', 'opencode', 'GLM-5.3', true],
    ['hooshcode-gpt/gpt-6-luna', 'opencode', 'GPT-6-Luna', true],
  ])
  assert.match(source.models[0].via, /Claude Code · this chat only/)
  assert.match(source.models[1].via, /OpenCode/)
  // Their runtimes' own lists leave them out.
  assert.deepEqual(modelChoicesOf(PROVIDERS[0]).map((m) => m.id), ['opus'])
  assert.deepEqual(modelChoicesOf(PROVIDERS[1]).map((m) => m.id), ['fireworks-ai/kimi-k3'])
  assert.deepEqual(workModelsOf(PROVIDERS).filter((m) => m.agent_ok).map((m) => m.id), ['hooshcode/glm-5.3', 'hooshcode-gpt/gpt-6-luna'])
})

test('a pick is known as work-only by the catalog, or by how a stale id is written', () => {
  assert.equal(isWorkPick(PROVIDERS, 'opencode', 'hooshcode/glm-5.3'), true)
  assert.equal(isWorkPick(PROVIDERS, 'opencode', 'hooshcode/glm-old'), true)
  assert.equal(isWorkPick(PROVIDERS, 'opencode', 'fireworks-ai/kimi-k3'), false)
  assert.equal(isWorkPick(PROVIDERS, 'claude-code', 'opus'), false)
  assert.equal(isWorkPick(PROVIDERS, 'codex', 'hooshcode/gpt'), false)
  assert.equal(workSourceOf([{ id: 'opencode', connected: false, models: PROVIDERS[1].models }]).connected, false)
})

function setup({ scope = 'work', scope_by = scope ? 'owner' : null, manage = true, members, messages = [] } = {}) {
  installDom(); globalThis.innerWidth = 390
  const record = { id: 'one', title: 'A thread', default: 'sprout', scope, scope_by, work: scope === 'work',
    members: members ?? [{ persona: 'sprout', engine: 'claude-code', engine_override: null, model: null, work_model: null }] }
  const calls = []
  const threads = createThreads({ redraw() {}, agents: () => [{ id: 'sprout', name: 'Sprout' }],
    providers: () => PROVIDERS, compose: {}, nav: () => null,
    api: async (method, route, body) => {
      calls.push({ method, route, body })
      for (const [persona, value] of Object.entries(body.engine ?? {})) {
        const m = record.members.find((x) => x.persona === persona); m.engine = value; m.engine_override = value; m.model = null
      }
      for (const [persona, value] of Object.entries(body.model ?? {})) record.members.find((x) => x.persona === persona).model = value
      if ('scope' in body) { record.scope = body.scope; record.scope_by = body.scope ? 'owner' : null; record.work = body.scope === 'work' }
      return structuredClone(record)
    } })
  threads.st.manage = manage
  threads.st.open = { thread: structuredClone(record), messages, typing: new Set(), permissions: new Map() }
  const view = () => threads.view(false)
  const control = (label) => all(view(), 'modelbtn').find((n) => n.getAttribute('aria-label') === label)
  const click = (node) => { assert.ok(node, 'control exists'); node.fire('click') }
  const rows = () => all(find(view(), 'tt-configuration-options'), 'setrow')
  const row = (value) => rows().find((n) => n.getAttribute('data-value') === value)
  return { threads, record, calls, view, control, click, rows, row }
}

test('in a work thread the source is offered beside the providers, and a model saves its own runtime', async () => {
  const f = setup()
  f.click(f.control('Provider for Sprout'))
  const source = f.row(WORK_SOURCE)
  assert.ok(source, 'the source is listed'); assert.equal(source.hasAttribute('disabled'), false)
  assert.match(text(source), /Houshcode/)
  f.click(source)
  assert.deepEqual(f.calls, [], 'choosing the source saves nothing yet')
  assert.deepEqual(f.rows().map((n) => n.getAttribute('data-value')), ['', 'hooshcode/opus', 'hooshcode/glm-5.3', 'hooshcode-gpt/gpt-6-luna'])
  assert.match(text(f.row('hooshcode/opus')), /this chat only/)
  f.click(f.row('hooshcode/glm-5.3')); await f.threads.st.open.patchTail
  assert.deepEqual(f.calls.map((c) => c.body), [{ engine: { sprout: 'opencode' }, model: { sprout: 'hooshcode/glm-5.3' } }])
  f.threads.st.open.thread = structuredClone(f.record)
  assert.match(text(f.control('Provider for Sprout')), /Houshcode/)
  assert.match(text(f.control('Model for Sprout')), /GLM-5\.3/)
  f.click(f.control('Model for Sprout'))
  f.click(f.row('hooshcode/opus')); await f.threads.st.open.patchTail
  assert.deepEqual(f.calls.at(-1).body, { engine: { sprout: 'claude-code' }, model: { sprout: 'hooshcode/opus' } })
  f.threads.pause()
})

test('a model Houshcode refused a moment ago is listed, marked with why, and not offered', async () => {
  const refusing = structuredClone(PROVIDERS)
  refusing[0].models[1].refused = 'Houshcode refused hooshcode/opus at 23:03 UTC (403)'
  assert.equal(workModelsOf(refusing)[0].refused, 'Houshcode refused hooshcode/opus at 23:03 UTC (403)')
  assert.equal(workModelsOf(PROVIDERS)[0].refused, undefined)
  // The menu, built on the refusing catalog.
  installDom(); globalThis.innerWidth = 390
  const record = { id: 'one', title: 'A thread', default: 'sprout', scope: 'work', scope_by: 'owner', work: true,
    members: [{ persona: 'sprout', engine: 'claude-code', engine_override: null, model: null, work_model: null }] }
  const calls = []
  const threads = createThreads({ redraw() {}, agents: () => [{ id: 'sprout', name: 'Sprout' }], providers: () => refusing,
    compose: {}, nav: () => null, api: async (m, r, body) => { calls.push(body); return structuredClone(record) } })
  threads.st.manage = true
  threads.st.open = { thread: structuredClone(record), messages: [], typing: new Set(), permissions: new Map() }
  const view = () => threads.view(false)
  const control = all(view(), 'modelbtn').find((n) => n.getAttribute('aria-label') === 'Provider for Sprout')
  control.fire('click')
  all(find(view(), 'tt-configuration-options'), 'setrow').find((n) => n.getAttribute('data-value') === WORK_SOURCE).fire('click')
  const rows = all(find(view(), 'tt-configuration-options'), 'setrow')
  const opus = rows.find((n) => n.getAttribute('data-value') === 'hooshcode/opus')
  assert.match(text(opus), /Refused by Houshcode \(403\)/)
  assert.equal(opus.hasAttribute('disabled'), true)
  const glm = rows.find((n) => n.getAttribute('data-value') === 'hooshcode/glm-5.3')
  assert.equal(glm.hasAttribute('disabled'), false)
  opus.fire('click')
  assert.deepEqual(calls, [], 'a refused model saves nothing')
  threads.pause()
})

test('outside a work thread the source is shown but cannot be chosen, and a saved pick says why it will not run', () => {
  const refused = "This thread is not marked as work, so 'hooshcode/glm-5.3' is not used."
  const f = setup({ scope: null, members: [{ persona: 'sprout', engine: 'opencode', engine_override: 'opencode', model: 'hooshcode/glm-5.3', work_model: null, refused }] })
  // The saved pick is kept and shown where it belongs: nothing is migrated.
  assert.match(text(f.control('Provider for Sprout')), /Houshcode/)
  assert.match(text(f.view()), /is not marked as work/)
  f.click(f.control('Provider for Sprout'))
  const source = f.row(WORK_SOURCE)
  assert.ok(source.hasAttribute('disabled')); assert.match(text(source), /Work threads only/)
  f.threads.pause()
})

test("a work thread's member with no model of its own shows its agent's work model, or why it is not used", () => {
  const ok = setup({ members: [{ persona: 'sprout', engine: 'claude-code', engine_override: null, model: null,
    work_model: { provider: 'opencode', model: 'hooshcode/glm-5.3', available: true, reason: null } }] })
  assert.match(text(ok.control('Model for Sprout')), /Agent’s work model · GLM-5\.3/)
  assert.match(text(ok.control('Provider for Sprout')), /Houshcode/)
  ok.threads.pause()
  const stale = setup({ members: [{ persona: 'sprout', engine: 'claude-code', engine_override: null, model: null,
    work_model: { provider: 'opencode', model: 'hooshcode/glm-old', available: false, reason: 'Houshcode does not list hooshcode/glm-old right now' } }] })
  assert.match(text(stale.control('Model for Sprout')), /work model unavailable/)
  assert.match(text(stale.control('Provider for Sprout')), /Claude Code/)
  assert.match(text(stale.view()), /does not list hooshcode\/glm-old/)
  stale.threads.pause()
})

test('Work or personal: an empty thread is marked at once; one with messages asks first', async () => {
  const empty = setup({ scope: null })
  const chip = (f, label) => all(f.view(), 'tt-scope-chip').find((n) => text(n) === label)
  assert.equal(chip(empty, 'Automatic').getAttribute('aria-pressed'), 'true')
  empty.click(chip(empty, 'Work')); await empty.threads.st.open.patchTail
  assert.deepEqual(empty.calls.map((c) => c.body), [{ scope: 'work' }])
  empty.threads.pause()

  const said = setup({ scope: null, messages: [{ id: 'm1', author: 'owner', text: 'hi', kind: 'message' }] })
  said.click(chip(said, 'Work'))
  assert.deepEqual(said.calls, [], 'nothing is saved before the confirmation')
  assert.match(text(find(said.view(), 'tt-scope-confirm')), /already has 1 message/)
  said.click(all(find(said.view(), 'tt-scope-confirm'), 'pillbtn')[0]); await said.threads.st.open.patchTail
  assert.deepEqual(said.calls.map((c) => c.body), [{ scope: 'work', scope_confirm: true }])
  said.click(chip(said, 'Personal')); await said.threads.st.open.patchTail
  assert.deepEqual(said.calls.at(-1).body, { scope: 'personal' })
  said.threads.pause()
})

test('composer model picker: personal thread disables Houshcode models with policy reason, and regular refused models stay disabled with reason', async () => {
  const providers = structuredClone(PROVIDERS)
  providers[0].models.push({ id: 'sonnet', name: 'Sonnet', refused: 'Refused by upstream (403)' })
  providers.push({ id: 'antigravity', name: 'Gemini', connected: true, models: [
    { id: 'gemini-4-neon-low', name: 'Gemini 4 Neon (Low)', refused: 'Refused (403)' },
    { id: 'gemini-4-neon-high', name: 'Gemini 4 Neon (High)', refused: 'Refused (403)' },
    { id: 'gemini-4-lite-low', name: 'Gemini 4 Lite (Low)', refused: 'Refused (403)' },
    { id: 'gemini-4-lite-high', name: 'Gemini 4 Lite (High)' },
  ] })
  assert.equal(modelChoicesOf(providers[3]).find((m) => m.id === 'gemini-4-neon')?.refused, 'Refused (403)')
  assert.equal(modelChoicesOf(providers[3]).find((m) => m.id === 'gemini-4-lite')?.refused, undefined)
  assert.equal(effortsOf(providers[3], 'gemini-4-lite').find((e) => e.id === 'low')?.refused, 'Refused (403)')

  installDom(); globalThis.innerWidth = 390
  const record = { id: 'one', title: 'Personal chat', default: 'sprout', scope: 'personal', scope_by: 'owner', work: false,
    members: [{ persona: 'sprout', engine: 'opencode', engine_override: 'opencode', model: 'hooshcode/glm-5.3', work_model: null }] }
  const calls = []
  const compose = { field: () => document.createElement('div'), render: ({ modelControl }) => modelControl, dragProps: () => ({}) }
  const threads = createThreads({ redraw() {}, agents: () => [{ id: 'sprout', name: 'Sprout' }], providers: () => providers,
    compose, nav: () => null, api: async (m, r, body) => { calls.push(body); return structuredClone(record) } })
  threads.st.manage = false
  threads.st.open = { thread: structuredClone(record), messages: [], typing: new Set(), permissions: new Map(), configuration: { returnLabel: 'Providers & models' } }
  const view = () => threads.view(false)
  const control = (label) => all(view(), 'modelbtn').find((n) => n.getAttribute('aria-label') === label)
  const rows = () => all(find(view(), 'tt-configuration-options'), 'setrow')
  const row = (value) => rows().find((n) => n.getAttribute('data-value') === value)

  control('Provider for Sprout').fire('click')
  const workProvider = row(WORK_SOURCE)
  assert.equal(workProvider.hasAttribute('disabled'), true)
  assert.equal(workProvider.getAttribute('aria-disabled'), 'true')
  assert.match(text(workProvider), /Work threads only/)
  workProvider.fire('click')
  assert.ok(find(view(), 'tt-configuration-options'), 'clicking disabled option keeps menu open')

  control('Model for Sprout').fire('click')
  const glm = row('hooshcode/glm-5.3')
  assert.equal(glm.hasAttribute('disabled'), true)
  assert.equal(glm.getAttribute('aria-disabled'), 'true')
  assert.match(text(glm), /Work threads only/)
  assert.match(glm.getAttribute('aria-description') || '', /Work threads only/)
  glm.fire('click')
  assert.deepEqual(calls, [], 'disabled model in personal thread saves nothing')

  // Regular provider model with refused is also disabled in the composer picker.
  threads.st.open.thread.members[0] = { persona: 'sprout', engine: 'claude-code', engine_override: null, model: null, work_model: null }
  threads.st.open.choice = null
  control('Model for Sprout').fire('click')
  const sonnet = row('sonnet')
  assert.equal(sonnet.hasAttribute('disabled'), true)
  assert.equal(sonnet.getAttribute('aria-disabled'), 'true')
  assert.match(text(sonnet), /Refused by upstream \(403\)/)
  sonnet.fire('click')
  assert.deepEqual(calls, [], 'refused regular model saves nothing')
  threads.pause()
})
