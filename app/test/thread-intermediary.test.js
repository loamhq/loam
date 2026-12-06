import test from 'node:test'
import assert from 'node:assert/strict'
import { applyThreadEvent, messageSegments, saidStepText } from '../public/thread-record.js'

const LONG_1 = 'Reading back through the record before I answer: our October conversation on craft, your pages from this week, and what you’ve actually built and how. A little longer.'
const LONG_2 = 'Still reading: your own principles and leadership notes now, then how you’ve actually shaped Loam’s agents across all four providers. Then I’ll write.'
const open = () => ({ thread: { id: 't1', members: [{ persona: 'iris', working: true }] }, messages: [], typing: new Set(), permissions: new Map() })

test('saidStepText extracts structured kind=said and legacy Said: entries without prefix or truncation', () => {
  assert.equal(saidStepText({ kind: 'said', text: LONG_1, label: LONG_1 }), LONG_1)
  assert.equal(saidStepText({ kind: 'said', label: LONG_2 }), LONG_2)
  assert.equal(saidStepText({ label: `Said: ${LONG_1}` }), LONG_1)
  assert.equal(saidStepText({ label: 'Said:   ' }), null)
  assert.equal(saidStepText({ label: 'Read: /home/notes.md' }), null)
  assert.equal(saidStepText({ label: 'Bash: echo Said: ok' }), null)
  assert.equal(saidStepText(null), null)
})

test('thread.snapshot hydrates full interleaved turn.segments and live turn.draft mid-turn', () => {
  const o = open()
  applyThreadEvent(o, {
    type: 'thread.snapshot',
    turns: [{
      persona: 'iris', engine: 'claude-code', model: 'claude-fable-5-2', started_at: '2026-12-06T03:20:00Z',
      step: 'Read: /w/principles.md', steps: 4,
      segments: [
        { did: [{ label: 'Bash: List workspace files' }, { label: 'Read: /w/landscape.md' }] },
        { text: LONG_1 },
        { did: [{ label: 'Read: /w/principles.md' }] },
      ],
      draft: LONG_2,
    }],
  })
  assert.equal(o.messages.length, 1)
  const segs = messageSegments(o.messages[0])
  assert.deepEqual(segs, [
    { did: [{ label: 'Bash: List workspace files' }, { label: 'Read: /w/landscape.md' }] },
    { text: LONG_1 },
    { did: [{ label: 'Read: /w/principles.md' }] },
    { text: LONG_2 },
  ])
  assert.ok(segs[1].text.endsWith('A little longer.'))
})

test('thread.snapshot splits fallback turn.did (both kind=said and legacy Said:) out of muted tool folds', () => {
  const o = open()
  applyThreadEvent(o, {
    type: 'thread.snapshot',
    turns: [{
      persona: 'iris', started_at: '2026-12-06T03:20:00Z',
      step: 'Read: /w/c.md', steps: 5,
      did: [
        { label: 'Read: /w/a.md' },
        { kind: 'said', text: LONG_1, label: LONG_1 },
        { label: 'Read: /w/b.md' },
        { label: `Said: ${LONG_2}` },
        { label: 'Read: /w/c.md' },
      ],
    }],
  })
  assert.deepEqual(messageSegments(o.messages[0]), [
    { did: [{ label: 'Read: /w/a.md' }] },
    { text: LONG_1 },
    { did: [{ label: 'Read: /w/b.md' }] },
    { text: LONG_2 },
    { did: [{ label: 'Read: /w/c.md' }] },
  ])
})

test('continuing reconnect catches up missed intermediary messages while minimal snapshots keep local draft', () => {
  const o = open()
  const started = '2026-12-06T03:20:00Z'
  applyThreadEvent(o, { type: 'turn.started', persona: 'iris', started_at: started })
  applyThreadEvent(o, { type: 'turn.step', persona: 'iris', label: 'Bash: step 1', steps: 1 })
  applyThreadEvent(o, { type: 'message.delta', persona: 'iris', draft: 'Working locally…' })

  // Liveness-only reconnect snapshot must not wipe local prose or steps.
  applyThreadEvent(o, { type: 'thread.snapshot', turns: [{ persona: 'iris', started_at: started }] })
  assert.deepEqual(messageSegments(o.messages[0]), [
    { did: [{ label: 'Bash: step 1' }] },
    { text: 'Working locally…' },
  ])

  // Authoritative reconnect snapshot with newer segments replaces stale state cleanly.
  applyThreadEvent(o, {
    type: 'thread.snapshot',
    turns: [{
      persona: 'iris', started_at: started, step: 'Read: step 2', steps: 3,
      segments: [
        { did: [{ label: 'Bash: step 1' }] },
        { text: LONG_1 },
        { did: [{ label: 'Read: step 2' }] },
      ],
    }],
  })
  assert.deepEqual(messageSegments(o.messages[0]), [
    { did: [{ label: 'Bash: step 1' }] },
    { text: LONG_1 },
    { did: [{ label: 'Read: step 2' }] },
  ])
  assert.equal(o.messages[0].text, '', 'cleared stale local draft absorbed into segments')
})

test('turn.step with e.said captures non-delta intermediary text without duplicating already-pushed text', () => {
  const o = open()
  applyThreadEvent(o, { type: 'turn.started', persona: 'iris' })
  applyThreadEvent(o, { type: 'turn.step', persona: 'iris', label: 'Read: a.md', steps: 2, said: LONG_1 })
  assert.deepEqual(messageSegments(o.messages[0]), [
    { text: LONG_1 },
    { did: [{ label: 'Read: a.md' }] },
  ])
  // Streamed draft matching e.said also settles once with exact authoritative text.
  applyThreadEvent(o, { type: 'message.delta', persona: 'iris', draft: LONG_2 })
  applyThreadEvent(o, { type: 'turn.step', persona: 'iris', label: 'Read: b.md', steps: 4, said: LONG_2 })
  assert.deepEqual(messageSegments(o.messages[0]), [
    { text: LONG_1 },
    { did: [{ label: 'Read: a.md' }] },
    { text: LONG_2 },
    { did: [{ label: 'Read: b.md' }] },
  ])
})

test('completed messages without segments split both structured kind=said and legacy Said: did entries', () => {
  const modern = {
    id: 'm10', author: 'iris', text: 'Final answer.',
    did: [{ label: 'Read: a.md' }, { kind: 'said', text: LONG_1, label: LONG_1 }, { label: 'Read: b.md' }],
  }
  assert.deepEqual(messageSegments(modern), [
    { did: [{ label: 'Read: a.md' }] },
    { text: LONG_1 },
    { did: [{ label: 'Read: b.md' }] },
    { text: 'Final answer.' },
  ])
  const legacy = {
    id: 'm11', author: 'iris', text: 'Legacy final.',
    did: [{ label: 'Said: Earlier note.' }, { label: 'Read: old.md' }],
  }
  assert.deepEqual(messageSegments(legacy), [
    { text: 'Earlier note.' },
    { did: [{ label: 'Read: old.md' }] },
    { text: 'Legacy final.' },
  ])
})
