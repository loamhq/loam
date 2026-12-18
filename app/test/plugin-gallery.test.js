import test from 'node:test'
import assert from 'node:assert/strict'
import { installDom } from './fakedom.js'
import { pluginGallery, syncGalleryEdges } from '../public/plugin-gallery.js'

const SHOTS = [
  { src: '/api/marketplace/sample/shot/0', src_dark: '/api/marketplace/sample/shot/0-dark', caption: 'First wide view' },
  { src: '/api/marketplace/sample/shot/1', src_dark: '/api/marketplace/sample/shot/1-dark', caption: 'Second wide view' },
  { src: '/api/marketplace/sample/shot/2', caption: 'Phone view' },
]

test('pluginGallery renders a filmstrip with focusable buttons, captions, dark sources, and prev/next controls', () => {
  installDom()
  const el = pluginGallery({ shots: SHOTS, dark: true, name: 'Sample', key: 'gallery:sample' })
  assert.ok(el)
  assert.equal(el.className, 'plugin-gallery')
  assert.equal(el.getAttribute('aria-label'), 'Sample in use')
  const imgs = el.querySelectorAll('.plugin-shot-img')
  assert.equal(imgs.length, 3)
  assert.equal(imgs[0].getAttribute('src'), '/api/marketplace/sample/shot/0-dark')
  assert.equal(imgs[1].getAttribute('src'), '/api/marketplace/sample/shot/1-dark')
  assert.equal(imgs[2].getAttribute('src'), '/api/marketplace/sample/shot/2')
  const buttons = el.querySelectorAll('.plugin-shot-open')
  assert.equal(buttons.length, 3)
  assert.equal(buttons[0].getAttribute('aria-label'), 'First wide view: see it larger')
  assert.deepEqual([...el.querySelectorAll('.plugin-shot-caption')].map(n => n.textContent), ['First wide view', 'Second wide view', 'Phone view'])
  const prev = el.querySelector('.plugin-gallery-step.prev')
  const next = el.querySelector('.plugin-gallery-step.next')
  assert.ok(prev && next)
  assert.equal(prev.hasAttribute('hidden'), true)
  assert.equal(next.hasAttribute('hidden'), true)
})

test('pluginGallery single-shot mode omits step controls and marks plugin-gallery-one', () => {
  installDom()
  const el = pluginGallery({ shots: [SHOTS[0]], dark: false, name: 'Solo', key: 'gallery:solo' })
  assert.ok(el)
  assert.match(el.className, /\bplugin-gallery-one\b/)
  assert.equal(el.querySelectorAll('.plugin-shot').length, 1)
  assert.equal(el.querySelector('.plugin-gallery-step'), null)
})

test('pluginGallery drops failed shots on error and returns null when none survive', () => {
  installDom()
  const failed = new Set()
  let redraws = 0
  const el = pluginGallery({ shots: SHOTS.slice(0, 2), name: 'Drop', key: 'gallery:drop', failed, redraw: () => { redraws += 1 } })
  const firstImg = el.querySelector('.plugin-shot-img')
  firstImg.fire('error')
  assert.equal(redraws, 1)
  assert.equal(failed.has(SHOTS[0].src), true)

  const afterOne = pluginGallery({ shots: SHOTS.slice(0, 2), name: 'Drop', key: 'gallery:drop', failed, redraw: () => {} })
  assert.match(afterOne.className, /\bplugin-gallery-one\b/)
  assert.equal(afterOne.querySelectorAll('.plugin-shot').length, 1)
  assert.equal(afterOne.querySelector('.plugin-shot-img').getAttribute('src'), SHOTS[1].src)

  failed.add(SHOTS[1].src)
  assert.equal(pluginGallery({ shots: SHOTS.slice(0, 2), name: 'Drop', key: 'gallery:drop', failed }), null)
})

test('syncGalleryEdges shows prev/next only when overflow exists in that direction', () => {
  const doc = installDom()
  const root = doc.createElement('div')
  root.__document = true
  const el = pluginGallery({ shots: SHOTS, name: 'Scroll', key: 'gallery:scroll' })
  root.append(el)
  const row = el.querySelector('.plugin-gallery-row')
  const prev = el.querySelector('.plugin-gallery-step.prev')
  const next = el.querySelector('.plugin-gallery-step.next')

  // All fit: neither button shown
  row.scrollLeft = 0
  row.clientWidth = 1000
  row.scrollWidth = 900
  assert.deepEqual(syncGalleryEdges(el), { prev: false, next: false })
  assert.equal(prev.hidden, true)
  assert.equal(next.hidden, true)
  assert.equal(el.getAttribute('data-edges'), 'none')

  // Overflow at start: next only
  row.scrollWidth = 1800
  assert.deepEqual(syncGalleryEdges(el), { prev: false, next: true })
  assert.equal(prev.hidden, true)
  assert.equal(next.hidden, false)
  assert.equal(el.getAttribute('data-edges'), 'right')

  // Middle: both
  row.scrollLeft = 400
  assert.deepEqual(syncGalleryEdges(el), { prev: true, next: true })
  assert.equal(prev.hidden, false)
  assert.equal(next.hidden, false)
  assert.equal(el.getAttribute('data-edges'), 'both')

  // End: prev only
  row.scrollLeft = 800
  assert.deepEqual(syncGalleryEdges(el), { prev: true, next: false })
  assert.equal(prev.hidden, false)
  assert.equal(next.hidden, true)
  assert.equal(el.getAttribute('data-edges'), 'left')
})
