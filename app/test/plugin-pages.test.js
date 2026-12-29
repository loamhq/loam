// Plugin pages that explain themselves (2026-11-19): a guide's plain part and
// its technical part, a theme's options shown as Appearance shows them, and
// a computed colour's hex for a palette swatch.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { installDom } from './fakedom.js'
import { all, find, text } from './browser.js'
installDom()
const { h } = await import('../public/ui.js')
const { createPluginSettings, guideParts } = await import('../public/plugin-settings.js')
const { hexOf, PLAIN_PALETTE } = await import('../public/theme-showcase.js')
const { shownOptions } = await import('../public/theme-options.js')

test('a guide splits at its rule or its Technical details heading, never inside code', () => {
  assert.deepEqual(guideParts('Plain words.\n\n---\n\n## Technical details\n\nIt reads `x`.'), { plain: 'Plain words.', technical: 'It reads `x`.' })
  assert.deepEqual(guideParts('Plain.\n\n## Technical details\n\nHosts.'), { plain: 'Plain.', technical: 'Hosts.' })
  assert.deepEqual(guideParts('Only plain words.'), { plain: 'Only plain words.', technical: '' })
  assert.deepEqual(guideParts('Before.\n\n```\n---\n```\n\nAfter.'), { plain: 'Before.\n\n```\n---\n```\n\nAfter.', technical: '' })
  assert.deepEqual(guideParts(null), { plain: '', technical: '' })
})

test('a theme preview shows the options Appearance would, for the faces chosen', () => {
  const options = [{ id: 'agent-shapes' }, { id: 'face-content' }, { id: 'agent-colours' }, { id: 'latte-mug' }]
  assert.deepEqual(shownOptions(options, { 'agent-shapes': 'circle' }).map(o => o.id), ['agent-shapes', 'agent-colours'])
  assert.deepEqual(shownOptions(options, { 'agent-shapes': 'signature' }).map(o => o.id), ['agent-shapes', 'face-content', 'agent-colours'])
  assert.deepEqual(shownOptions(options, { 'agent-shapes': 'latte-art' }).map(o => o.id), ['agent-shapes', 'latte-mug'])
})

test('a swatch names its colour in hex, with alpha when it has one', () => {
  assert.equal(hexOf('rgb(225, 231, 223)'), '#E1E7DF')
  assert.equal(hexOf('rgba(23, 32, 25, 0.5)'), '#172019 · 50%')
  assert.equal(hexOf('nonsense'), null)
  assert.equal(PLAIN_PALETTE.every(p => /^--[a-z-]+$/.test(p.token) && p.name), true)
})

const BUILTINS = ['comments', 'git-backup', 'images', 'made-for-you', 'quick-actions', 'reviewer', 'sharing']

test('every built-in plugin ships an icon.svg in one rounded-tile family with distinct hues', async () => {
  const root = new URL('../../plugins/', import.meta.url)
  const fills = new Set()
  for (const id of BUILTINS) {
    const manifest = await readFile(new URL(`${id}/PLUGIN.md`, root), 'utf8')
    assert.match(manifest, /^icon:\s*assets\/icon\.svg\s*$/m, `${id} declares icon: assets/icon.svg`)
    const svg = await readFile(new URL(`${id}/assets/icon.svg`, root), 'utf8')
    assert.match(svg, /viewBox="0 0 64 64"/, `${id} uses the 64×64 viewBox`)
    const rect = /<rect[^>]*width="64"[^>]*height="64"[^>]*rx="14"[^>]*fill="(#[0-9A-Fa-f]{6})"/.exec(svg)
    assert.ok(rect, `${id} starts with a filled rx="14" tile`)
    assert.ok(!fills.has(rect[1].toLowerCase()), `${id} has a distinct tile hue (${rect[1]})`)
    fills.add(rect[1].toLowerCase())
  }
})

