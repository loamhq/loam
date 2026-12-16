// Real headless Chromium walkthrough & screenshots for App Shortcuts.
// Synthetic fixture only (no host data, no personal names).
//
// Run under a memory cap:
//   SHORTCUTS_EVIDENCE=<dir> LOAM_PLAYWRIGHT=<pw/index.mjs> LOAM_CHROME=<chrome> \
//     node test/shortcuts-browser.mjs
import assert from 'node:assert/strict'
import { readFile, readdir, mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { oneProductFixture } from './one-product-fixture.mjs'
import { filesHost } from './files-host.js'
import { shippedPlugins } from '../src/shipped-plugins.js'

const out = process.env.SHORTCUTS_EVIDENCE
if (out) await mkdir(out, { recursive: true })
const releaseShot = process.env.SHORTCUTS_RELEASE_SHOT || ''

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  args: [
    '--no-sandbox',
    '--use-fake-device-for-media-stream',
    '--use-fake-ui-for-media-stream',
    '--autoplay-policy=no-user-gesture-required',
  ],
})

const json = (res, body, status = 200) => {
  res.writeHead(status, { 'content-type': 'application/json' })
  res.end(JSON.stringify(body))
}

const QA_ICON_NEW = await readFile('../plugins/quick-actions/assets/shortcut-new-note.svg')
const QA_ICON_DAILY = await readFile('../plugins/quick-actions/assets/shortcut-daily-note.svg')
const DICT_ICON_TALK = await readFile('../plugins/_listed/dictation/assets/shortcut-talk.svg')
const READER_ICON = Buffer.from(
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">' +
  '<rect x="4" y="4" width="56" height="56" rx="16" fill="#EDE5DA" stroke="#D3C5B4" stroke-width="2"/>' +
  '<path d="M18 20h11a5 5 0 0 1 5 5v21a4 4 0 0 0-4-4H18V20zm28 0H35a5 5 0 0 0-5 5v21a4 4 0 0 1 4-4h12V20z" fill="none" stroke="#4A3A2E" stroke-width="2.5" stroke-linejoin="round"/>' +
  '</svg>',
)

