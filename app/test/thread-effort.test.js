import test from 'node:test'
import assert from 'node:assert/strict'
import { createThreads } from '../public/threads.js'
import { composerModel, replyChip } from '../public/thread-experience.js'
import { fullStepSegments } from '../public/thread-steps.js'
import {
  modelChoicesOf, effortsOf, parseModelEffort, baseModelId,
  resolveVariantModel, splitTurnModelAndEffort,
} from '../public/providers.js'
import { createProfiles, mountProfile } from '../public/agent-profile.js'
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
      { id: 'gemini-4-neon-high', name: 'Gemini 4 Neon (High)', efforts: ['low', 'medium', 'high', 'xhigh'] },
      { id: 'gemini-4-neon-xhigh', name: 'Gemini 4 Neon (Extra High)', efforts: ['low', 'medium', 'high', 'xhigh'] },
      { id: 'gemini-4-neon-medium', name: 'Gemini 4 Neon (Medium)', efforts: ['low', 'medium', 'high', 'xhigh'] },
      { id: 'gemini-4-neon-low', name: 'Gemini 4 Neon (Low)', efforts: ['low', 'medium', 'high', 'xhigh'] },
      { id: 'gemini-4-carbon-medium', name: 'Gemini 4 Carbon (Medium)', efforts: ['low', 'medium', 'high'] },
      { id: 'gemini-4-carbon-high', name: 'Gemini 4 Carbon (High)', efforts: ['low', 'medium', 'high'] },
      { id: 'gemini-4-carbon-low', name: 'Gemini 4 Carbon (Low)', efforts: ['low', 'medium', 'high'] },
      { id: 'gemini-4-hydrogen-high', name: 'Gemini 4 Hydrogen (High)', efforts: ['low', 'medium', 'high', 'xhigh'] },
      { id: 'gemini-4-hydrogen-xhigh', name: 'Gemini 4 Hydrogen (XHigh)', efforts: ['low', 'medium', 'high', 'xhigh'] },
      { id: 'gemini-4-hydrogen-medium', name: 'Gemini 4 Hydrogen (Medium)', efforts: ['low', 'medium', 'high', 'xhigh'] },
      { id: 'gemini-4-hydrogen-low', name: 'Gemini 4 Hydrogen (Low)', efforts: ['low', 'medium', 'high', 'xhigh'] },
      { id: 'gemini-pro-orchestrator-neon', name: 'Orchestrator (Neon)', efforts: ['low', 'medium', 'high', 'xhigh', 'max'] },
      { id: 'gemini-pro-orchestrator', name: 'Orchestrator (Carbon)', efforts: ['low', 'medium', 'high', 'xhigh', 'max'] },
      { id: 'gemini-pro-orchestrator-argon', name: 'Orchestrator (Argon)', efforts: ['low', 'medium', 'high', 'xhigh', 'max'] },
      { id: 'claude-opus-5-5-low', name: 'Claude Opus 5.5 (Low)', efforts: ['low', 'medium', 'high'] },
      { id: 'claude-opus-5-5-medium', name: 'Claude Opus 5.5 (Medium)', efforts: ['low', 'medium', 'high'] },
      { id: 'claude-opus-5-5-high', name: 'Claude Opus 5.5 (High)', efforts: ['low', 'medium', 'high'] },
      { id: 'claude-sonnet-5-5-low', name: 'Claude Sonnet 5.5 (Low)', efforts: ['low', 'medium', 'high'] },
      { id: 'claude-sonnet-5-5-medium', name: 'Claude Sonnet 5.5 (Medium)', efforts: ['low', 'medium', 'high'] },
      { id: 'claude-sonnet-5-5-high', name: 'Claude Sonnet 5.5 (High)', efforts: ['low', 'medium', 'high'] },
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

