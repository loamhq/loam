import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { modelLabel, modelTooltip, listedModelName } from '../public/providers.js'
import { replyChip } from '../public/thread-experience.js'
const { providers } = JSON.parse(await readFile(new URL('./fixtures/threads/provider-alias-catalog.json', import.meta.url)))
const claude = providers.find((p) => p.id === 'claude-code'), codex = providers.find((p) => p.id === 'codex')

test('concrete Claude IDs resolve through alias-only catalogs using the recorded version', () => {
  for (const [id, name] of [
    ['claude-fable-5-1', 'Fable 5.1'], ['claude-opus-5-5', 'Opus 5.5'],
    ['claude-sonnet-4-5-20250929', 'Sonnet 4.5'], ['claude-haiku-4-20251001', 'Haiku 4'],
    ['claude-fable-5.1', 'Fable 5.1'],
  ]) {
    assert.equal(listedModelName(claude, id), null, 'the exact-only lookup misses the concrete record')
    assert.equal(modelLabel(claude, id).name, name)
    assert.equal(replyChip({ engine: claude.id, model: id }, providers).model, name, 'the chip uses the same resolver')
    assert.ok(modelTooltip(claude, id).includes(id), 'the complete ID is retained')
  }
  const newer = { ...claude, models: [{ id: 'fable', name: 'Claude Fable 9.9 Latest' }] }
  assert.deepEqual(modelLabel(newer, 'claude-fable-5-1'), { name: 'Fable 5.1', fullName: 'Claude Fable 5.1' })
  const strings = { ...claude, models: ['fable', 'opus'] }
  assert.equal(modelLabel(strings, 'claude-fable-5-1').name, 'Fable 5.1')
  assert.equal(modelLabel(strings, 'fable').name, 'Fable')
  assert.equal(modelLabel({ ...claude, models: [{ id: 'fable', name: 'Claude Fable' }] }, 'fable').name, 'Fable')
})
test('an exact catalog name takes precedence over derivation, even when disconnected', () => {
  const provider = { ...claude, connected: false, models: [...claude.models, { id: 'claude-fable-5-1', name: 'Claude Story 5.1 Preview' }] }
  assert.deepEqual(modelLabel(provider, 'claude-fable-5-1'), { name: 'Story 5.1', fullName: 'Claude Story 5.1 Preview' })
  assert.equal(modelLabel({ ...claude, models: [{ id: 'fable', name: 'Tale' }] }, 'claude-fable-5-1').name, 'Tale 5.1', 'alias display names are not hard-coded')
})
test('OpenAI/Codex preserves exact catalog names and has a short numeric GPT fallback', () => {
  assert.equal(modelLabel(codex, 'gpt-6.1-sol').name, 'GPT-6.1-Sol')
  assert.equal(modelLabel({ ...codex, models: [{ id: 'gpt-6.1-sol', name: 'Sol for coding' }] }, 'gpt-6.1-sol').name, 'Sol for coding')
  for (const provider of [undefined, { ...codex, models: [] }]) {
    assert.equal(modelLabel(provider, 'gpt-6.1-sol').name, 'GPT-6.1')
    assert.equal(modelLabel(provider, 'gpt-6.1-sol-20261110').name, 'GPT-6.1')
    assert.equal(modelLabel(provider, 'gpt-6-sol').name, 'GPT-6')
  }
  assert.equal(modelLabel({ id: 'openai', models: [{ id: 'sol', name: 'GPT-6.1-Sol' }] }, 'sol').name, 'GPT-6.1-Sol')
})
test('missing catalogs still give conventional IDs a readable name without guessing unknown formats', () => {
  assert.equal(modelLabel(undefined, 'claude-opus-5-5').name, 'Opus 5.5')
  assert.equal(modelLabel(undefined, 'claude-future-family-6-2').name, 'Future Family 6.2')
  assert.deepEqual(modelLabel(undefined, 'vendor-opaque-id'), { name: 'vendor-opaque-id', fullName: 'vendor-opaque-id' })
  assert.equal(modelTooltip(undefined, 'vendor-opaque-id'), 'vendor-opaque-id')
  for (const id of [undefined, null, '', 42]) {
    assert.deepEqual(modelLabel(claude, id), { name: null, fullName: null })
    assert.equal(modelTooltip(claude, id), '')
  }
})
test('short display names never collapse different recorded model identities or mutate a preference', () => {
  const first = { engine: 'codex', model: 'gpt-6.1-sol' }, second = { engine: 'codex', model: 'gpt-6.1-terra' }
  assert.equal(replyChip(first).model, replyChip(second).model)
  assert.notEqual(modelTooltip(undefined, first.model), modelTooltip(undefined, second.model))
  assert.deepEqual(first, { engine: 'codex', model: 'gpt-6.1-sol' })
})