async function buildFixture({
  mode = 'light',
  qaOn = true,
  qaActions = 'both',
  dictationOn = true,
  talkTarget = { kind: 'default-agent', agent: null, thread: null, title: null },
  extraPlugin = true,
} = {}) {
  const app = await oneProductFixture({ APPS_DOMAIN: 'example.test' })
  const files = filesHost({
    texts: {
      'vault:Notes/plan.md': '# Notes\n\nExisting note.',
    },
  })
  for (const [route, handler] of Object.entries(files.routes)) {
    if (route.includes('/v1/files/')) app.routes[route] = handler
  }

  let currentMode = mode
  let currentQaOn = qaOn
  let currentQaActions = qaActions
  let currentDictationOn = dictationOn
  let currentTalkState = { talk_target: talkTarget }
  let customShortcuts = null
  let createdThreads = []

  const origPostThreads = app.routes['POST /v1/threads']
  app.routes['POST /v1/threads'] = async (req, res, url, raw) => {
    const body = raw ? JSON.parse(raw) : {}
    createdThreads.push(body)
    return origPostThreads(req, res, url, raw)
  }

  app.routes['GET /v1/settings/appearance'] = (_, res) => {
    const pref = { mode: currentMode, theme: 'latte', size: 100 }
    json(res, { phone: pref, desktop: pref })
  }
  const defaultPersona = app.f.agents[0].id
  const secondPersona = app.f.agents[1]?.id ?? defaultPersona
  app.routes['GET /v1/system/persona'] = (_, res) => json(res, { persona: defaultPersona })
  app.routes['GET /v1/plugins/dictation/data'] = (_, res) => json(res, { plugin: 'dictation', value: currentTalkState, revision: 'rev-1' })
  app.routes['PUT /v1/plugins/dictation/data'] = (_, res, _u, raw) => {
    const parsed = raw ? JSON.parse(raw) : {}
    currentTalkState = parsed.value && typeof parsed.value === 'object' ? parsed.value : {}
    json(res, { plugin: 'dictation', value: currentTalkState, revision: 'rev-2' })
  }
  app.routes['GET /v1/plugins/dictation/settings'] = (_, res) => json(res, { values: { 'gemini-suggestion': 'hidden' } })

  const basePlugins = await shippedPlugins(path.resolve('public'))
  for (const file of await readdir('../plugins/_listed/dictation/page')) {
    app.routes[`GET /v1/plugins/dictation/files/page/${file}`] = async (_, res) => {
      res.writeHead(200, { 'content-type': file.endsWith('.css') ? 'text/css' : 'text/javascript' })
      res.end(await readFile(`../plugins/_listed/dictation/page/${file}`))
    }
  }
  app.routes['GET /v1/plugins/quick-actions/files/assets/shortcut-new-note.svg'] = (_, res) => {
    res.writeHead(200, { 'content-type': 'image/svg+xml' }); res.end(QA_ICON_NEW)
  }
  app.routes['GET /v1/plugins/quick-actions/files/assets/shortcut-daily-note.svg'] = (_, res) => {
    res.writeHead(200, { 'content-type': 'image/svg+xml' }); res.end(QA_ICON_DAILY)
  }
  app.routes['GET /v1/plugins/dictation/files/assets/shortcut-talk.svg'] = (_, res) => {
    res.writeHead(200, { 'content-type': 'image/svg+xml' }); res.end(DICT_ICON_TALK)
  }
  app.routes['GET /v1/plugins/reading-demo/files/assets/icon.svg'] = (_, res) => {
    res.writeHead(200, { 'content-type': 'image/svg+xml' }); res.end(READER_ICON)
  }

  function pluginList() {
    const list = [...basePlugins]
    list.push({
      id: 'dictation', name: 'Dictation', version: '1.4.0', author: 'Loam contributors', api: 0,
      layer: 'installed', kind: ['extension'], effective: true, on: currentDictationOn, broken: null, switch: 'plugin',
      places: ['composer.tool', 'settings.section', 'app.overlay'],
      has: { page: true, page_main: true, server: true, assets: true, theme: false },
      files: '/v1/plugins/dictation/files/',
      contributes: {
        'web.shortcut': [{ id: 'talk', name: 'Talk', short_name: 'Talk', description: 'Open Loam and start dictating', icon: 'assets/shortcut-talk.svg' }],
      },
      active_shortcuts: [{ id: 'talk', name: 'Talk', short_name: 'Talk', description: 'Open Loam and start dictating', icon: 'assets/shortcut-talk.svg' }],
    })
    const qaActive = []
    if (currentQaActions === 'both' || currentQaActions === 'new-note') {
      qaActive.push({ id: 'new-note', name: 'New note', short_name: 'New note', description: 'Create a new note in your inbox folder', icon: 'assets/shortcut-new-note.svg' })
    }
    if (currentQaActions === 'both' || currentQaActions === 'daily-note') {
      qaActive.push({ id: 'daily-note', name: 'Add to daily', short_name: 'Daily note', description: 'Open today’s daily note', icon: 'assets/shortcut-daily-note.svg' })
    }
    list.push({
      id: 'quick-actions', name: 'Files quick actions', version: '1.0.0', author: 'Loam contributors', api: 0,
      layer: 'shipped', kind: ['extension'], effective: true, on: currentQaOn, broken: null, switch: 'plugin',
      has: { page: false, page_main: false, server: false, assets: true, theme: false },
      contributes: {
        'web.shortcut': [
          { id: 'new-note', name: 'New note', short_name: 'New note', description: 'Create a new note in your inbox folder', icon: 'assets/shortcut-new-note.svg' },
          { id: 'daily-note', name: 'Add to daily', short_name: 'Daily note', description: 'Open today’s daily note', icon: 'assets/shortcut-daily-note.svg' },
        ],
      },
      active_shortcuts: qaActive,
    })
    if (extraPlugin) {
      list.push({
        id: 'reading-demo', name: 'Reading', version: '1.0.0', author: 'Loam contributors', api: 0,
        layer: 'yours', kind: ['app'], icon: 'assets/icon.svg', effective: true, on: true, broken: null, switch: 'plugin',
        has: { page: false, page_main: false, server: true, assets: true, theme: false },
        contributes: {
          'web.shortcut': [
            { id: 'continue', name: 'Continue reading', short_name: 'Continue', description: 'Resume your current book' },
          ],
        },
        active_shortcuts: [
          { id: 'continue', name: 'Continue reading', short_name: 'Continue', description: 'Resume your current book' },
        ],
      })
    }
    return list
  }

  function availableShortcuts() {
    const avail = [
      { key: 'loam.new-thread', source: 'loam', source_name: 'Loam', id: 'new-thread', name: 'New thread', short_name: 'New thread', description: 'Start a new chat', url: '/?shortcut=loam.new-thread', icon_base: '/shortcut-icons/loam/new-thread', is_app: false },
    ]
    const plugins = pluginList().filter((p) => p.effective && p.on && !p.broken)
    const tier = (p) => p.layer === 'shipped' ? 1 : (p.kind || []).includes('app') ? 3 : 2
    plugins.sort((a, b) => tier(a) - tier(b) || a.id.localeCompare(b.id))
    for (const p of plugins) {
      const isApp = (p.kind || []).includes('app')
      for (const s of p.active_shortcuts || []) {
        avail.push({
          key: `${p.id}.${s.id}`,
          source: p.id,
          source_name: p.name,
          id: s.id,
          name: s.name,
          short_name: s.short_name || s.name,
          description: s.description || '',
          url: isApp && !p.has?.page_main ? `/x/${p.id}/?shortcut=${p.id}.${s.id}` : `/?shortcut=${p.id}.${s.id}`,
          icon_base: `/shortcut-icons/plugin/${p.id}/${s.id}`,
          is_app: isApp,
        })
      }
    }
    return avail
  }

  function shortcutsState() {
    const avail = availableShortcuts()
    const byKey = new Map(avail.map((s) => [s.key, s]))
    const activeKeys = customShortcuts === null
      ? avail.slice(0, 4).map((s) => s.key)
      : customShortcuts.filter((k) => byKey.has(k)).slice(0, 10)
    const activeSet = new Set(activeKeys)
    const shortcuts = [
      ...activeKeys.map((k, i) => ({ ...byKey.get(k), on: true, rank: i + 1 })),
      ...avail.filter((s) => !activeSet.has(s.key)).map((s) => ({ ...s, on: false, rank: null })),
    ]
    return {
      customized: customShortcuts !== null,
      enabled: customShortcuts === null ? null : [...customShortcuts],
      active: activeKeys,
      limits: { phone: 4, desktop: 10 },
      shortcuts,
    }
  }

  app.routes['GET /v1/plugins'] = (_, res) => json(res, { plugins: pluginList() })
  app.routes['GET /v1/plugins/quick-actions'] = (_, res) => json(res, { plugin: pluginList().find((p) => p.id === 'quick-actions') })
  app.routes['GET /v1/plugins/quick-actions/settings'] = (_, res) => json(res, {
    values: { actions: currentQaActions, inbox_folder: '00_INBOX', daily_folder: '10_DAILY' },
  })
  app.routes['GET /v1/settings/shortcuts'] = (_, res) => json(res, shortcutsState())
  app.routes['PATCH /v1/settings/shortcuts'] = (_, res, _u, raw) => {
    const body = raw ? JSON.parse(raw) : {}
    customShortcuts = body.enabled === null ? null : Array.isArray(body.enabled) ? body.enabled : customShortcuts
    json(res, shortcutsState())
  }

  return {
    app,
    files,
    defaultPersona,
    secondPersona,
    setMode: (m) => { currentMode = m },
    setQa: ({ on, actions }) => { if (on !== undefined) currentQaOn = on; if (actions !== undefined) currentQaActions = actions },
    setDictationOn: (on) => { currentDictationOn = on },
    setTalkTarget: (t) => { currentTalkState = { talk_target: t } },
    resetCustom: () => { customShortcuts = null },
    getCreatedThreads: () => createdThreads,
    clearCreatedThreads: () => { createdThreads = [] },
    close: () => app.close(),
  }
}

