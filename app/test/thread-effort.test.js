import test from 'node:test'
import assert from 'node:assert/strict'
import { createThreads } from '../public/threads.js'
import { composerModel } from '../public/thread-experience.js'
import { fullStepSegments } from '../public/thread-steps.js'
import { modelCarriesEffort } from '../public/providers.js'
import { mount as mountTranscript } from '../public/page/transcript.js'
import { installDom } from './fakedom.js'
import { all, find, text } from './browser.js'

const PROVIDERS = [
  {
    id: 'claude-code', name: 'Claude', connected: true,
    models: [
      { id: 'opus', name: 'Opus', resolves_to: 'claude-opus-5-5' },
      { id: 'fable', name: 'Fable', resolves_to: 'claude-fable-5-2' },
    ],
    efforts: ['low', 'medium', 'high', 'xhigh', 'max'],
  },
  {
    id: 'codex', name: 'ChatGPT', connected: true,
    models: [
      { id: 'gpt-6-luna', name: 'GPT-6-Luna', default: true, efforts: ['low', 'medium', 'high', 'xhigh', 'max'] },
      { id: 'gpt-6.1-sol', name: 'GPT-6.1-Sol', default: false, efforts: ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'] },
    ],
    efforts: ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'],
  },
  {
    id: 'antigravity', name: 'Gemini', connected: true,
    models: [
      { id: 'gemini-4-neon-high', name: 'Gemini 4 Neon (High)', efforts: [] },
      { id: 'gemini-pro-orchestrator-neon', name: 'Orchestrator (Neon)', efforts: ['low', 'medium', 'high', 'xhigh', 'max'] },
    ],
    efforts: ['low', 'medium', 'high', 'xhigh', 'max'],
  },
  {
    id: 'opencode', name: 'OpenCode', connected: true,
    default_model: 'fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash',
    models: [
      { id: 'fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro', name: 'Kimi K3.1 Pro', efforts: ['low', 'medium', 'high'] },
      { id: 'fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash', name: 'DeepSeek V4.1 Flash', default: true, efforts: [] },
    ],
    efforts: ['low', 'medium', 'high'],
  },
]

test('composerModel appends thinking level only when the effective model supports separate levels', () => {
  assert.deepEqual(
    composerModel({ persona: 'sprout', engine: 'claude-code', model: 'opus', effort: 'high' }, [], PROVIDERS),
    { name: 'Opus 5.5 · high', title: "Agent's choice: Opus (now Opus 5.5) · Thinking: high", effort: 'high' },
  )
  assert.deepEqual(
    composerModel({ persona: 'sprout', engine: 'codex', model: 'gpt-6-luna', effort: null, default_effort: 'high' }, [], PROVIDERS),
    { name: 'GPT-6-Luna · high', title: null, effort: 'high' },
  )
  assert.deepEqual(
    composerModel({ persona: 'sprout', engine: 'codex', model: 'gpt-6-luna', effort: 'max', default_effort: 'high' }, [], PROVIDERS),
    { name: 'GPT-6-Luna · max', title: null, effort: 'max' },
  )
  // Gemini 4 Neon encodes level in model name -> never duplicate effort
  assert.deepEqual(
    composerModel({ persona: 'sprout', engine: 'antigravity', model: 'gemini-4-neon-high', effort: null, default_effort: 'high' }, [], PROVIDERS),
    { name: 'Gemini 4 Neon', title: null },
  )
  // Gemini Orchestrator supports separate efforts
  assert.deepEqual(
    composerModel({ persona: 'sprout', engine: 'antigravity', model: 'gemini-pro-orchestrator-neon', effort: 'xhigh' }, [], PROVIDERS),
    { name: 'Orchestrator (Neon) · xhigh', title: null, effort: 'xhigh' },
  )
  // OpenCode: reasoning model shows effort, non-reasoning model omits it
  assert.deepEqual(
    composerModel({ persona: 'nova', engine: 'opencode', model: 'fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro', effort: 'medium' }, [], PROVIDERS),
    { name: 'Kimi K3.1 Pro · medium', title: null, effort: 'medium' },
  )
  assert.deepEqual(
    composerModel({ persona: 'nova', engine: 'opencode', model: 'fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash', effort: null, default_effort: 'high' }, [], PROVIDERS),
    { name: 'DeepSeek V4.1 Flash', title: null },
  )
})

function setupThread({ members, messages = [], manage = false, configuration = false, ignore = false } = {}) {
  installDom()
  globalThis.innerWidth = 390
  const transcriptUI = mountTranscript({
    state: { providers: PROVIDERS },
    openBlocks: new Set(),
    longToolDetails: new Set(),
    openTurns: new Set(),
    schedule() {},
    copyButton: () => null,
    openFileRef() {},
  })
  const record = {
    id: 'one', title: 'Thinking test', default: members[0]?.persona ?? null,
    members: structuredClone(members),
  }
  const calls = []
  let composerProps = null
  const threads = createThreads({
    redraw() {},
    agents: () => members.map((m) => ({ id: m.persona, name: m.persona[0].toUpperCase() + m.persona.slice(1) })),
    providers: () => PROVIDERS,
    stepUI: {
      fold: () => null,
      tool: () => null,
      item: () => null,
      facts: (item, engine) => transcriptUI.turnFacts(item, PROVIDERS.find((p) => p.id === engine) ?? null),
      reveal() {},
    },
    compose: {
      field: () => ({ value: '', querySelectorAll: () => [] }),
      render: (ctx) => { composerProps = ctx; return ctx.modelControl },
      files: () => [],
      busy: () => false,
      dictating: () => false,
      dragProps: () => ({}),
    },
    nav: () => null,
    api: async (method, route, body) => {
      calls.push({ method, route, body })
      if (!ignore) {
        for (const [persona, value] of Object.entries(body.engine ?? {})) {
          const m = record.members.find((row) => row.persona === persona)
          if (m) { m.engine = value; m.model = null; m.effort = null }
        }
        for (const [persona, value] of Object.entries(body.model ?? {})) {
          const m = record.members.find((row) => row.persona === persona)
          if (m) m.model = value
        }
        for (const [persona, value] of Object.entries(body.effort ?? {})) {
          const m = record.members.find((row) => row.persona === persona)
          if (m) m.effort = value
        }
      }
      return structuredClone(record)
    },
  })
  threads.st.manage = manage
  threads.st.open = {
    thread: structuredClone(record),
    messages: structuredClone(messages),
    typing: new Set(),
    permissions: new Map(),
    configuration: configuration ? { returnLabel: 'Providers & models' } : null,
  }
  const view = () => threads.view(false)
  const control = (tree, label) => all(tree, 'modelbtn').find((n) => n.getAttribute('aria-label') === label)
  return { threads, record, calls, view, control, composer: () => composerProps }
}

test('Providers & models sheet and Thread details show Thinking beside Provider & Model and hide it for Gemini 4 Neon / OpenCode non-reasoning', async () => {
  const members = [
    { persona: 'sprout', engine: 'claude-code', engine_override: null, model: 'opus', effort: null, default_model: 'opus', default_effort: 'high' },
    { persona: 'cleo', engine: 'antigravity', engine_override: 'antigravity', model: 'gemini-4-neon-high', effort: null, default_model: null, default_effort: null },
    { persona: 'orch', engine: 'antigravity', engine_override: 'antigravity', model: 'gemini-pro-orchestrator-neon', effort: 'xhigh', default_model: null, default_effort: null },
    { persona: 'nova', engine: 'opencode', engine_override: 'opencode', model: null, effort: null, default_model: null, default_effort: null },
  ]
  for (const mode of [{ configuration: true }, { manage: true }]) {
    const f = setupThread({ members, ...mode })
    const tree = f.view()
    const sproutThinking = f.control(tree, 'Thinking for Sprout')
    assert.ok(sproutThinking, 'Claude member shows Thinking control')
    assert.equal(text(sproutThinking), 'Thinking · high')
    assert.equal(f.control(tree, 'Thinking for Cleo'), undefined, 'Gemini 4 Neon hides Thinking control')
    const orchThinking = f.control(tree, 'Thinking for Orch')
    assert.ok(orchThinking, 'Gemini Orchestrator shows Thinking control')
    assert.equal(text(orchThinking), 'Thinking · xhigh')
    assert.equal(f.control(tree, 'Thinking for Nova'), undefined, 'OpenCode default model with efforts:[] hides Thinking control')

    // Open Sprout's Thinking listbox: default option displays Agent’s default · high
    sproutThinking.fire('click')
    const listbox = find(f.view(), 'tt-configuration-options')
    const defOpt = all(listbox, 'setrow').find((n) => n.getAttribute('data-value') === '')
    assert.match(text(defOpt), /Agent’s default · high/)
    const maxOpt = all(listbox, 'setrow').find((n) => n.getAttribute('data-value') === 'max')
    maxOpt.fire('click')
    await f.threads.st.open.patchTail
    assert.deepEqual(f.calls.at(-1).body, { effort: { sprout: 'max' } })
    assert.equal(text(f.control(f.view(), 'Thinking for Sprout')), 'Thinking · max')

    // Switching Orch from Gemini Orchestrator (with effort: xhigh) to Gemini 4 Neon clears effort and hides Thinking
    f.control(f.view(), 'Model for Orch').fire('click')
    const modelOpts = find(f.view(), 'tt-configuration-options')
    all(modelOpts, 'setrow').find((n) => n.getAttribute('data-value') === 'gemini-4-neon-high').fire('click')
    await f.threads.st.open.patchTail
    assert.deepEqual(f.calls.at(-1).body, {
      model: { orch: 'gemini-4-neon-high' },
      effort: { orch: null },
    })
    assert.equal(f.control(f.view(), 'Thinking for Orch'), undefined, 'Thinking disappears after switching to Gemini 4 Neon')
    f.threads.pause()
  }
})

test('ignored effort write reports an honest error instead of claiming saved', async () => {
  const f = setupThread({
    members: [{ persona: 'sprout', engine: 'claude-code', model: 'opus', effort: null, default_effort: null }],
    manage: true,
    ignore: true,
  })
  f.control(f.view(), 'Thinking for Sprout').fire('click')
  all(find(f.view(), 'tt-configuration-options'), 'setrow').find((n) => n.getAttribute('data-value') === 'high').fire('click')
  await f.threads.st.open.patchTail
  assert.match(f.threads.st.open.error, /hasn’t applied/)
  assert.equal(f.threads.st.open.configurationSaved, false)
  f.threads.pause()
})

test('response timestamp details show Thinking level alongside turn facts, handle step-less replies, and stay clean for older & Gemini Neon replies', () => {
  const at = '2026-12-04T21:47:00Z'
  const messages = [
    {
      id: 'm1', author: 'sprout', kind: 'message', engine: 'claude-code', model: 'claude-opus-5-5', effort: 'high', at,
      text: 'Reply with steps and effort.', did: [],
      steps: [
        { type: 'text', text: 'Reply with steps and effort.', message: { model: 'claude-opus-5-5' } },
        { type: 'end', event: { type: 'result', usage: { input_tokens: 900, output_tokens: 210 }, total_cost_usd: 0.015, duration_ms: 1200, is_error: false } },
      ],
    },
    {
      id: 'm2', author: 'sprout', kind: 'message', engine: 'codex', model: 'gpt-6-luna', effort: 'xhigh', at,
      text: 'Reply without loaded steps yet.', did: [],
    },
    {
      id: 'm3', author: 'sprout', kind: 'message', engine: 'claude-code', model: 'claude-fable-5-1', at,
      text: 'Older reply with steps and no effort.', did: [],
      steps: [
        { type: 'text', text: 'Older reply with steps and no effort.', message: { model: 'claude-fable-5-1' } },
        { type: 'end', event: { type: 'result', usage: { input_tokens: 400, output_tokens: 80 }, duration_ms: 800, is_error: false } },
      ],
    },
    {
      id: 'm4', author: 'cleo', kind: 'message', engine: 'antigravity', model: 'gemini-4-neon-high', effort: 'high', at,
      text: 'Gemini 4 Neon reply must never duplicate effort.', did: [],
      steps: [
        { type: 'text', text: 'Gemini 4 Neon reply must never duplicate effort.', message: { model: 'gemini-4-neon-high' } },
        { type: 'end', event: { type: 'result', usage: { input_tokens: 500, output_tokens: 90 }, duration_ms: 600, is_error: false } },
      ],
    },
    {
      id: 'm5', author: 'sprout', kind: 'message', engine: 'claude-code', at,
      text: 'Oldest reply with no model, no effort, no steps.', did: [],
    },
  ]
  const f = setupThread({
    members: [
      { persona: 'sprout', engine: 'claude-code', model: 'opus', effort: 'high', default_model: 'opus', default_effort: null },
      { persona: 'cleo', engine: 'antigravity', model: 'gemini-4-neon-high', effort: null, default_model: null, default_effort: null },
    ],
    messages,
  })
  const msgNode = (id) => all(f.view(), 'tt-message').find((n) => n.getAttribute('data-message-id') === id)
  // Composer pill shows Opus 5.5 · high
  f.view()
  assert.equal(text(f.composer().modelControl), 'Opus 5.5 · high')

  // m1: with steps + effort -> shows Thinking: high
  find(msgNode('m1'), 'tt-time-button').fire('click')
  const facts1 = text(find(msgNode('m1'), 'tt-turn-facts'))
  assert.match(facts1, /Opus 5\.5 · Thinking: high · 900 in \/ 210 out · 1\.2s · \$0\.0150 total/)

  // m2: no steps yet -> clickable timestamp shows provider, model, and Thinking: xhigh
  find(msgNode('m2'), 'tt-time-button').fire('click')
  const facts2 = text(find(msgNode('m2'), 'tt-turn-facts'))
  assert.equal(facts2, 'ChatGPT · GPT-6-Luna · Thinking: xhigh')

  // m3: older reply without effort -> clean, no Thinking / unknown
  find(msgNode('m3'), 'tt-time-button').fire('click')
  const facts3 = text(find(msgNode('m3'), 'tt-turn-facts'))
  assert.doesNotMatch(facts3, /Thinking|unknown/i)
  assert.match(facts3, /Fable 5\.1 · 400 in \/ 80 out · 0\.8s/)

  // m4: Gemini 4 Neon -> no duplicate Thinking
  find(msgNode('m4'), 'tt-time-button').fire('click')
  const facts4 = text(find(msgNode('m4'), 'tt-turn-facts'))
  assert.match(facts4, /Gemini 4 Neon \(High\)/)
  assert.doesNotMatch(facts4, /Thinking:/i)

  // m5: oldest reply without model/effort/steps -> plain time, no button
  assert.equal(find(msgNode('m5'), 'tt-time-button'), null)
  assert.ok(find(msgNode('m5'), 'tt-message-time'))

  // Sanity check modelCarriesEffort & fullStepSegments effort propagation
  assert.equal(modelCarriesEffort(PROVIDERS[2], 'gemini-4-neon-high', 'Gemini 4 Neon (High)'), true)
  assert.equal(modelCarriesEffort(PROVIDERS[2], 'gemini-pro-orchestrator-neon', 'Orchestrator (Neon)'), false)
  const segs = fullStepSegments(messages[0].steps, 'claude-opus-5-5', 'max')
  assert.equal(segs.find((s) => s.item?.kind === 'result').item.effort, 'max')
  f.threads.pause()
})
