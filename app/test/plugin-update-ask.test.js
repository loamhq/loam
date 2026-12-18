import test from 'node:test'
import assert from 'node:assert/strict'
import { installDom } from './fakedom.js'
import { h } from '../public/ui.js'
import { createPluginSettings } from '../public/plugin-settings.js'
import { mount as mountMarket } from '../public/page/market.js'
import { personalUpdateDraft } from '../public/market-card.js'

function walk(node, visit) {
  if (!node || typeof node !== 'object') return
  visit(node)
  for (const child of node.children ?? node.childNodes ?? []) walk(child, visit)
}

function all(root, pred) {
  const out = []
  walk(root, (node) => {
    const ok = typeof pred === 'function'
      ? pred(node)
      : (node.className || '').split(/\s+/).includes(pred)
    if (ok) out.push(node)
  })
  return out
}

function find(root, pred) {
  return all(root, pred)[0] ?? null
}

function isTag(node, name) {
  return String(node?.tagName || node?.tag || '').toLowerCase() === name
}

function textOf(node) {
  if (!node) return ''
  if (typeof node === 'string') return node
  if (node.nodeType === 3) return node.data ?? node.textContent ?? ''
  return (node.childNodes ?? node.children ?? []).map(textOf).join('')
}

function flush() {
  return new Promise((resolve) => setTimeout(resolve, 10))
}

function pluginRow(id, extra = {}) {
  return {
    id,
    key: `yours:${id}`,
    name: extra.name || 'Field Notes',
    layer: 'yours',
    effective: true,
    on: true,
    version: '1.0.5',
    auto_update: true,
    edited: true,
    source: { kind: 'link', via: 'market', repo: `example/${id}`, ref: 'v1.0.5', commit: '1111111111111111111111111111111111111111' },
    installed: { version: '1.0.5' },
    ...extra,
  }
}

test('Activity heldUpdateCard: Ask my agent opens chat on first & repeat clicks, handles adopted, and shows error/no-agent feedback', async () => {
  installDom()
  const rows = [pluginRow('field-notes', { name: 'Field Notes' })]
  let loaderRefreshes = 0
  const loader = {
    st: { loaded: true, rows, failures: new Map(), writing: new Set() },
    refresh: async () => { loaderRefreshes++ },
  }
  const updates = {
    market_state: 'listed',
    checked: 1734400000,
    entries: {},
    plugins: {
      'field-notes': { via: 'market', version: '1.0.6', link: 'https://github.com/example/field-notes/tree/v1.0.6', held: true, personal: true },
    },
  }
  const patches = []
  const drafts = []
  let patchMode = 'offered'
  let awake = true
  const pluginUI = createPluginSettings({
    loader,
    theme: { value: { theme: 'latte' }, current: 'light' },
    host: {
      marketState: { list: { state: 'listed', plugins: [] } },
      settingsHead: (t) => h('h2', { text: t }),
      settingsBack: () => null,
      openMarketInstall() {},
      openLinkInstall() {},
      askAgentWithDraft: async (draft) => {
        if (!awake) return { ok: false, error: 'No agent is awake right now. Wake an agent in Settings › Agents, then try again.' }
        drafts.push(draft)
        return { ok: true, persona: 'ada' }
      },
      api: async (method, path, body) => {
        if (method === 'PATCH' && path === '/plugins/field-notes') {
          patches.push(body)
          if (patchMode === 'error') throw new Error('The local copy changed. Check for updates again.')
          if (patchMode === 'adopted') {
            delete updates.plugins['field-notes']
            return { adopted: body.version }
          }
          if (body.review === 'skip') {
            delete updates.plugins['field-notes']
            return { skipped: body.version }
          }
          return { offered: body.version }
        }
        if (method === 'GET' && path === '/plugin-updates') return structuredClone(updates)
        return { plugin: rows[0] }
      },
    },
  })
  await pluginUI.checkUpdates({ quiet: true })
  assert.equal(pluginUI.heldUpdates().length, 1)

  // First click: PATCH with notify: false, opens chat with draft naming plugin + version.
  const card1 = pluginUI.heldUpdateCard(pluginUI.heldUpdates()[0])
  const ask1 = find(card1, (n) => isTag(n, 'button') && textOf(n) === 'Ask my agent')
  assert.ok(ask1)
  await ask1.click()
  await flush()
  assert.deepEqual(patches, [{ review: 'ask', version: '1.0.6', notify: false }])
  assert.deepEqual(drafts, [personalUpdateDraft('Field Notes', '1.0.6', 'field-notes')])
  assert.match(drafts[0], /Field Notes 1\.0\.6/)

  // Repeat click works identically even though offer was already persisted.
  const card2 = pluginUI.heldUpdateCard(pluginUI.heldUpdates()[0])
  await find(card2, (n) => isTag(n, 'button') && textOf(n) === 'Ask my agent').click()
  await flush()
  assert.equal(patches.length, 2)
  assert.equal(drafts.length, 2)

  // No agent awake -> shows visible alert right on the card and does not open chat.
  awake = false
  const card3 = pluginUI.heldUpdateCard(pluginUI.heldUpdates()[0])
  await find(card3, (n) => isTag(n, 'button') && textOf(n) === 'Ask my agent').click()
  await flush()
  assert.equal(drafts.length, 2)
  const noAgentCard = pluginUI.heldUpdateCard(pluginUI.heldUpdates()[0])
  const noAgentAlert = find(noAgentCard, (n) => n.getAttribute?.('role') === 'alert')
  assert.ok(noAgentAlert)
  assert.match(textOf(noAgentAlert), /No agent is awake/i)

  // PATCH error -> shows visible alert right on the card.
  awake = true
  patchMode = 'error'
  await find(noAgentCard, (n) => isTag(n, 'button') && textOf(n) === 'Ask my agent').click()
  await flush()
  const errCard = pluginUI.heldUpdateCard(pluginUI.heldUpdates()[0])
  const errAlert = find(errCard, (n) => n.getAttribute?.('role') === 'alert')
  assert.ok(errAlert)
  assert.match(textOf(errAlert), /local copy changed/i)

  // Adopted -> refreshes loader, clears held card, does NOT open chat.
  patchMode = 'adopted'
  await find(errCard, (n) => isTag(n, 'button') && textOf(n) === 'Ask my agent').click()
  await flush()
  assert.equal(loaderRefreshes, 1)
  assert.equal(drafts.length, 2)
  assert.equal(pluginUI.heldUpdates().length, 0)
})

