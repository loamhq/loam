import test from 'node:test'
import assert from 'node:assert/strict'
import { mentionTokens, splitMentionText } from '../public/mentions.js'
import { mentionedAgents, listeningRecipients } from '../public/thread-identity.js'
import { messageRecipients, groupJoinNotices } from '../public/thread-record.js'
import { createThreads } from '../public/threads.js'
import { installDom } from './fakedom.js'
import { h } from '../public/ui.js'
import { all, text } from './browser.js'

const agents = ['sprout', 'quill', 'scout'].map((id) => ({ id, name: id[0].toUpperCase() + id.slice(1) }))
const thread = {
  id: 'one',
  title: 'Mentions',
  icon: null,
  default: 'sprout',
  members: agents.map((a) => ({ persona: a.id, engine: 'claude-code', model: null })),
}

test('mentionTokens ignores fenced blocks, inline code, blockquotes, and direct quotation marks', () => {
  assert.deepEqual(mentionTokens('Mockup:\n```visual\n<div>@sprout @quill look</div>\n```'), [])
  assert.deepEqual(mentionTokens('```html\n<p>@quill</p>\n```'), [])
  assert.deepEqual(mentionTokens('```\n@quill\n```'), [])
  assert.deepEqual(mentionTokens('~~~\n@quill\n~~~'), [])
  assert.deepEqual(mentionTokens('````md\n```\n@quill\n```\nstill @scout\n````'), [])
  assert.deepEqual(mentionTokens('```visual\n@quill'), [])
  assert.deepEqual(mentionTokens('Use `@quill` to tag her.'), [])
  assert.deepEqual(mentionTokens('Write `` `@quill` `` in markdown.'), [])
  assert.deepEqual(mentionTokens('> @quill have a look'), [])
  assert.deepEqual(mentionTokens('>@quill have a look'), [])
  assert.deepEqual(mentionTokens('> Someone said\n@quill on next line'), [])
  assert.deepEqual(mentionTokens('> [!note] @quill\n> Body @scout'), [])
  assert.deepEqual(mentionTokens('My drawing had "@quill" in it'), [])
  assert.deepEqual(mentionTokens("My drawing had '@quill' in it"), [])
  assert.deepEqual(mentionTokens('My drawing had \u201c@quill\u201d in it'), [])
  assert.deepEqual(mentionTokens('My drawing had \u2018@quill\u2019 in it'), [])
  assert.deepEqual(mentionTokens('She wrote "@quill." and "@scout,"'), [])
  assert.deepEqual(mentionTokens('Did it say "@quill"?'), [])
})

test('mentionTokens keeps plain prose, start-of-line, apostrophes, and mentions around exclusions', () => {
  assert.deepEqual(mentionTokens('Could @quill check this?'), ['quill'])
  assert.deepEqual(mentionTokens('@quill please check'), ['quill'])
  assert.deepEqual(mentionTokens('First line\n@quill second line'), ['quill'])
  assert.deepEqual(mentionTokens("Sprout's note says @quill isn't busy"), ['quill'])
  assert.deepEqual(mentionTokens("@quill's draft is ready"), ['quill'])
  assert.deepEqual(mentionTokens('@sprout look:\n```visual\n@quill\n```\nand @scout'), ['sprout', 'scout'])
  assert.deepEqual(mentionTokens('> @quill quoted\n\n@scout please check'), ['scout'])
  assert.deepEqual(mentionTokens('Use `@quill` when talking to @scout'), ['scout'])
  assert.deepEqual(mentionTokens('My drawing had "@quill" in it, @quill can you check?'), ['quill'])
  assert.deepEqual(mentionTokens('don`t forget @quill'), ['quill'])
})

