import test from 'node:test'
import assert from 'node:assert/strict'
import { messageFiles } from '../public/chat-ui.js'
import { applyThreadEvent } from '../public/thread-record.js'
import { h, morph } from '../public/ui.js'
import { installDom } from './fakedom.js'
import { all } from './browser.js'

test('undelivered image marks only the affected thumbnail with agent name and reason', () => {
  installDom()
  const host = h('div')
  const files = [
    { path: '/vault/98_ATTACHMENTS/loam-ui/2026-12-17/shore.jpg', name: 'shore.jpg', type: 'image/jpeg' },
    {
      path: '/vault/98_ATTACHMENTS/loam-ui/2026-12-17/bird.jpg',
      name: 'bird.jpg',
      type: 'image/jpeg',
      undelivered: [{ persona: 'sprout', reason: 'damaged', at: '2026-12-18T03:00:00Z' }],
    },
  ]
  const names = { sprout: 'Sprout', quill: 'Quill' }
  morph(host, messageFiles(files, 't1:m1', { resolveName: (id) => names[id] ?? id }))

  const tiles = all(host, 'message-image')
  assert.equal(tiles.length, 2)
  assert.ok(!tiles[0].getAttribute('class').includes('tt-unsent'))
  assert.ok(tiles[0].getAttribute('href')?.includes('shore.jpg'))
  assert.equal(all(tiles[0], 'message-image-name')[0].textContent, 'shore.jpg')
  assert.equal(all(tiles[0], 'tt-unsent-mark').length, 0)

  assert.ok(tiles[1].getAttribute('class').includes('tt-unsent'))
  assert.equal(tiles[1].getAttribute('href'), null)
  assert.equal(all(tiles[1], 'tt-unsent-mark')[0].textContent, 'Didn’t reach Sprout')
  assert.equal(all(tiles[1], 'message-image-name')[0].textContent, 'Damaged file')
  assert.equal(all(tiles[1], 'reply-image-missing').length, 0)

  // If the browser also fails to decode the damaged file, it switches to no-preview
  // without showing an overlapping "Image no longer available" box.
  const img = tiles[1].firstChild
  img.__on.error({ target: img })
  assert.ok(tiles[1].getAttribute('class').includes('no-preview'))
  assert.equal(all(tiles[1], 'reply-image-missing').length, 0)
  assert.equal(all(tiles[1], 'tt-unsent-mark')[0].textContent, 'Didn’t reach Sprout')
})

test('undelivered image formats text_only reason and multi-agent names', () => {
  installDom()
  const host = h('div')
  const files = [{
    path: '/vault/98_ATTACHMENTS/loam-ui/2026-12-17/chart.png',
    name: 'chart.png',
    type: 'image/png',
    undelivered: [
      { persona: 'sprout', reason: 'text_only' },
      { persona: 'quill', reason: 'text_only' },
    ],
  }]
  const names = { sprout: 'Sprout', quill: 'Quill' }
  morph(host, messageFiles(files, 't1:m2', { resolveName: (id) => names[id] ?? id }))
  const tile = all(host, 'message-image')[0]
  assert.equal(all(tile, 'tt-unsent-mark')[0].textContent, 'Didn’t reach Sprout and Quill')
  assert.equal(all(tile, 'message-image-name')[0].textContent, 'This model reads text only')
})