test('Activity heldUpdateCard: Keep my version clears card and reports errors visibly on failure', async () => {
  installDom()
  const rows = [pluginRow('field-notes', { name: 'Field Notes' })]
  const loader = { st: { loaded: true, rows, failures: new Map(), writing: new Set() }, refresh: async () => {} }
  const updates = {
    market_state: 'listed',
    checked: 1734400000,
    entries: {},
    plugins: {
      'field-notes': { via: 'market', version: '1.0.6', link: 'https://github.com/example/field-notes/tree/v1.0.6', held: true, personal: true },
    },
  }
  let fail = true
  const patches = []
  const drafts = []
  const pluginUI = createPluginSettings({
    loader,
    theme: { value: { theme: 'latte' }, current: 'light' },
    host: {
      marketState: { list: { state: 'listed', plugins: [] } },
      settingsHead: (t) => h('h2', { text: t }),
      settingsBack: () => null,
      openMarketInstall() {},
      openLinkInstall() {},
      askAgentWithDraft: async (d) => { drafts.push(d); return { ok: true, persona: 'ada' } },
      api: async (method, path, body) => {
        if (method === 'PATCH' && path === '/plugins/field-notes') {
          patches.push(body)
          if (fail) throw new Error('Could not save skip decision.')
          delete updates.plugins['field-notes']
          return { skipped: body.version }
        }
        if (method === 'GET' && path === '/plugin-updates') return structuredClone(updates)
        return { plugin: rows[0] }
      },
    },
  })
  await pluginUI.checkUpdates({ quiet: true })

  // Failed Keep my version renders error visibly on card.
  const card1 = pluginUI.heldUpdateCard(pluginUI.heldUpdates()[0])
  await find(card1, (n) => isTag(n, 'button') && textOf(n) === 'Keep my version').click()
  await flush()
  const errCard = pluginUI.heldUpdateCard(pluginUI.heldUpdates()[0])
  assert.match(textOf(find(errCard, (n) => n.getAttribute?.('role') === 'alert')), /Could not save skip/)

  // Successful Keep my version sends review: 'skip' without notify, opens no chat, clears card.
  fail = false
  await find(errCard, (n) => isTag(n, 'button') && textOf(n) === 'Keep my version').click()
  await flush()
  assert.deepEqual(patches.at(-1), { review: 'skip', version: '1.0.6' })
  assert.equal(drafts.length, 0)
  assert.equal(pluginUI.heldUpdates().length, 0)
})