test('splitMentionText leaves quoted mentions plain and marks active mentions', () => {
  assert.equal(splitMentionText('My drawing had "@quill" in it'), null)
  assert.equal(splitMentionText("It said '@quill' and \u201c@scout\u201d"), null)
  assert.deepEqual(splitMentionText('My drawing had "@quill" in it, @quill look'), [
    { text: 'My drawing had "@quill" in it, ', mention: false },
    { text: '@quill', mention: true },
    { text: ' look', mention: false },
  ])
  assert.deepEqual(splitMentionText('@quill check this'), [
    { text: '@quill', mention: true },
    { text: ' check this', mention: false },
  ])
})

test('composer recipient previews and join grouping share the same exclusions', () => {
  for (const excluded of [
    '```visual\n@quill @all\n```',
    '```html\n@quill\n```',
    '~~~\n@quill\n~~~',
    'Use `@quill` or `@all`',
    '> @quill please look',
    'My drawing had "@quill" in it',
    "My drawing had '@quill' in it",
    'My drawing had \u201c@quill\u201d in it',
    'Don\'t write "@all" here',
  ]) {
    assert.deepEqual(mentionedAgents(excluded, agents), { ids: [], all: false }, excluded)
    assert.deepEqual(listeningRecipients(thread, excluded, false, agents), ['sprout'], excluded)
    assert.deepEqual(messageRecipients(thread, excluded, agents), [thread.members[0]], excluded)
  }
  assert.deepEqual(listeningRecipients(thread, 'Context\n@quill please check', false, agents), ['quill'])
  assert.deepEqual(messageRecipients(thread, 'Context\n@quill please check', agents), [thread.members[1]])

  const messages = [
    { id: 'm1', author: 'you', kind: 'message', text: 'My drawing had "@quill" in it' },
    { id: 'm2', author: 'system', kind: 'system', text: 'You brought in Quill' },
  ]
  assert.equal(groupJoinNotices(messages, agents)[1].joins, undefined)
})

test('rendered thread messages highlight only active mentions, never excluded ones', (t) => {
  installDom()
  globalThis.innerWidth = 1440
  globalThis.innerHeight = 1000
  let value = ''
  const field = {
    get value() { return value },
    set value(next) { value = next },
    selectionStart: 0,
    focus() {},
    setSelectionRange(pos) { this.selectionStart = pos },
  }
  const threads = createThreads({
    redraw() {},
    agents: () => agents,
    rail: () => null,
    nav: () => null,
    api: async () => structuredClone(thread),
    compose: {
      field: () => field,
      render: () => h('div'),
      changed() {},
      dictating: () => false,
      files: () => [],
      dragProps: () => ({}),
    },
  })
  t.after(() => threads.pause())

  const body = [
    'Mockup:',
    '```visual',
    '<div>@sprout @quill have a look</div>',
    '```',
    '```html',
    '<p>@quill</p>',
    '```',
    '~~~',
    '@quill',
    '~~~',
    'Inline `@quill` code.',
    '',
    '> @quill in a blockquote',
    '',
    '> [!note] @quill in a callout',
    '> @scout in a callout body',
    '',
    'My drawing had "@quill" in it, and \'@quill\', and \u201c@quill\u201d, and \u2018@quill\u2019.',
    '',
    'Real prose mention for @quill here.',
    '@scout at start of line.',
  ].join('\n')

  threads.st.threads = [structuredClone(thread)]
  threads.st.open = {
    thread: structuredClone(thread),
    messages: [{ id: 'm1', author: 'sprout', kind: 'message', text: body, at: '2026-12-21T16:34:00Z' }],
    permissions: new Map(),
    typing: new Set(),
    turns: [],
  }

  const tree = threads.view(true)
  const spans = all(tree, 'mention')
  assert.deepEqual(spans.map((n) => text(n)), ['@quill', '@scout'])
  assert.deepEqual(spans.map((n) => n.getAttribute('data-face')), ['Q', 'Sc'])

  // Composer @ picker still opens on plain @ in prose.
  field.value = 'Hey @qu'
  field.selectionStart = field.value.length
  threads.mention()
  assert.deepEqual(threads.st.mention, { query: 'qu', at: 7, start: 4 })
})