test('generic parsing, deduplication, and variant resolution for Antigravity models', () => {
  const agy = PROVIDERS[2]
  const choices = modelChoicesOf(agy)
  assert.deepEqual(
    choices.map((m) => [m.id, m.name]),
    [
      ['gemini-4-neon', 'Gemini 4 Neon'],
      ['gemini-4-carbon', 'Gemini 4 Carbon'],
      ['gemini-4-hydrogen', 'Gemini 4 Hydrogen'],
      ['gemini-pro-orchestrator-neon', 'Orchestrator (Neon)'],
      ['gemini-pro-orchestrator', 'Orchestrator (Carbon)'],
      ['gemini-pro-orchestrator-argon', 'Orchestrator (Argon)'],
      ['claude-opus-5-5', 'Claude Opus 5.5'],
      ['claude-sonnet-5-5', 'Claude Sonnet 5.5'],
    ],
  )
  assert.deepEqual(effortsOf(agy, 'gemini-4-neon-high').map((e) => e.id), ['low', 'medium', 'high', 'xhigh'])
  assert.deepEqual(effortsOf(agy, 'gemini-4-neon').map((e) => e.id), ['low', 'medium', 'high', 'xhigh'])
  assert.deepEqual(effortsOf(agy, 'gemini-4-carbon-medium').map((e) => e.id), ['low', 'medium', 'high'])
  assert.deepEqual(effortsOf(agy, 'claude-opus-5-5-low').map((e) => e.id), ['low', 'medium', 'high'])
  assert.deepEqual(effortsOf(agy, 'gemini-pro-orchestrator-neon').map((e) => e.id), ['low', 'medium', 'high', 'xhigh', 'max'])

  // Works even on an older broker catalog that still sends efforts: [] on variant entries
  const legacyAgy = {
    ...agy,
    models: agy.models.map((m) => ({ id: m.id, name: m.name, efforts: /-(low|medium|high|xhigh)$/.test(m.id) ? [] : agy.efforts })),
  }
  assert.deepEqual(effortsOf(legacyAgy, 'gemini-4-neon-high').map((e) => e.id), ['low', 'medium', 'high', 'xhigh'])

  // Parsing (Extra High) and future unknown level-suffixed models generically
  assert.deepEqual(parseModelEffort('gemini-5-quartz-xhigh', 'Gemini 5 Quartz (Extra High)'), {
    baseId: 'gemini-5-quartz', baseName: 'Gemini 5 Quartz', level: 'xhigh', encoded: true,
  })
  assert.deepEqual(parseModelEffort('gemini-pro-orchestrator-neon', 'Orchestrator (Neon)'), {
    baseId: 'gemini-pro-orchestrator-neon', baseName: 'Orchestrator (Neon)', level: null, encoded: false,
  })

  // Resolving (base, effort) <-> concrete variant ID, including graceful fallback when switching level sets
  assert.equal(baseModelId(agy, 'gemini-4-neon-xhigh'), 'gemini-4-neon')
  assert.equal(baseModelId(agy, 'gemini-pro-orchestrator-neon'), 'gemini-pro-orchestrator-neon')
  assert.equal(resolveVariantModel(agy, 'gemini-4-neon', 'xhigh'), 'gemini-4-neon-xhigh')
  assert.equal(resolveVariantModel(agy, 'gemini-4-carbon', 'xhigh'), 'gemini-4-carbon-high')
  assert.equal(resolveVariantModel(agy, 'gemini-4-carbon', 'low'), 'gemini-4-carbon-low')
  assert.equal(resolveVariantModel(agy, 'gemini-4-neon', 'max'), 'gemini-4-neon-xhigh')
  assert.equal(resolveVariantModel(agy, 'gemini-4-neon', null), 'gemini-4-neon-high')
  assert.equal(resolveVariantModel(agy, 'gemini-pro-orchestrator-neon', 'xhigh'), 'gemini-pro-orchestrator-neon')

  // Non-Antigravity providers stay untouched
  assert.deepEqual(modelChoicesOf(PROVIDERS[0]).map((m) => m.id), ['opus', 'fable'])
  assert.deepEqual(modelChoicesOf(PROVIDERS[1]).map((m) => m.id), ['gpt-6-luna', 'gpt-6.1-sol'])
  assert.deepEqual(effortsOf(PROVIDERS[3], 'fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash'), [])
})

