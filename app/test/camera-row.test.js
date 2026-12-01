// The + sheet's "Take a photo" row: drawn on a phone, never on a desktop, and
// opening a photos-only chooser that asks for the camera. The library row
// keeps its chooser without `capture`, so a phone's gallery still opens.
import test from 'node:test'
import assert from 'node:assert/strict'
import { installDom } from './fakedom.js'

installDom()
const { mount } = await import('../public/page/composer.js')

function composerFor(kind, panelId = 'main') {
  globalThis.document.documentElement = { dataset: kind ? { deviceKind: kind } : {} }
  const chosen = []
  const host = {
    panelId,
    state: { maxAttachmentBytes: 0, maxVideoBytes: 0 },
    registry: { emit() {}, draw() { return null } },
    schedule() {}, saveDraft() {}, fitViewport() {},
    chooseFiles: (input) => chosen.push(input),
    picked() {},
  }
  return { composer: mount(host), chosen }
}

const rowKeys = (menu) => menu.groups.flatMap((g) => g.rows.map((r) => r.key))

test('a phone gets "Take a photo" directly under "Photo or video"', () => {
  const { composer, chosen } = composerFor('phone')
  const rows = composer.composerMenu().groups[0].rows
  assert.deepEqual(rows.map((r) => r.key), ['file', 'image', 'camera', 'vault'])
  const camera = rows[2]
  assert.equal(camera.title, 'Take a photo')
  assert.equal(camera.sub, 'Opens your camera')
  assert.ok(camera.glyph, 'the row has a glyph')
  assert.equal(rows[1].sub, 'From your library')
  camera.run()
  assert.equal(chosen[0], composer.cameraChooser)
})

test('a desktop keeps the sheet it had, apart from the library subtitle', () => {
  const { composer } = composerFor('desktop')
  const menu = composer.composerMenu()
  assert.deepEqual(rowKeys(menu), ['file', 'image', 'vault'])
  assert.equal(menu.groups[0].rows[1].sub, 'From your library')
})

test('the camera chooser takes photos only and asks for the rear camera', () => {
  const { composer } = composerFor('phone')
  const input = composer.cameraChooser
  assert.equal(input.getAttribute('id'), 'pick-camera')
  assert.equal(input.getAttribute('type'), 'file')
  assert.equal(input.getAttribute('accept'), 'image/*')
  assert.equal(input.getAttribute('capture'), 'environment')
  assert.equal(input.getAttribute('multiple') ?? null, null)
  assert.equal(composer.imageChooser.getAttribute('multiple'), '')
  // The library chooser is unchanged: images and video, several at once, no capture.
  const library = composer.imageChooser
  assert.equal(library.getAttribute('accept'), 'image/*,video/mp4,video/quicktime,video/webm,.mov')
  assert.equal(library.getAttribute('capture') ?? null, null)
})

test('the side panel\'s camera chooser has the side id', () => {
  const { composer } = composerFor('phone', 'side')
  assert.equal(composer.cameraChooser.getAttribute('id'), 'side-pick-camera')
})