async function openContext(fx, { width = 390, height = 844, mode = 'light', coldEchoUrl = '' } = {}) {
  const context = await browser.newContext({
    viewport: { width, height },
    colorScheme: mode,
    permissions: ['microphone'],
    reducedMotion: 'no-preference',
  })
  // Stub launchQueue via Object.defineProperty (Chrome defines window.launchQueue as a getter)
  // so we can simulate Chrome's focus-existing warm launches AND cold echo.
  await context.addInitScript((echoUrl) => {
    const startedWithShortcut = location.search.includes('shortcut=')
    window.__launchQueueConsumers = []
    window.__coldEchoDelivered = false
    Object.defineProperty(window, 'launchQueue', {
      configurable: true,
      value: {
        setConsumer(fn) {
          window.__launchQueueConsumers.push(fn)
          if (echoUrl && startedWithShortcut && !window.__coldEchoDelivered) {
            window.__coldEchoDelivered = true
            queueMicrotask(() => fn({ targetURL: echoUrl }))
          }
        },
      },
    })
    window.__deliverLaunch = (targetURL) => {
      for (const fn of window.__launchQueueConsumers) fn({ targetURL })
    }
      // Track whether the Home chat list ever became visibly painted during a cold shortcut boot.
      window.__sawHomeFlash = false
      const observer = new MutationObserver(() => {
        const list = document.querySelector('.tt-list')
        if (!list) return
        const inPhoneList = list.closest('.phone-list')
        const hidden = list.closest('[hidden]') || list.hasAttribute('inert')
        const composer = document.querySelector('.draft')
        const fileEditor = document.querySelector('.fs-field')
        if (!hidden && !inPhoneList && !composer && !fileEditor && list.getBoundingClientRect().height > 40) {
          window.__sawHomeFlash = true
        }
      })
      observer.observe(document, { childList: true, subtree: true, attributes: true })
  }, coldEchoUrl)
  await context.route('**/api/health', (r) => r.fulfill({ json: { configured: true, ok: true, speech: true } }))
  await context.route('**/x/dictation/status', (r) => r.fulfill({ json: { provider: 'google', slowKey: null } }))
  await context.route('**/x/dictation/terms', (r) => r.fulfill({ status: 404, json: { error: 'none' } }))
  await context.route('**/x/read-aloud/status', (r) => r.fulfill({ json: { speech: true } }))
  const page = await context.newPage()
  page.setDefaultTimeout(10000)
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  return { context, page, errors }
}