test('built-in plugin detail keeps On/Off above How it works, uses a link row for Keys, and drops third-party trust disclosure', async () => {
  installDom()
  const nav = []
  const makeRow = (overrides = {}) => ({
    id: 'sharing', key: 'shipped:sharing', name: 'Sharing', version: '1.0.0', author: 'Loam contributors',
    description: 'Share any file from your vault.', layer: 'shipped', source: { kind: 'loam' },
    effective: true, on: false, switch: 'plugin', kind: ['extension'],
    touches: { network: [{ host: 'other Loams (https)', why: 'Open shared files.' }], server: true },
    has: { page_main: true },
    ...overrides,
  })
  const openPage = async (row, guide = 'Plain intro.\n\n---\n\n## Technical details\n\nHost details.', keys = null) => {
    const loader = { st: { loaded: true, rows: [row], failures: new Map(), writing: new Set() }, toggle: async () => {}, refresh: async () => {} }
    const ui = createPluginSettings({
      loader,
      theme: { value: { theme: 'latte' }, current: 'light' },
      host: {
        settingsHead: title => h('h2', { text: title }),
        settingsBack: label => h('button', { type: 'button', text: label }),
        goSettings: (...args) => nav.push(args),
        api: async (_m, p) => p === '/keys' ? { providers: keys ?? [] } : { plugin: { ...row, guide } },
      },
    })
    await ui.open(row)
    return h('div', {}, ui.view())
  }

  // Off: On/Off sits right under the header, ahead of the open "How it works".
  const off = await openPage(makeRow({ on: false }))
  const children = off.childNodes
  const heroIdx = children.findIndex(n => (n.getAttribute?.('class') ?? '').includes('plugin-hero'))
  const enableIdx = children.findIndex(n => (n.getAttribute?.('class') ?? '').includes('plugin-enable'))
  const howIdx = children.findIndex(n => (n.getAttribute?.('class') ?? '').includes('plugin-how'))
  assert.ok(heroIdx >= 0 && enableIdx > heroIdx && howIdx > enableIdx, 'header -> On/Off -> How it works')
  assert.equal(find(off, 'plugin-how').hasAttribute('open'), true, 'How it works starts open when off')
  assert.ok(find(off, 'plugin-about-origin-loam'), 'built-in badge class is applied')
  assert.equal(all(off, 'plugin-declaration').length, 0, 'built-in drops What it touches')
  const offDetails = text(find(off, 'plugin-details'))
  assert.match(offDetails, /Version.*1\.0\.0/)
  assert.match(offDetails, /Technical details/)
  assert.doesNotMatch(offDetails, /Made by|What it touches|Its server/)

  // On and healthy: How it works starts closed and Its server stays quiet.
  const healthy = await openPage(makeRow({ on: true, service: { state: 'running' } }))
  assert.equal(find(healthy, 'plugin-how').hasAttribute('open'), false, 'How it works starts closed when set up')
  assert.doesNotMatch(text(find(healthy, 'plugin-details')), /Its server|Made by|What it touches/)

  const asleep = await openPage(makeRow({ on: true, service: { state: 'asleep' } }))
  assert.doesNotMatch(text(find(asleep, 'plugin-details')), /Its server/)

  // On and not running: Its server says so plainly.
  const stopped = await openPage(makeRow({ on: true, service: { state: 'stopped' } }))
  assert.match(text(find(stopped, 'plugin-details')), /Its server.*Not running/)
  const failing = await openPage(makeRow({ on: true, service: { state: 'failing' } }))
  assert.match(text(find(failing, 'plugin-details')), /Its server.*Not running \(failing\)/)

  // Keys section uses a Settings link row (with chevron) rather than a bare text button.
  const img = await openPage(makeRow({
    id: 'images', key: 'shipped:images', name: 'Images', on: true,
    keys: [{ provider: 'openai', name: 'OpenAI', optional: true }, { provider: 'google', name: 'Google Gemini', optional: true }],
  }), 'Plain images guide.', [{ id: 'openai', set: false }, { id: 'google', set: false }])
  const keysSection = find(img, 'plugin-keys')
  const keysBtn = find(keysSection, 'setrow')
  assert.equal((keysBtn.tagName ?? keysBtn.nodeName ?? keysBtn.tag).toLowerCase(), 'button')
  assert.match(text(keysBtn), /Open API keys/)
  const last = keysBtn.childNodes.at(-1)
  assert.equal((last.tagName ?? last.nodeName ?? last.tag).toLowerCase(), 'svg', 'Keys link row ends with chevron')
  keysBtn.fire('click')
  assert.deepEqual(nav.at(-1), ['api-keys'])

  // Third-party / personal plugin keeps its full trust disclosure and server state.
  const personal = await openPage(makeRow({
    id: 'custom', key: 'yours:custom', name: 'Custom', author: 'Ada Park',
    layer: 'yours', source: { kind: 'built' }, folder: '/home/loam/plugins/custom',
    on: true, service: { state: 'running' },
  }))
  assert.equal(all(personal, 'plugin-declaration').length, 1, 'personal plugin keeps What it touches')
  const personalDetails = text(find(personal, 'plugin-details'))
  assert.match(personalDetails, /What it touches/)
  assert.match(personalDetails, /Made by.*Ada Park/)
  assert.match(personalDetails, /Its server.*Running/)

  // Turning on a plugin declaring web_inbound asks with its plain-English reason first.
  const toggled = []
  const inboundRow = makeRow({
    id: 'phone-relay', key: 'yours:phone-relay', name: 'Phone relay', author: 'Ada Park',
    layer: 'yours', source: { kind: 'built' }, folder: '/home/loam/plugins/phone-relay',
    on: false,
    touches: { server: true, web_inbound: 'Receives forwarded notes from your phone.' },
    declaration: { touches: { server: true, web_inbound: 'Receives forwarded notes from your phone.' }, overrides: [], page_code: false },
  })
  const inboundLoader = {
    st: { loaded: true, rows: [inboundRow], failures: new Map(), writing: new Set() },
    toggle: async (id, on) => { toggled.push([id, on]); inboundRow.on = on },
    refresh: async () => {},
  }
  const inboundUI = createPluginSettings({
    loader: inboundLoader,
    theme: { value: { theme: 'latte' }, current: 'light' },
    host: {
      settingsHead: title => h('h2', { text: title }),
      settingsBack: label => h('button', { type: 'button', text: label }),
      api: async () => ({ plugin: { ...inboundRow, guide: 'Phone relay guide.' } }),
    },
  })
  await inboundUI.open(inboundRow)
  const beforeSwitch = h('div', {}, inboundUI.view())
  assert.match(text(find(beforeSwitch, 'plugin-details')), /Reachable from the open web without signing in: Receives forwarded notes from your phone\./)
  const sw = find(beforeSwitch, 'schedule-switch')
  sw.fire('click')
  assert.deepEqual(toggled, [], 'switch does not enable immediately before owner confirms')
  const asked = h('div', {}, inboundUI.view())
  const q = find(asked, 'plugin-enable-question')
  assert.ok(q, 'shows inline open-web confirmation question')
  assert.match(text(q), /reachable from the open web without signing in/i)
  assert.match(text(q), /Receives forwarded notes from your phone\./)
  const turnOnBtn = all(q, 'pillbtn').find(b => text(b) === 'Turn on')
  await turnOnBtn.fire('click')
  assert.deepEqual(toggled, [['phone-relay', true]], 'enables after explicit Turn on')
})