test('Antigravity Gemini models keep their model type and drop only trailing effort qualifiers', () => {
  const antigravity = {
    id: 'antigravity',
    name: 'Antigravity',
    connected: true,
    models: [
      { id: 'gemini-4-neon-high', name: 'Gemini 4 Neon (High)' },
      { id: 'gemini-4-neon-xhigh', name: 'Gemini 4 Neon (XHigh)' },
      { id: 'gemini-4-neon-medium', name: 'Gemini 4 Neon (Medium)' },
      { id: 'gemini-4-neon-low', name: 'Gemini 4 Neon (Low)' },
      { id: 'gemini-4-carbon-high', name: 'Gemini 4 Carbon (High)' },
      { id: 'gemini-4-argon-high', name: 'Gemini 4 Argon (High)' },
      { id: 'gemini-4-hydrogen-high', name: 'Gemini 4 Hydrogen (High)' },
      { id: 'gemini-3.8-flash-high', name: 'Gemini 3.8 Flash (High)' },
      { id: 'orchestrator-neon', name: 'Orchestrator (Neon)' },
      { id: 'orchestrator-carbon', name: 'Orchestrator (Carbon)' },
      { id: 'orchestrator-argon', name: 'Orchestrator (Argon)' },
      { id: 'claude-opus-5-5-high', name: 'Claude Opus 5.5 (High)' },
      { id: 'claude-sonnet-5-5-medium', name: 'Claude Sonnet 5.5 (Medium)' },
      { id: 'gpt-oss-120b-medium', name: 'GPT-OSS 120B (Medium)' },
    ],
  }
  for (const [id, name, fullName] of [
    ['gemini-4-neon-high', 'Gemini 4 Neon', 'Gemini 4 Neon (High)'],
    ['gemini-4-neon-xhigh', 'Gemini 4 Neon', 'Gemini 4 Neon (XHigh)'],
    ['gemini-4-neon-medium', 'Gemini 4 Neon', 'Gemini 4 Neon (Medium)'],
    ['gemini-4-neon-low', 'Gemini 4 Neon', 'Gemini 4 Neon (Low)'],
    ['gemini-4-carbon-high', 'Gemini 4 Carbon', 'Gemini 4 Carbon (High)'],
    ['gemini-4-argon-high', 'Gemini 4 Argon', 'Gemini 4 Argon (High)'],
    ['gemini-4-hydrogen-high', 'Gemini 4 Hydrogen', 'Gemini 4 Hydrogen (High)'],
    ['gemini-3.8-flash-high', 'Gemini 3.8 Flash', 'Gemini 3.8 Flash (High)'],
    ['orchestrator-neon', 'Orchestrator (Neon)', 'Orchestrator (Neon)'],
    ['orchestrator-carbon', 'Orchestrator (Carbon)', 'Orchestrator (Carbon)'],
    ['orchestrator-argon', 'Orchestrator (Argon)', 'Orchestrator (Argon)'],
    ['claude-opus-5-5-high', 'Opus 5.5', 'Claude Opus 5.5 (High)'],
    ['claude-sonnet-5-5-medium', 'Sonnet 5.5', 'Claude Sonnet 5.5 (Medium)'],
    ['gpt-oss-120b-medium', 'GPT-OSS 120B', 'GPT-OSS 120B (Medium)'],
  ]) {
    assert.deepEqual(modelLabel(antigravity, id), { name, fullName })
    assert.equal(replyChip({ engine: 'antigravity', model: id }, [antigravity]).model, name)
    assert.equal(modelTooltip(antigravity, id), `${fullName} · ${id}`)
  }
})

test('missing-catalog Gemini IDs derive a short label with version and type', () => {
  for (const [id, name] of [
    ['gemini-4-neon-high', 'Gemini 4 Neon'],
    ['gemini-3.8-flash-medium', 'Gemini 3.8 Flash'],
    ['gemini-4-cobalt-xhigh', 'Gemini 4 Cobalt'],
    ['gemini-5-quartz-low', 'Gemini 5 Quartz'],
    ['gemini-4-prism-max', 'Gemini 4 Prism'],
    ['gemini-4-prism-ultra', 'Gemini 4 Prism'],
    ['gemini-4-neon', 'Gemini 4 Neon'],
  ]) {
    assert.deepEqual(modelLabel(undefined, id), { name, fullName: name })
    assert.equal(modelTooltip(undefined, id), `${name} · ${id}`)
  }
})