test('Settings > Plugins updateControls: Ask my agent opens chat, handles adopted and errors visibly', async () => {
  installDom()
  const rows = [pluginRow('field-notes', { name: 'Field Notes' })]
  let loaderRefreshes = 0
  const loader = {
    st: { loaded: true, rows, failures: new Map(), writing: new Set() },
    refresh: async () => { loaderRefreshes++ },
  }
  const updates = {
    market_state: 'listed',
    checked: 1734400000,
    entries: {},
    plugins: {
      'field-notes': { via: 'market', version: '1.0.6', link: 'https://github.com/example/field-notes/tree/v1.0.6', held: true, personal: true },
    },
  }
  const drafts = []
  let awake = true
  let patchMode = 'offered'
  const pluginUI = createPluginSettings({
    loader,
    theme: { value: { theme: 'latte' }, current: 'light' },
    host: {
      marketState: { list: { state: 'listed', plugins: [] } },
      settingsHead: (t) => h('h2', { text: t }),
      settingsBack: () => null,
      openMarketInstall() {},
      openLinkInstall() {},
      askAgentWithDraft: async (draft) => {
        if (!awake) return { ok: false, error: 'No agent is awake right now.' }
        drafts.push(draft)
        return { ok: true, persona: 'ada' }
      },
      api: async (method, path, body) => {
        if (method === 'PATCH' && path === '/plugins/field-notes') {
          if (patchMode === 'error') throw new Error('Update check failed.')
          if (patchMode === 'adopted') { delete updates.plugins['field-notes']; return { adopted: body.version } }
          return { offered: body.version }
        }
        if (method === 'GET' && path === '/plugin-updates') return structuredClone(updates)
        return { plugin: rows[0] }
      },
    },
  })
  await pluginUI.checkUpdates({ quiet: true })
  await pluginUI.open(rows[0])

  const detail1 = h('div', {}, ...pluginUI.view())
  const updatesSection1 = find(detail1, 'plugin-updates')
  assert.ok(updatesSection1)
  await find(updatesSection1, (n) => isTag(n, 'button') && textOf(n) === 'Ask my agent').click()
  await flush()
  assert.equal(drafts.length, 1)
  assert.match(drafts[0], /Field Notes 1\.0\.6/)

  // No agent awake -> error rendered right inside .plugin-updates.
  awake = false
  const detail2 = h('div', {}, ...pluginUI.view())
  await find(find(detail2, 'plugin-updates'), (n) => isTag(n, 'button') && textOf(n) === 'Ask my agent').click()
  await flush()
  assert.equal(drafts.length, 1)
  const detail3 = h('div', {}, ...pluginUI.view())
  assert.match(textOf(find(find(detail3, 'plugin-updates'), (n) => n.getAttribute?.('role') === 'alert')), /No agent is awake/)

  // Adopted -> refreshes without opening chat.
  awake = true
  patchMode = 'adopted'
  await find(find(detail3, 'plugin-updates'), (n) => isTag(n, 'button') && textOf(n) === 'Ask my agent').click()
  await flush()
  assert.equal(loaderRefreshes, 1)
  assert.equal(drafts.length, 1)
})