test('composerModel formats Gemini base model and thinking level separately just like Claude and ChatGPT', () => {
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
  // Gemini 4 Neon: shows base model and thinking level separately (both from variant ID and thread override)
  assert.deepEqual(
    composerModel({ persona: 'cleo', engine: 'antigravity', model: 'gemini-4-neon-high', effort: null, default_effort: null }, [], PROVIDERS),
    { name: 'Gemini 4 Neon · high', title: null, effort: 'high' },
  )
  assert.deepEqual(
    composerModel({ persona: 'cleo', engine: 'antigravity', model: null, default_model: 'gemini-4-neon-high', effort: null, default_effort: null }, [], PROVIDERS),
    { name: 'Gemini 4 Neon · high', title: null, effort: 'high' },
  )
  assert.deepEqual(
    composerModel({ persona: 'cleo', engine: 'antigravity', model: null, default_model: 'gemini-4-neon-high', effort: 'xhigh', default_effort: null }, [], PROVIDERS),
    { name: 'Gemini 4 Neon · xhigh', title: null, effort: 'xhigh' },
  )
  // Gemini Orchestrator supports separate efforts
  assert.deepEqual(
    composerModel({ persona: 'orch', engine: 'antigravity', model: 'gemini-pro-orchestrator-neon', effort: 'xhigh' }, [], PROVIDERS),
    { name: 'Orchestrator (Neon) · xhigh', title: null, effort: 'xhigh' },
  )
  assert.deepEqual(
    composerModel({ persona: 'orch', engine: 'antigravity', model: 'gemini-pro-orchestrator-neon', effort: null }, [], PROVIDERS),
    { name: 'Orchestrator (Neon)', title: null },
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

test('Providers & models and Thread details deduplicate Gemini models, show separate Thinking, and handle switches cleanly', async () => {
  const members = [
    { persona: 'sprout', engine: 'claude-code', engine_override: null, model: 'opus', effort: null, default_model: 'opus', default_effort: 'high' },
    { persona: 'cleo', engine: 'antigravity', engine_override: 'antigravity', model: null, effort: null, default_model: 'gemini-4-neon-high', default_effort: null },
    { persona: 'orch', engine: 'antigravity', engine_override: 'antigravity', model: 'gemini-pro-orchestrator-neon', effort: 'max', default_model: null, default_effort: null },
    { persona: 'nova', engine: 'opencode', engine_override: 'opencode', model: null, effort: null, default_model: null, default_effort: null },
  ]
  for (const mode of [{ configuration: true }, { manage: true }]) {
    const f = setupThread({ members, ...mode })
    const tree = f.view()
    const sproutThinking = f.control(tree, 'Thinking for Sprout')
    assert.ok(sproutThinking, 'Claude member shows Thinking control')
    assert.equal(text(sproutThinking), 'Thinking · high')

    // Cleo on Antigravity (profile: gemini-4-neon-high, no overrides):
    // Model shows Agent’s default; Thinking sits beside it showing Thinking · high
    assert.equal(text(f.control(tree, 'Model for Cleo')), 'Agent’s default')
    const cleoThinking = f.control(tree, 'Thinking for Cleo')
    assert.ok(cleoThinking, 'Gemini 4 Neon shows separate Thinking control')
    assert.equal(text(cleoThinking), 'Thinking · high')

    const orchThinking = f.control(tree, 'Thinking for Orch')
    assert.ok(orchThinking, 'Gemini Orchestrator shows Thinking control')
    assert.equal(text(orchThinking), 'Thinking · max')
    assert.equal(f.control(tree, 'Thinking for Nova'), undefined, 'OpenCode default model with efforts:[] still hides Thinking')

    // Open Cleo's Model listbox: each base model appears once, no (Low)/(Medium)/(High) duplicates
    f.control(f.view(), 'Model for Cleo').fire('click')
    const cleoModelBox = find(f.view(), 'tt-configuration-options')
    const cleoModelLabels = all(cleoModelBox, 'setrow').map((n) => text(n))
    assert.deepEqual(cleoModelLabels, [
      'Agent’s default',
      'Gemini 4 Neon',
      'Gemini 4 Carbon',
      'Gemini 4 Hydrogen',
      'Orchestrator (Neon)',
      'Orchestrator (Carbon)',
      'Orchestrator (Argon)',
      'Claude Opus 5.5',
      'Claude Sonnet 5.5',
    ])

    // Open Cleo's Thinking listbox: Agent’s default · high + exact sorted levels for Neon
    f.control(f.view(), 'Thinking for Cleo').fire('click')
    const cleoEffBox = find(f.view(), 'tt-configuration-options')
    assert.deepEqual(
      all(cleoEffBox, 'setrow').map((n) => [n.getAttribute('data-value'), text(n)]),
      [['', 'Agent’s default · high'], ['low', 'low'], ['medium', 'medium'], ['high', 'high'], ['xhigh', 'xhigh']],
    )

    // Change ONLY Thinking on Cleo to xhigh -> sends effort only (model stays Agent’s default)
    all(cleoEffBox, 'setrow').find((n) => n.getAttribute('data-value') === 'xhigh').fire('click')
    await f.threads.st.open.patchTail
    assert.deepEqual(f.calls.at(-1).body, { effort: { cleo: 'xhigh' } })
    assert.equal(text(f.control(f.view(), 'Model for Cleo')), 'Agent’s default')
    assert.equal(text(f.control(f.view(), 'Thinking for Cleo')), 'Thinking · xhigh')

    // Switch Cleo's Model to Gemini 4 Carbon (only low/medium/high) while at xhigh ->
    // gracefully selects gemini-4-carbon-high and clears incompatible xhigh effort
    f.control(f.view(), 'Model for Cleo').fire('click')
    all(find(f.view(), 'tt-configuration-options'), 'setrow')
      .find((n) => n.getAttribute('data-value') === 'gemini-4-carbon').fire('click')
    await f.threads.st.open.patchTail
    assert.deepEqual(f.calls.at(-1).body, {
      model: { cleo: 'gemini-4-carbon-high' },
      effort: { cleo: null },
    })
    assert.equal(text(f.control(f.view(), 'Model for Cleo')), 'Gemini 4 Carbon')
    assert.equal(text(f.control(f.view(), 'Thinking for Cleo')), 'Thinking · high')

    // Carbon's Thinking picker offers exact levels low/medium/high (no xhigh)
    f.control(f.view(), 'Thinking for Cleo').fire('click')
    assert.deepEqual(
      all(find(f.view(), 'tt-configuration-options'), 'setrow').map((n) => n.getAttribute('data-value')),
      ['', 'low', 'medium', 'high'],
    )

    // Reset Cleo's Model back to Agent’s default
    f.control(f.view(), 'Model for Cleo').fire('click')
    all(find(f.view(), 'tt-configuration-options'), 'setrow')
      .find((n) => n.getAttribute('data-value') === '').fire('click')
    await f.threads.st.open.patchTail
    assert.deepEqual(f.calls.at(-1).body, { model: { cleo: null } })

    // Switching Orch from Orchestrator (at max) to Gemini 4 Neon adapts to gemini-4-neon-xhigh and clears max
    f.control(f.view(), 'Model for Orch').fire('click')
    all(find(f.view(), 'tt-configuration-options'), 'setrow')
      .find((n) => n.getAttribute('data-value') === 'gemini-4-neon').fire('click')
    await f.threads.st.open.patchTail
    assert.deepEqual(f.calls.at(-1).body, {
      model: { orch: 'gemini-4-neon-xhigh' },
      effort: { orch: null },
    })
    assert.equal(text(f.control(f.view(), 'Thinking for Orch')), 'Thinking · xhigh')

    // Claude Sprout Thinking still works identically
    f.control(f.view(), 'Thinking for Sprout').fire('click')
    all(find(f.view(), 'tt-configuration-options'), 'setrow')
      .find((n) => n.getAttribute('data-value') === 'max').fire('click')
    await f.threads.st.open.patchTail
    assert.deepEqual(f.calls.at(-1).body, { effort: { sprout: 'max' } })
    assert.equal(text(f.control(f.view(), 'Thinking for Sprout')), 'Thinking · max')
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

test('response timestamp details separate Gemini model name and Thinking level for both new and historical replies', () => {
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
      // Historical Gemini reply: model carries -high, no separate effort field
      id: 'm4', author: 'cleo', kind: 'message', engine: 'antigravity', model: 'gemini-4-neon-high', at,
      text: 'Historical Gemini 4 Neon reply without effort field.', did: [],
      steps: [
        { type: 'text', text: 'Historical Gemini 4 Neon reply without effort field.', message: { model: 'gemini-4-neon-high' } },
        { type: 'end', event: { type: 'result', usage: { input_tokens: 500, output_tokens: 90 }, duration_ms: 600, is_error: false } },
      ],
    },
    {
      // New Gemini reply: both concrete variant model and recorded effort
      id: 'm4b', author: 'cleo', kind: 'message', engine: 'antigravity', model: 'gemini-4-neon-xhigh', effort: 'xhigh', at,
      text: 'New Gemini 4 Neon reply with effort field.', did: [],
      steps: [
        { type: 'text', text: 'New Gemini 4 Neon reply with effort field.', message: { model: 'gemini-4-neon-xhigh' } },
        { type: 'end', event: { type: 'result', usage: { input_tokens: 600, output_tokens: 110 }, duration_ms: 700, is_error: false } },
      ],
    },
    {
      // Step-less historical Gemini reply
      id: 'm4c', author: 'cleo', kind: 'message', engine: 'antigravity', model: 'gemini-4-carbon-low', at,
      text: 'Step-less Gemini Carbon reply.', did: [],
    },
    {
      id: 'm5', author: 'sprout', kind: 'message', engine: 'claude-code', at,
      text: 'Oldest reply with no model, no effort, no steps.', did: [],
    },
  ]
  const f = setupThread({
    members: [
      { persona: 'cleo', engine: 'antigravity', model: null, effort: null, default_model: 'gemini-4-neon-high', default_effort: null },
      { persona: 'sprout', engine: 'claude-code', model: 'opus', effort: 'high', default_model: 'opus', default_effort: null },
    ],
    messages,
  })
  const msgNode = (id) => all(f.view(), 'tt-message').find((n) => n.getAttribute('data-message-id') === id)
  f.view()
  // Composer pill for default member Cleo shows Gemini 4 Neon · high
  assert.equal(text(f.composer().modelControl), 'Gemini 4 Neon · high')
  // Byline keeps clean base model name without (High)
  assert.equal(replyChip(messages[3], PROVIDERS).model, 'Gemini 4 Neon')

  // m1: Claude with steps + effort
  find(msgNode('m1'), 'tt-time-button').fire('click')
  assert.match(text(find(msgNode('m1'), 'tt-turn-facts')), /Opus 5\.5 · Thinking: high · 900 in \/ 210 out · 1\.2s · \$0\.0150 total/)

  // m2: Codex step-less
  find(msgNode('m2'), 'tt-time-button').fire('click')
  assert.equal(text(find(msgNode('m2'), 'tt-turn-facts')), 'ChatGPT · GPT-6-Luna · Thinking: xhigh')

  // m3: older Claude reply without effort
  find(msgNode('m3'), 'tt-time-button').fire('click')
  const facts3 = text(find(msgNode('m3'), 'tt-turn-facts'))
  assert.doesNotMatch(facts3, /Thinking|unknown/i)
  assert.match(facts3, /Fable 5\.1 · 400 in \/ 80 out · 0\.8s/)

  // m4: historical Gemini reply (no effort field) -> Gemini 4 Neon · Thinking: high (no (High)!)
  find(msgNode('m4'), 'tt-time-button').fire('click')
  const facts4 = text(find(msgNode('m4'), 'tt-turn-facts'))
  assert.equal(facts4, 'Gemini 4 Neon · Thinking: high · 500 in / 90 out · 0.6s')
  assert.doesNotMatch(facts4, /\(High\)/)

  // m4b: new Gemini reply (both variant ID and effort) -> Gemini 4 Neon · Thinking: xhigh (no duplication!)
  find(msgNode('m4b'), 'tt-time-button').fire('click')
  const facts4b = text(find(msgNode('m4b'), 'tt-turn-facts'))
  assert.equal(facts4b, 'Gemini 4 Neon · Thinking: xhigh · 600 in / 110 out · 0.7s')
  assert.doesNotMatch(facts4b, /\(Extra High\)|\(XHigh\)/)

  // m4c: step-less Gemini reply -> Gemini 4 Carbon · Thinking: low
  find(msgNode('m4c'), 'tt-time-button').fire('click')
  assert.equal(text(find(msgNode('m4c'), 'tt-turn-facts')), 'Gemini 4 Carbon · Thinking: low')

  // m5: oldest reply without model/effort/steps
  assert.equal(find(msgNode('m5'), 'tt-time-button'), null)
  assert.ok(find(msgNode('m5'), 'tt-message-time'))

  // splitTurnModelAndEffort also works when provider catalog is missing (e.g. disconnected)
  assert.deepEqual(splitTurnModelAndEffort(null, 'gemini-4-neon-high', null), { modelName: 'Gemini 4 Neon', effort: 'high' })
  assert.deepEqual(splitTurnModelAndEffort(PROVIDERS[2], 'claude-opus-5-5-medium', null), { modelName: 'Claude Opus 5.5', effort: 'medium' })
  assert.deepEqual(splitTurnModelAndEffort(PROVIDERS[3], 'fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash', 'high'), {
    modelName: 'DeepSeek V4.1 Flash', effort: null,
  })
  const segs = fullStepSegments(messages[0].steps, 'claude-opus-5-5', 'max')
  assert.equal(segs.find((s) => s.item?.kind === 'result').item.effort, 'max')
  f.threads.pause()
})

test('Settings > Agents (agent profile, engineer + tiers, reviewer) separate Gemini model and thinking', async () => {
  installDom()
  const patches = []
  const agentState = {
    agent: { id: 'cleo', name: 'Cleo' },
    identity: { id: 'cleo', display: 'Cleo', face: null, archived: null },
    defaults: {
      provider: 'antigravity', model: 'gemini-4-neon-high', effort: null,
      effective: { provider: 'antigravity', model: 'gemini-4-neon-high', effort: null },
      not_honoured: [],
    },
    status: {},
    files: { workspace: {}, soul: { exists: false }, memory: {}, skills: { count: 0 } },
    schedule: [],
    plugins: [],
  }
  const engineerState = {
    engineers: [{
      project: 'Loam', platform: true,
      own: { provider: 'antigravity', model: 'gemini-4-neon-high', effort: null, tiers: { quick: 'gemini-4-neon-low', standard: 'gemini-4-neon-high', hard: 'gemini-4-neon-xhigh' } },
      effective: {
        provider: 'antigravity', model: 'gemini-4-neon-high', effort: null, source: 'own',
        tiers: {
          quick: { model: 'gemini-4-neon-low', from: 'tier' },
          standard: { model: 'gemini-4-neon-high', from: 'tier' },
          hard: { model: 'gemini-4-neon-xhigh', from: 'tier' },
        },
      },
      providers: ['claude-code', 'codex', 'antigravity', 'opencode'],
      instructions: {},
    }],
    default: { own: null, effective: { provider: 'antigravity', model: 'gemini-4-hydrogen-high', effort: null, source: 'automatic', tiers: {} }, providers: ['claude-code', 'codex', 'antigravity', 'opencode'] },
    applies: 'From the next job.',
  }
  const reviewerState = {
    id: 'reviewer', name: 'Nightly reviewer', on: true,
    schedule: 'daily at 04:20 PT', plain: 'Every day at 4:20 AM',
    provider: 'antigravity', providers: ['claude-code', 'codex', 'antigravity', 'opencode'],
    automatic: { provider: 'antigravity', reason: null, fallback: false },
    model: 'gemini-4-neon-high', effort: null,
    effective: { provider: 'antigravity', model: 'gemini-4-neon-high', effort: null },
    instructions: { exists: false },
  }
  const api = async (method, route, body) => {
    if (method === 'GET' && route === '/agents/cleo') return structuredClone(agentState)
    if (method === 'GET' && route === '/engineers/Loam') return structuredClone({ ...engineerState.engineers[0], applies: engineerState.applies })
    if (method === 'GET' && route === '/system/reviewer') return structuredClone(reviewerState)
    if (method === 'PATCH') {
      patches.push({ route, body })
      if (route === '/agents/cleo') {
        if ('model' in body) { agentState.defaults.model = body.model; agentState.defaults.effective.model = body.model }
        if ('effort' in body) { agentState.defaults.effort = body.effort; agentState.defaults.effective.effort = body.effort }
        return structuredClone(agentState)
      }
      if (route === '/engineers/Loam') {
        const row = engineerState.engineers[0]
        if ('model' in body) { row.own.model = body.model; row.effective.model = body.model }
        if (body.tiers) {
          for (const [t, v] of Object.entries(body.tiers)) {
            row.own.tiers[t] = v
            row.effective.tiers[t] = v ? { model: v, from: 'tier' } : { model: row.effective.model, from: 'model' }
          }
        }
        return structuredClone(engineerState)
      }
      if (route === '/system/reviewer') {
        if ('model' in body) { reviewerState.model = body.model; reviewerState.effective.model = body.model }
        return structuredClone(reviewerState)
      }
    }
    throw new Error(`unexpected ${method} ${route}`)
  }
  const profiles = createProfiles({ api, redraw() {} })
  const ui = mountProfile({
    profiles,
    profileActivity: { view: () => null },
    state: { providers: PROVIDERS, agents: [{ id: 'cleo', name: 'Cleo' }] },
    threads: { st: { threads: [] }, row: () => null, create() {} },
    settingsHead: () => null,
    schedule() {},
    goFiles() {},
    registry: { entries: () => [] },
  })
  const selects = (nodes) => {
    const out = []
    const walk = (n) => {
      if (!n || typeof n !== 'object') return
      if (Array.isArray(n)) { n.forEach(walk); return }
      if (n.tag === 'select') out.push(n)
      for (const c of n.childNodes ?? []) walk(c)
    }
    walk(nodes)
    return out
  }
  const selectBy = (nodes, label) => selects(nodes).find((s) => s.getAttribute('aria-label') === label)
  const optValues = (sel) => (sel.childNodes ?? []).map((o) => [o.getAttribute('value'), text(o)])

  // 1. Agent profile (Settings tab)
  await profiles.load('agent', 'cleo', { tab: 'Settings' })
  let nodes = ui.body('cleo')
  const modelSel = selectBy(nodes, 'Model')
  const thinkSel = selectBy(nodes, 'Thinking')
  assert.ok(modelSel && thinkSel)
  assert.deepEqual(optValues(modelSel), [
    ['', 'Default'],
    ['gemini-4-neon', 'Gemini 4 Neon'],
    ['gemini-4-carbon', 'Gemini 4 Carbon'],
    ['gemini-4-hydrogen', 'Gemini 4 Hydrogen'],
    ['gemini-pro-orchestrator-neon', 'Orchestrator (Neon)'],
    ['gemini-pro-orchestrator', 'Orchestrator (Carbon)'],
    ['gemini-pro-orchestrator-argon', 'Orchestrator (Argon)'],
    ['claude-opus-5-5', 'Claude Opus 5.5'],
    ['claude-sonnet-5-5', 'Claude Sonnet 5.5'],
  ])
  assert.deepEqual(optValues(thinkSel), [['low', 'low'], ['medium', 'medium'], ['high', 'high'], ['xhigh', 'xhigh']])

  // Change Thinking -> xhigh saves concrete variant gemini-4-neon-xhigh
  thinkSel.fire('change', { target: { value: 'xhigh' } })
  await new Promise((r) => setTimeout(r, 0))
  assert.deepEqual(patches.at(-1), { route: '/agents/cleo', body: { model: 'gemini-4-neon-xhigh' } })

  // Switch Model from Neon (at xhigh) -> Carbon adapts cleanly to gemini-4-carbon-high
  nodes = ui.body('cleo')
  selectBy(nodes, 'Model').fire('change', { target: { value: 'gemini-4-carbon' } })
  await new Promise((r) => setTimeout(r, 0))
  assert.deepEqual(patches.at(-1), { route: '/agents/cleo', body: { model: 'gemini-4-carbon-high' } })
  assert.deepEqual(optValues(selectBy(ui.body('cleo'), 'Thinking')), [['low', 'low'], ['medium', 'medium'], ['high', 'high']])

  // 2. Engineer with tiers (Loam)
  await profiles.load('engineer', 'Loam')
  nodes = ui.settingsDetail()
  assert.ok(selectBy(nodes, 'Model') && selectBy(nodes, 'Thinking'))
  assert.ok(selectBy(nodes, 'Quick') && selectBy(nodes, 'Quick thinking'))
  assert.ok(selectBy(nodes, 'Hard') && selectBy(nodes, 'Hard thinking'))
  // Change Quick thinking from low -> medium saves concrete variant into tiers.quick
  selectBy(nodes, 'Quick thinking').fire('change', { target: { value: 'medium' } })
  await new Promise((r) => setTimeout(r, 0))
  assert.deepEqual(patches.at(-1), { route: '/engineers/Loam', body: { tiers: { quick: 'gemini-4-neon-medium' } } })
  // Switch Hard model (currently Neon xhigh) -> Carbon adapts cleanly to gemini-4-carbon-high
  selectBy(ui.settingsDetail(), 'Hard').fire('change', { target: { value: 'gemini-4-carbon' } })
  await new Promise((r) => setTimeout(r, 0))
  assert.deepEqual(patches.at(-1), { route: '/engineers/Loam', body: { tiers: { hard: 'gemini-4-carbon-high' } } })

  // 3. Nightly reviewer
  await profiles.load('reviewer', 'reviewer')
  nodes = ui.settingsDetail()
  assert.ok(selectBy(nodes, 'Model') && selectBy(nodes, 'Thinking'))
  selectBy(nodes, 'Thinking').fire('change', { target: { value: 'low' } })
  await new Promise((r) => setTimeout(r, 0))
  assert.deepEqual(patches.at(-1), { route: '/system/reviewer', body: { model: 'gemini-4-neon-low' } })
})