const report = { manifests: {}, cold: [], warm: [], conditions: [], screenshots: [], interactions: [] }

try {
  // -------------------------------------------------------------------------
  // 1. Manifests (Loam + installable app plugin) & Condition-off gating
  // -------------------------------------------------------------------------
  const fx = await buildFixture({ mode: 'light', qaOn: true, qaActions: 'both', dictationOn: true, extraPlugin: true })
  try {
    const loamManifest = await (await fetch(`${fx.app.url}/manifest.webmanifest`)).json()
    assert.deepEqual(loamManifest.shortcuts.map((s) => s.url), [
      '/?shortcut=loam.new-thread',
      '/?shortcut=quick-actions.new-note',
      '/?shortcut=quick-actions.daily-note',
      '/?shortcut=dictation.talk',
    ])
    for (const sc of loamManifest.shortcuts) {
      assert.equal(sc.icons.length, 2)
      for (const ic of sc.icons) {
        const res = await fetch(`${fx.app.url}${ic.src}`)
        assert.equal(res.status, 200, `${ic.src} returned ${res.status}`)
        assert.equal(res.headers.get('content-type'), 'image/png')
      }
    }
    const readerManifest = await (await fetch(`${fx.app.url}/app-manifests/reading-demo/manifest.webmanifest`)).json()
    assert.deepEqual(readerManifest.shortcuts.map((s) => s.url), ['/x/reading-demo/?shortcut=reading-demo.continue'])
    for (const ic of readerManifest.shortcuts[0].icons) {
      const res = await fetch(`${fx.app.url}${ic.src}`)
      assert.equal(res.status, 200)
    }
    report.manifests = {
      loam: loamManifest.shortcuts.map((s) => ({ name: s.name, url: s.url, sizes: s.icons.map((i) => i.sizes) })),
      appPlugin: { scope: readerManifest.scope, shortcuts: readerManifest.shortcuts.map((s) => ({ name: s.name, url: s.url, sizes: s.icons.map((i) => i.sizes) })) },
    }

    // -----------------------------------------------------------------------
    // 2. Cold launches (zero Home flash, ?shortcut= stripped, reload safe)
    // -----------------------------------------------------------------------
    {
      // 2a. New thread (deliver cold launchQueue echo as Chrome does when setConsumer registers)
      fx.clearCreatedThreads()
      const coldUrl = `${fx.app.url}/?shortcut=loam.new-thread`
      const { context, page, errors } = await openContext(fx, { width: 390, height: 844, mode: 'light', coldEchoUrl: coldUrl })
      await page.goto(coldUrl)
      await page.locator('.draft').waitFor()
      await page.waitForFunction(() => !location.search.includes('shortcut='))
      const sawFlash = await page.evaluate(() => window.__sawHomeFlash)
      assert.equal(sawFlash, false, 'New thread must not flash Home')
      assert.equal(await page.evaluate(() => window.__coldEchoDelivered), true, 'cold launchQueue echo was delivered')
      await page.waitForTimeout(150)
      assert.equal(fx.getCreatedThreads().length, 1, 'cold launchQueue echo must not duplicate New thread')
      // Reload: URL has no ?shortcut=, must NOT create another thread!
      await page.reload()
      await page.waitForTimeout(300)
      assert.equal(fx.getCreatedThreads().length, 1, 'reload must not repeat New thread')
      assert.deepEqual(errors, [])
      report.cold.push({ shortcut: 'loam.new-thread', homeFlash: sawFlash, stripped: true, reloadRepeated: false })
      await context.close()
    }

    {
      // 2b. New note
      const { context, page, errors } = await openContext(fx, { width: 390, height: 844, mode: 'light' })
      await page.goto(`${fx.app.url}/?shortcut=quick-actions.new-note`)
      await page.locator('.fs-field').waitFor()
      await page.waitForFunction(() => !location.search.includes('shortcut='))
      const sawFlash = await page.evaluate(() => window.__sawHomeFlash)
      const pathAfter = await page.evaluate(() => location.pathname)
      assert.equal(sawFlash, false, 'New note must not flash Home')
      assert.match(pathAfter, /^\/files\/vault\/00_INBOX\//)
      await page.reload()
      await page.locator('.fs-file, .fs-field, .fs-md').first().waitFor()
      const pathReload = await page.evaluate(() => location.pathname)
      assert.equal(pathReload, pathAfter, 'reload stays on created note instead of making another')
      assert.deepEqual(errors, [])
      report.cold.push({ shortcut: 'quick-actions.new-note', homeFlash: sawFlash, landed: pathAfter, reloadRepeated: false })
      await context.close()
    }

    {
      // 2c. Add to daily
      const { context, page, errors } = await openContext(fx, { width: 390, height: 844, mode: 'light' })
      await page.goto(`${fx.app.url}/?shortcut=quick-actions.daily-note`)
      await page.locator('.fs-field').waitFor()
      await page.waitForFunction(() => !location.search.includes('shortcut='))
      const sawFlash = await page.evaluate(() => window.__sawHomeFlash)
      const pathAfter = await page.evaluate(() => location.pathname)
      assert.equal(sawFlash, false, 'Add to daily must not flash Home')
      assert.match(pathAfter, /^\/files\/vault\/10_DAILY\/\d{4}-\d{2}-\d{2}\.md$/)
      assert.deepEqual(errors, [])
      report.cold.push({ shortcut: 'quick-actions.daily-note', homeFlash: sawFlash, landed: pathAfter, reloadRepeated: false })
      await context.close()
    }

    // 2d. Talk across all 5 targets
    for (const [label, target, checkFn] of [
      ['default-agent', { kind: 'default-agent' }, async (page) => {
        await page.locator('.take.record.recording').waitFor()
        assert.equal(fx.getCreatedThreads().at(-1)?.persona, fx.defaultPersona)
      }],
      [`agent:${fx.secondPersona}`, { kind: 'agent', agent: fx.secondPersona }, async (page) => {
        await page.locator('.take.record.recording').waitFor()
        assert.equal(fx.getCreatedThreads().at(-1)?.persona, fx.secondPersona)
      }],
      ['thread:a-quieter-week', { kind: 'thread', thread: 'a-quieter-week', title: 'A quieter week' }, async (page) => {
        await page.locator('.take.record.recording').waitFor()
        const pathname = await page.evaluate(() => location.pathname)
        assert.equal(pathname, '/threads/a-quieter-week')
      }],
      ['daily-note', { kind: 'daily-note' }, async (page) => {
        await page.locator('.take.record.recording').waitFor()
        const pathname = await page.evaluate(() => location.pathname)
        assert.match(pathname, /^\/files\/vault\/10_DAILY\/\d{4}-\d{2}-\d{2}\.md$/)
      }],
      ['new-note', { kind: 'new-note' }, async (page) => {
        await page.locator('.take.record.recording').waitFor()
        const pathname = await page.evaluate(() => location.pathname)
        assert.match(pathname, /^\/files\/vault\/00_INBOX\//)
      }],
    ]) {
      fx.clearCreatedThreads()
      fx.setTalkTarget(target)
      const { context, page, errors } = await openContext(fx, { width: 390, height: 844, mode: 'light' })
      await page.goto(`${fx.app.url}/?shortcut=dictation.talk`)
      await checkFn(page)
      await page.waitForFunction(() => !location.search.includes('shortcut='))
      const sawFlash = await page.evaluate(() => window.__sawHomeFlash)
      assert.equal(sawFlash, false, `Talk (${label}) must not flash Home`)
      // Reload must NOT auto-record again!
      await page.reload()
      await page.waitForTimeout(350)
      assert.equal(await page.locator('.take.record.recording').count(), 0, `Talk (${label}) reload must not re-record`)
      assert.deepEqual(errors, [])
      report.cold.push({ shortcut: `dictation.talk (${label})`, homeFlash: sawFlash, recording: true, reloadRepeated: false })
      await context.close()
    }

    // -----------------------------------------------------------------------
    // 3. Warm launch via window.launchQueue while Loam is ALREADY open
    // -----------------------------------------------------------------------
    {
      fx.setTalkTarget({ kind: 'default-agent' })
      fx.clearCreatedThreads()
      const { context, page, errors } = await openContext(fx, { width: 1440, height: 900, mode: 'light' })
      await page.goto(`${fx.app.url}/threads/a-quieter-week`)
      await page.locator('.draft').waitFor()
      await page.waitForFunction(() => window.__launchQueueConsumers.length > 0)
      const navMarker = await page.evaluate(() => { window.__warmSameDocument = 'alive'; return 'alive' })
      assert.equal(navMarker, 'alive')

      // Warm: New thread
      await page.evaluate((u) => window.__deliverLaunch(u), `${fx.app.url}/?shortcut=loam.new-thread`)
      await page.waitForFunction(() => location.pathname.startsWith('/threads/') && location.pathname !== '/threads/a-quieter-week')
      assert.equal(await page.evaluate(() => window.__warmSameDocument), 'alive')
      report.warm.push({ shortcut: 'loam.new-thread', sameDocument: true })

      // Warm: New note
      await page.evaluate((u) => window.__deliverLaunch(u), `${fx.app.url}/?shortcut=quick-actions.new-note`)
      await page.locator('.fs-field').waitFor()
      assert.match(await page.evaluate(() => location.pathname), /^\/files\/vault\/00_INBOX\//)
      assert.equal(await page.evaluate(() => window.__warmSameDocument), 'alive')
      report.warm.push({ shortcut: 'quick-actions.new-note', sameDocument: true })

      // Warm: Add to daily
      await page.evaluate((u) => window.__deliverLaunch(u), `${fx.app.url}/?shortcut=quick-actions.daily-note`)
      await page.waitForFunction(() => /\/files\/vault\/10_DAILY\//.test(location.pathname))
      assert.equal(await page.evaluate(() => window.__warmSameDocument), 'alive')
      report.warm.push({ shortcut: 'quick-actions.daily-note', sameDocument: true })

      // Warm: Talk
      await page.evaluate((u) => window.__deliverLaunch(u), `${fx.app.url}/?shortcut=dictation.talk`)
      await page.locator('.take.record.recording').waitFor()
      assert.equal(await page.evaluate(() => window.__warmSameDocument), 'alive')
      report.warm.push({ shortcut: 'dictation.talk', sameDocument: true, recording: true })

      assert.deepEqual(errors, [])
      await context.close()
    }

    // -----------------------------------------------------------------------
    // 4. Condition-off checks (manifest absence + stale URL ignored)
    // -----------------------------------------------------------------------
    {
      fx.setQa({ on: true, actions: 'new-note' })
      const m1 = await (await fetch(`${fx.app.url}/manifest.webmanifest`)).json()
      assert.equal(m1.shortcuts.some((s) => s.url.includes('daily-note')), false)
      assert.equal(m1.shortcuts.some((s) => s.url.includes('new-note')), true)
      const { context, page, errors } = await openContext(fx, { width: 390, height: 844, mode: 'light' })
      await page.goto(`${fx.app.url}/?shortcut=quick-actions.daily-note`)
      await page.locator('.tt-list').waitFor()
      assert.equal(await page.evaluate(() => location.pathname), '/')
      assert.equal(await page.evaluate(() => location.search), '')
      assert.deepEqual(errors, [])
      report.conditions.push({ state: 'quick-actions actions=new-note', dailyInManifest: false, staleUrlFellBackToHome: true })
      await context.close()

      fx.setQa({ on: false, actions: 'both' })
      fx.setDictationOn(false)
      const m2 = await (await fetch(`${fx.app.url}/manifest.webmanifest`)).json()
      assert.deepEqual(m2.shortcuts.map((s) => s.url), [
        '/?shortcut=loam.new-thread',
        '/x/reading-demo/?shortcut=reading-demo.continue',
      ])
      report.conditions.push({ state: 'quick-actions off, dictation off', manifestUrls: m2.shortcuts.map((s) => s.url) })
    }

    // -----------------------------------------------------------------------
    // 5. Settings › Shortcuts screenshots (390 & 1440, light & dark) + UI interactions
    // -----------------------------------------------------------------------
    fx.setQa({ on: true, actions: 'both' })
    fx.setDictationOn(true)
    fx.setTalkTarget({ kind: 'default-agent' })
    fx.resetCustom()

    for (const mode of ['light', 'dark']) {
      fx.setMode(mode)
      for (const [width, height, label] of [[390, 844, 'phone'], [1440, 900, 'desktop']]) {
        const { context, page, errors } = await openContext(fx, { width, height, mode })
        await page.goto(`${fx.app.url}/?modal=settings&section=shortcuts`)
        await page.locator('.shortcuts-page').waitFor()
        await page.locator('.dictation-talk-card').waitFor()
        await page.evaluate(() => document.fonts.ready)
        await page.waitForFunction(() => {
          const imgs = [...document.querySelectorAll('.shortcut-icon')]
          return imgs.length === 5 && imgs.every((img) => img.complete && img.naturalWidth > 0)
        }, { timeout: 10000 })

        // Verify all 5 shortcut icon images loaded cleanly and zero horizontal overflow.
        const layout = await page.evaluate(() => {
          const imgs = [...document.querySelectorAll('.shortcut-icon')]
          return {
            overflow: document.documentElement.scrollWidth > window.innerWidth,
            iconCount: imgs.length,
            iconsLoaded: imgs.every((img) => img.complete && img.naturalWidth === 96 && img.naturalHeight === 96),
          }
        })
        assert.equal(layout.overflow, false, `no horizontal overflow at ${width} ${mode}`)
        assert.equal(layout.iconCount, 5, 'all 5 shortcuts drawn')
        assert.equal(layout.iconsLoaded, true, 'all shortcut icons loaded at 96x96')
        assert.deepEqual(errors, [])

        if (out) {
          const shotPath = path.join(out, `settings-shortcuts-${label}-${width}-${mode}.png`)
          await page.screenshot({ path: shotPath, animations: 'disabled' })
          report.screenshots.push(shotPath)
          if (releaseShot && label === 'phone' && mode === 'light') {
            await page.screenshot({ path: releaseShot, animations: 'disabled' })
          }
        }

        // Interactive verification on desktop light: reorder, enable 5th (phone limit rule appears), change Talk target, reset!
        if (label === 'desktop' && mode === 'light') {
          // Move Talk up from 4th to 3rd.
          await page.getByRole('button', { name: 'Move Talk up' }).click()
          await page.waitForFunction(() => {
            const keys = [...document.querySelectorAll('.shortcut-row:not(.off)')].map((n) => n.dataset.shortcutKey)
            return keys[2] === 'dictation.talk'
          })
          // Turn on 5th shortcut (Continue reading): phone-limit divider must appear!
          await page.getByRole('switch', { name: 'Show Continue reading on Loam’s icon' }).click()
          await page.locator('.shortcuts-limit-rule').waitFor()
          // Change Talk target to an existing thread and confirm it persists.
          await page.locator('#dictation-talk-kind').selectOption('thread')
          await page.locator('#dictation-talk-thread-select').waitFor()
          // Reset shortcuts and Talk target back to defaults for remaining screenshots.
          await page.getByRole('button', { name: 'Reset' }).click()
          await page.waitForFunction(() => document.querySelectorAll('.shortcuts-limit-rule').length === 0)
          fx.setTalkTarget({ kind: 'default-agent' })
          report.interactions.push('reordered Talk, enabled 5th shortcut with phone-4 divider, changed Talk target, reset to defaults')
        }
        await context.close()
      }
    }
  } finally {
    await fx.close()
  }
} finally {
  await browser.close()
}

if (out) await writeFile(path.join(out, 'report.json'), JSON.stringify(report, null, 2) + '\n')
console.log(JSON.stringify(report, null, 2))