test('Market installNodes: Ask my agent closes sheet and opens chat, handles adopted and errors visibly', async () => {
  installDom()
  const entry = {
    id: 'field-notes',
    name: 'Field Notes',
    author: 'Maker',
    kind: ['extension'],
    version: '1.0.6',
    link: 'https://github.com/example/field-notes/tree/v1.0.6',
    pinned_link: 'https://github.com/example/field-notes/tree/v1.0.6',
  }
  const preview = {
    id: 'field-notes',
    name: 'Field Notes',
    version: '1.0.6',
    kind: ['extension'],
    source: { kind: 'link', repo: 'example/field-notes', url: 'https://github.com/example/field-notes/tree/v1.0.6' },
    replaces: { version: '1.0.5', edited: true, personal: true },
    declaration: { touches: {} },
  }
  const patches = []
  const drafts = []
  let patchMode = 'offered'
  let awake = true
  let sheetClosed = 0
  const host = {
    state: { wide: true, sheet: { kind: 'market', view: 'front' }, agents: { list: [{ id: 'ada', name: 'Ada' }] } },
    theme: { value: { theme: 'latte' }, installed: [], current: 'light', trying: null, try() {}, set() {} },
    pluginLoader: {
      st: { rows: [pluginRow('field-notes', { name: 'Field Notes' })] },
      install: async () => structuredClone(preview),
    },
    pluginSettingsUI: { checkUpdates: async () => {} },
    openSheet(s) { host.state.sheet = s },
    closeSheet() { sheetClosed++; host.state.sheet = null },
    schedule() {},
    askAgentWithDraft: async (draft) => {
      if (!awake) return { ok: false, error: 'No agent is awake right now.' }
      drafts.push(draft)
      market.closeMarketInstall({ clearFocus: true })
      host.closeSheet()
      return { ok: true, persona: 'ada' }
    },
    api: async (method, path, body) => {
      if (method === 'GET' && path.startsWith('/marketplace')) return { state: 'listed', plugins: [entry] }
      if (method === 'PATCH' && path === '/plugins/field-notes') {
        patches.push(body)
        if (patchMode === 'error') throw new Error('Market review failed.')
        if (patchMode === 'adopted') return { adopted: body.version }
        if (body.review === 'skip') return { skipped: body.version }
        return { offered: body.version }
      }
      return {}
    },
  }
  const market = mountMarket(host)

  // First click: PATCH with notify: false, closes install sheet & Market sheet, opens chat.
  await market.openMarketInstall('field-notes', entry)
  const nodes1 = h('div', {}, ...market.marketInstallNodes())
  await find(nodes1, (n) => isTag(n, 'button') && textOf(n) === 'Ask my agent').click()
  await flush()
  assert.deepEqual(patches, [{
    review: 'ask',
    link: preview.source.url,
    via: 'market',
    version: '1.0.6',
    notify: false,
  }])
  assert.deepEqual(drafts, [personalUpdateDraft('Field Notes', '1.0.6', 'field-notes')])
  assert.equal(market.marketState.install, null)
  assert.equal(sheetClosed, 1)

  // Repeat open & click works cleanly too.
  host.state.sheet = { kind: 'market', view: 'front' }
  await market.openMarketInstall('field-notes', entry)
  const nodes2 = h('div', {}, ...market.marketInstallNodes())
  await find(nodes2, (n) => isTag(n, 'button') && textOf(n) === 'Ask my agent').click()
  await flush()
  assert.equal(drafts.length, 2)
  assert.equal(market.marketState.install, null)

  // No agent awake -> keeps install sheet open and displays visible alert.
  awake = false
  await market.openMarketInstall('field-notes', entry)
  const nodes3 = h('div', {}, ...market.marketInstallNodes())
  await find(nodes3, (n) => isTag(n, 'button') && textOf(n) === 'Ask my agent').click()
  await flush()
  assert.equal(drafts.length, 2)
  assert.ok(market.marketState.install)
  const errNodes = h('div', {}, ...market.marketInstallNodes())
  assert.match(textOf(find(errNodes, (n) => n.getAttribute?.('role') === 'alert')), /No agent is awake/)

  // PATCH error -> displays visible alert on sheet.
  awake = true
  patchMode = 'error'
  await find(errNodes, (n) => isTag(n, 'button') && textOf(n) === 'Ask my agent').click()
  await flush()
  const errNodes2 = h('div', {}, ...market.marketInstallNodes())
  assert.match(textOf(find(errNodes2, (n) => n.getAttribute?.('role') === 'alert')), /Market review failed/)

  // Adopted -> closes install sheet without opening chat.
  patchMode = 'adopted'
  await find(errNodes2, (n) => isTag(n, 'button') && textOf(n) === 'Ask my agent').click()
  await flush()
  assert.equal(market.marketState.install, null)
  assert.equal(drafts.length, 2)

  // Keep my version -> shows skipped message and Done button without opening chat.
  patchMode = 'offered'
  await market.openMarketInstall('field-notes', entry)
  const skipNodes = h('div', {}, ...market.marketInstallNodes())
  await find(skipNodes, (n) => isTag(n, 'button') && textOf(n) === 'Keep my version').click()
  await flush()
  const afterSkip = h('div', {}, ...market.marketInstallNodes())
  assert.match(textOf(afterSkip), /Version 1\.0\.6 skipped/)
  assert.ok(find(afterSkip, (n) => isTag(n, 'button') && textOf(n) === 'Done'))
  assert.equal(drafts.length, 2)
})