test('undelivered image formats unsupported, too_large, and timed_out captions honestly', () => {
  installDom()
  const host = h('div')
  const files = [
    {
      path: '/vault/98_ATTACHMENTS/loam-ui/2026-12-17/sunset.heic',
      name: 'sunset.heic',
      type: 'image/heic',
      undelivered: [{ persona: 'sprout', reason: 'unsupported' }],
    },
    {
      path: '/vault/98_ATTACHMENTS/loam-ui/2026-12-17/pano.png',
      name: 'pano.png',
      type: 'image/png',
      undelivered: [{ persona: 'sprout', reason: 'too_large' }],
    },
    {
      path: '/vault/98_ATTACHMENTS/loam-ui/2026-12-17/slow.png',
      name: 'slow.png',
      type: 'image/png',
      undelivered: [{ persona: 'sprout', reason: 'timed_out' }],
    },
  ]
  const names = { sprout: 'Sprout' }
  morph(host, messageFiles(files, 't1:m3', { resolveName: (id) => names[id] ?? id }))
  const tiles = all(host, 'message-image')
  assert.equal(tiles.length, 3)
  assert.equal(all(tiles[0], 'tt-unsent-mark')[0].textContent, 'Didn’t reach Sprout')
  assert.equal(all(tiles[0], 'message-image-name')[0].textContent, 'This kind of image can’t be sent yet')
  assert.equal(all(tiles[1], 'message-image-name')[0].textContent, 'Too large to send')
  assert.equal(all(tiles[2], 'message-image-name')[0].textContent, 'Took too long to send')
})

test('applyThreadEvent updates message attachments on live attachment.undelivered and thread.snapshot', () => {
  installDom()
  const shorePath = '/vault/98_ATTACHMENTS/loam-ui/2026-12-17/shore.jpg'
  const birdPath = '/vault/98_ATTACHMENTS/loam-ui/2026-12-17/bird.png'
  const open = {
    thread: { id: 't-1', members: [{ persona: 'sprout', engine: 'opencode' }] },
    messages: [{
      id: 'm1',
      author: 'preview-owner',
      at: '2026-12-18T03:00:00Z',
      kind: 'message',
      text: 'Two photos',
      attachments: [
        { path: shorePath, name: 'shore.jpg', type: 'image/jpeg' },
        { path: birdPath, name: 'bird.png', type: 'image/png' },
      ],
    }],
    typing: new Set(),
    permissions: new Map(),
    marks: [],
  }

  const host = h('div')
  const names = { sprout: 'Sprout' }
  morph(host, messageFiles(open.messages[0].attachments, 't-1:m1', { resolveName: (id) => names[id] ?? id }))
  assert.equal(all(host, 'tt-unsent-mark').length, 0)

  // Live SSE event arrives.
  applyThreadEvent(open, {
    type: 'attachment.undelivered',
    thread: 't-1',
    message_id: 'm1',
    path: birdPath,
    persona: 'sprout',
    reason: 'damaged',
    at: '2026-12-18T03:00:01Z',
  })
  morph(host, messageFiles(open.messages[0].attachments, 't-1:m1', { resolveName: (id) => names[id] ?? id }))
  assert.equal(all(host, 'tt-unsent-mark').length, 1)
  assert.equal(all(host, 'tt-unsent-mark')[0].textContent, 'Didn’t reach Sprout')
  assert.equal(all(host, 'message-image-name')[1].textContent, 'Damaged file')
  assert.equal(open.messages[0].attachments[0].undelivered, undefined)

  // Clearing via SSE removes the mark cleanly.
  applyThreadEvent(open, {
    type: 'attachment.undelivered',
    thread: 't-1',
    message_id: 'm1',
    path: birdPath,
    persona: 'sprout',
    reason: null,
  })
  morph(host, messageFiles(open.messages[0].attachments, 't-1:m1', { resolveName: (id) => names[id] ?? id }))
  assert.equal(all(host, 'tt-unsent-mark').length, 0)
  assert.equal(all(host, 'message-image-name')[1].textContent, 'bird.png')

  // thread.snapshot restores persisted undelivered state across reconnects.
  applyThreadEvent(open, {
    type: 'thread.snapshot',
    turns: [],
    marks: [],
    members: open.thread.members,
    undelivered: {
      m1: {
        [birdPath]: [{ persona: 'sprout', reason: 'text_only', at: '2026-12-18T03:00:02Z' }],
      },
    },
  })
  morph(host, messageFiles(open.messages[0].attachments, 't-1:m1', { resolveName: (id) => names[id] ?? id }))
  assert.equal(all(host, 'tt-unsent-mark')[0].textContent, 'Didn’t reach Sprout')
  assert.equal(all(host, 'message-image-name')[1].textContent, 'This model reads text only')
})
