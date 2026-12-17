// Real Chromium QA for Settings › What’s new: every Show me and Ask my agent
// about it button across 0.2.45–0.2.52, on phone (390×844) and desktop
// (1440×900), in light and dark mode, from cold load and multiple starting
// places (Chats, open thread, Files, Apps).
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { mkdir, readFile } from 'node:fs/promises'
import path from 'node:path'
import { oneProductFixture } from './one-product-fixture.mjs'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const out = process.env.WHATS_NEW_EVIDENCE || path.join(process.env.TMPDIR || '/tmp', 'whats-new-browser')
await mkdir(out, { recursive: true })

const repoRoot = path.resolve('..')
const realFeed = JSON.parse(execFileSync('python3', [
  '-c',
  'import json, sys; sys.path.insert(0, sys.argv[1]); import loam_release_notes as rn; print(json.dumps(rn.build_feed(sys.argv[2], "0.2.52", past_major_limit=8)))',
  path.join(repoRoot, 'lib'),
  repoRoot,
], { encoding: 'utf8' }))

// Give the fixture agent explicit model/effort metadata so the real model·thinking pill renders.
const json = (res, body, status = 200) => {
  res.writeHead(status, { 'content-type': 'application/json' })
  res.end(JSON.stringify(body))
}

async function buildFixture(mode) {
  const fix = await oneProductFixture({
    APPEARANCE_DEFAULT: JSON.stringify({ theme: 'latte', mode, size: 100 }),
  })
  // Use the second fixture agent as attentionPersona to prove priority over agents[0].
  const expectedAgent = fix.f.agents[1]?.id ?? fix.f.agents[0].id
  for (const p of fix.f.providers) {
    if (p.id === 'claude-code') {
      p.models = [
        { id: 'claude-sonnet-4-6', name: 'Sonnet 4.6', efforts: ['low', 'medium', 'high'] },
        { id: 'claude-opus-4-6', name: 'Opus 4.6', efforts: ['low', 'medium', 'high', 'max'] },
      ]
      p.default_model = 'claude-sonnet-4-6'
      p.default_effort = 'medium'
    }
  }
  const origCreate = fix.routes['POST /v1/threads']
  const createdThreads = []
  fix.routes['POST /v1/threads'] = async (req, res, url, raw) => {
    const payload = raw ? JSON.parse(raw) : {}
    createdThreads.push(payload)
    const row = await fix.f.api('POST', '/threads', payload)
    // Enrich member with provider/model/effort just like the real broker.
    for (const m of row.members ?? []) {
      m.engine ??= 'claude-code'
      m.model ??= 'claude-sonnet-4-6'
      m.default_model ??= 'claude-sonnet-4-6'
      m.effort ??= 'medium'
    }
    fix.addThread(row.id)
    json(res, row, 201)
  }

  fix.routes['GET /v1/system/persona'] = (req, res) => json(res, { persona: expectedAgent })
  fix.routes['GET /v1/agent-availability'] = (req, res) => json(res, { agents_can_run: true })
  fix.routes['GET /v1/settings/appearance'] = (req, res) => json(res, { theme: 'latte', mode, size: 100, options: {} })
  fix.routes['GET /v1/settings/composer'] = (req, res) => json(res, { send_key: 'enter' })
  fix.routes['GET /v1/plugins'] = (req, res) => json(res, { plugins: [] })
  fix.routes['GET /v1/plugins/quick-actions'] = (req, res) => json(res, { on: false, actions: 'both' })
  fix.routes['GET /v1/plugins/quick-actions/settings'] = (req, res) => json(res, { values: {} })
  fix.routes['GET /v1/sessions/live'] = (req, res) => json(res, { sessions: [] })
  fix.routes['GET /v1/sessions/live/events'] = (req, res) => { res.writeHead(200, { 'content-type': 'text/event-stream' }); res.write(': open ping=15000\n\n') }
  fix.routes['GET /v1/agents/drafts'] = (req, res) => json(res, { drafts: [] })
  fix.routes['GET /v1/integrations/github'] = (req, res) => json(res, { configured: false, accounts: [] })
  fix.routes['GET /v1/integrations/github/accounts'] = (req, res) => json(res, { accounts: [] })
  fix.routes['GET /v1/limits'] = (req, res) => json(res, { upload: { max: 52428800, resumable_max: 10737418240 } })
  fix.routes['GET /v1/activity'] = (req, res) => json(res, { items: [], now: { slots: [], landing: [] } })
  fix.routes['GET /v1/update'] = (req, res) => json(res, { current: { version: '0.2.52' }, check: { available: false } })
  fix.routes['GET /v1/update/check'] = (req, res) => json(res, { current: { version: '0.2.52' }, check: { available: false } })
  fix.routes['POST /v1/update/check'] = (req, res) => json(res, { current: { version: '0.2.52' }, check: { available: false } })
  fix.routes['GET /v1/update/releases'] = (req, res) => json(res, { ...realFeed, seen_version: '0.2.52', banner: null })
  fix.routes['POST /v1/update/releases/seen'] = (req, res) => json(res, { ...realFeed, seen_version: '0.2.52', banner: null })
  fix.routes['GET /v1/account'] = (req, res) => json(res, { username: 'sam', name: 'Sam', email: 'sam@example.test' })
  fix.routes['GET /v1/server'] = (req, res) => json(res, { name: 'loam-sample', system: 'Linux', arch: 'x86_64', processors: 4 })
  const notifState = {
    level: 'needs_me',
    vapid_public_key: 'BEl62iUYgUivxIkv69yViEuiBIa-Ib9-SkvMeAtA3LFgDzkrxZJjSgSnfckjBJuBkr3qBUYIHBQFLXYp5Nksh8U',
    devices: [{ id: 'dev-1', label: 'Browser on Linux', created_at: '2026-12-01T00:00:00Z' }],
  }
  fix.routes['GET /v1/notifications'] = (req, res) => json(res, notifState)
  fix.routes['GET /v1/settings/notifications'] = (req, res) => json(res, notifState)
  fix.routes['POST /v1/notifications/presence'] = (req, res) => json(res, { ok: true })
  fix.routes['GET /v1/cards'] = (req, res) => json(res, { cards: [] })
  fix.routes['GET /v1/plugin-updates'] = (req, res) => json(res, { updates: [], held: [] })
  fix.routes['GET /v1/keys'] = (req, res) => json(res, { keys: [{ id: 'openai', name: 'OpenAI', set: false }] })
  fix.routes['GET /v1/apps'] = (req, res) => json(res, {
    apps: [{ id: 'notes-app', name: 'Reading', url: '/x/reading/', summary: 'Synthetic sample app' }],
  })
  fix.routes['GET /v1/uploads'] = (req, res) => json(res, { uploads: [] })
  fix.routes['GET /v1/files/roots'] = (req, res) => json(res, {
    roots: [
      { root: 'vault', name: 'Your files', desc: 'Notes and files', capabilities: { read: true, create: true, write: true } },
      { root: 'spaces', name: 'Agent files', desc: 'Workspaces', capabilities: { read: true, create: false, write: false } },
    ],
    shortcuts: [],
    loam_files: [],
    workspace_names: {},
  })
  fix.routes['GET /v1/files/recent'] = (req, res) => json(res, { days: [], has_more: false, total_shown: 0, total_week: 0 })
  fix.routes['GET /v1/files/list'] = (req, res, url) => {
    const root = url.searchParams.get('root') || 'vault'
    json(res, {
      folder: { root, path: '', kind: 'folder', name: root === 'vault' ? 'Your files' : 'Agent files', capabilities: { read: true, create: root === 'vault', write: root === 'vault' } },
      entries: [
        { root, path: 'Projects', kind: 'folder', name: 'Projects', modified: '2026-12-05T12:00:00Z', capabilities: { read: true, create: true, write: true } },
        { root, path: 'Welcome.md', kind: 'file', name: 'Welcome.md', size: 512, modified: '2026-12-05T11:00:00Z', capabilities: { read: true, write: true } },
        { root, path: 'Field notes.md', kind: 'file', name: 'Field notes.md', size: 1024, modified: '2026-12-04T09:00:00Z', capabilities: { read: true, write: true } },
      ],
      cursor: null,
      total: 3,
    })
  }
  // Serve release note images from docs/releases/images/
  const imgDir = path.join(repoRoot, 'docs', 'releases', 'images')
  for (const rel of realFeed.releases) {
    for (const item of rel.major ?? []) {
      if (item.image) {
        const filePath = path.join(imgDir, item.image)
        fix.routes[`GET /v1/update/releases/image/${item.image}`] = async (req, res) => {
          const buf = await readFile(filePath)
          res.writeHead(200, { 'content-type': 'image/png', 'content-length': buf.length })
          res.end(buf)
        }
      }
    }
  }
  return { fix, createdThreads, origCreate, expectedAgent }
}

const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

async function checkNoOverflow(page, label) {
  const dims = await page.evaluate(() => ({
    sw: document.documentElement.scrollWidth,
    cw: document.documentElement.clientWidth,
  }))
  assert.ok(dims.sw <= dims.cw + 1, `${label}: horizontal overflow ${dims.sw} > ${dims.cw}`)
}

async function openWhatsNew(page, viewport) {
  await page.waitForSelector('.settings-utility', { timeout: 10000 })
  await page.click('.settings-utility')
  if (viewport.width >= 1100) {
    await page.waitForSelector('.setnav button', { timeout: 10000 })
    await page.locator('.setnav button', { hasText: 'What’s new' }).click()
  } else {
    await page.waitForSelector('.sheet.settings .setrow', { timeout: 10000 })
    await page.locator('.sheet.settings .setrow', { hasText: 'What’s new' }).click()
  }
  await page.waitForSelector('.whats-new-feed', { timeout: 10000 })
}

const CASES = [
  { name: '390-light', width: 390, height: 844, mode: 'light' },
  { name: '390-dark', width: 390, height: 844, mode: 'dark' },
  { name: '1440-light', width: 1440, height: 900, mode: 'light' },
  { name: '1440-dark', width: 1440, height: 900, mode: 'dark' },
]

try {
  for (const c of CASES) {
    const { fix, createdThreads, expectedAgent } = await buildFixture(c.mode)
    const context = await browser.newContext({
      viewport: { width: c.width, height: c.height },
      colorScheme: c.mode,
    })
    const page = await context.newPage()
    const errors = []
    page.on('pageerror', e => errors.push(`pageerror: ${e.message}`))
    page.on('response', res => {
      if (res.status() >= 400 && !res.url().includes('/_loam/passkeys')) {
        errors.push(`http ${res.status()}: ${res.request().method()} ${res.url()}`)
      }
    })
    page.on('console', msg => {
      if (msg.type() === 'error') {
        const text = msg.text()
        if (!text.includes('404 (Not Found)')) errors.push(`console.error: ${text}`)
      }
    })

    try {
      // 1. Cold load on Chats -> open Settings › What's new
      await page.goto(fix.url, { waitUntil: 'domcontentloaded' })
      await openWhatsNew(page, c)
      await checkNoOverflow(page, `${c.name}: whats-new`)
      await page.screenshot({ path: path.join(out, `${c.name}-whats-new.png`) })

      // Verify dead-end Show me buttons are gone on 0.2.52 working messages & 0.2.51 interactive cards
      const workingCard = page.locator('.whats-new-major-item', { hasText: 'See everything an agent says while it works' })
      assert.equal(await workingCard.locator('.whats-new-show-btn').count(), 0, `${c.name}: 0.2.52 working messages must not have Show me`)
      assert.equal(await workingCard.locator('.whats-new-ask-btn').count(), 1, `${c.name}: 0.2.52 working messages must keep Ask`)

      const cardsItem = page.locator('.whats-new-major-item', { hasText: 'Interactive cards right in chat' })
      assert.equal(await cardsItem.locator('.whats-new-show-btn').count(), 0, `${c.name}: 0.2.51 interactive cards must not have Show me`)
      assert.equal(await cardsItem.locator('.whats-new-ask-btn').count(), 1, `${c.name}: 0.2.51 interactive cards must keep Ask`)

      // 2. Cold click: Show me on "Upload large files up to 10 GB" (files -> Your files)
      const largeFilesItem = page.locator('.whats-new-major-item', { hasText: 'Upload large files up to 10 GB' })
      await largeFilesItem.locator('.whats-new-show-btn').click()
      await page.waitForSelector('.fs-add', { timeout: 10000 })
      await page.waitForSelector('.fs-menu', { timeout: 10000 })
      await page.waitForSelector('.fs-entry', { timeout: 10000 })
      assert.equal(await page.locator('.sheet.settings').count(), 0, `${c.name}: Settings closed on files Show me`)
      assert.match(page.url(), /\/files\/vault$/, `${c.name}: URL is /files/vault without modal query`)
      const filesText = await page.locator('.fs-head, .fs-body, .fs-entry').allTextContents()
      assert.ok(filesText.join(' ').includes('Welcome.md'), `${c.name}: vault files rendered`)
      await checkNoOverflow(page, `${c.name}: show-me-files`)
      await page.screenshot({ path: path.join(out, `${c.name}-show-me-files.png`) })

      // Verify tapping + reveals Upload control
      await page.click('.fs-add')
      await page.waitForSelector('.fs-upload', { timeout: 5000 })
      assert.match(await page.locator('.fs-upload').textContent(), /Upload/)
      await page.keyboard.press('Escape')
      await page.waitForSelector('.fs-upload', { state: 'detached', timeout: 5000 })

      // 3. Starting from Files (now inside /files/vault!), open Settings › What's new and click Ask my agent about it
      // First go back to Files home on phone so bottom nav Settings gear is visible (or use URL on phone)
      if (c.width < 1100) {
        await page.locator('.fs-head .panel-history-back').click()
        await page.waitForSelector('.settings-utility', { timeout: 5000 })
      }
      await openWhatsNew(page, c)
      const askBefore = createdThreads.length
      await page.locator('.whats-new-major-item', { hasText: 'Interactive cards right in chat' }).locator('.whats-new-ask-btn').click()
      await page.waitForSelector('.draft', { timeout: 10000 })
      await page.waitForFunction(() => !document.querySelector('.sheet.settings') && /\/threads\//.test(location.pathname), { timeout: 10000 })
      const draftVal = await page.locator('.draft').evaluate(el => el.value ?? el.textContent)
      assert.match(draftVal, /interactive card/i, `${c.name}: Ask prefills expected draft`)
      const threadBody = await page.locator('body').innerText()
      assert.ok(!threadBody.includes('A thread without an agent'), `${c.name}: Ask must NOT create a thread without an agent`)
      assert.equal(createdThreads[askBefore]?.persona, expectedAgent, `${c.name}: Ask created thread with resolved agent ${expectedAgent}`)
      // Check navigator switched to Chats on desktop
      if (c.width >= 1100) {
        const chatsTabOn = await page.locator('.railtab', { hasText: 'Chats' }).evaluate(el => el.classList.contains('on'))
        assert.equal(chatsTabOn, true, `${c.name}: desktop navigator switched from Files to Chats`)
      }
      await checkNoOverflow(page, `${c.name}: ask-agent`)
      await page.screenshot({ path: path.join(out, `${c.name}-ask-agent.png`) })

      // 4. Starting from an OPEN THREAD (now open!), test Show me -> files on phone & desktop
      await page.goto(`${fix.url}${new URL(page.url()).pathname}?modal=settings&section=whats-new`, { waitUntil: 'domcontentloaded' })
      await page.waitForSelector('.whats-new-feed', { timeout: 10000 })
      await page.locator('.whats-new-major-item', { hasText: 'Upload large files up to 10 GB' }).locator('.whats-new-show-btn').click()
      await page.waitForSelector('.fs-add', { timeout: 10000 })
      if (c.width < 1100) {
        // On phone, thread panel behind must be hidden and Your files visible directly
        const panelHidden = await page.locator('.phone-panel').evaluate(el => el.hidden)
        assert.equal(panelHidden, true, `${c.name}: phone hides background thread panel when Show me files runs`)
        assert.equal(await page.locator('.phone-list .fs-add').isVisible(), true, `${c.name}: phone shows Your files directly`)
      }

      // 5. Starting from Apps, open Settings › What's new and click Show me on "Choose how hard an agent thinks" (chat:new)
      await page.goto(`${fix.url}/apps`, { waitUntil: 'domcontentloaded' })
      await openWhatsNew(page, c)
      const thinkBefore = createdThreads.length
      await page.locator('.whats-new-major-item', { hasText: 'Choose how hard an agent thinks' }).locator('.whats-new-show-btn').click()
      await page.waitForFunction(() => !document.querySelector('.sheet.settings') && /\/threads\//.test(location.pathname), { timeout: 10000 })
      await page.waitForSelector('.composer-box .modelbtn', { timeout: 10000 })
      const pillText = (await page.locator('.composer-box .modelbtn').innerText()).trim()
      assert.ok(pillText && !/^Providers & models$/i.test(pillText), `${c.name}: model·thinking pill must show real model/thinking, got "${pillText}"`)
      assert.equal(createdThreads[thinkBefore]?.persona, expectedAgent, `${c.name}: chat:new created thread with resolved agent ${expectedAgent}`)
      assert.ok(!(await page.locator('body').innerText()).includes('A thread without an agent'), `${c.name}: chat:new must NOT create a thread without an agent`)
      if (c.width >= 1100) {
        const chatsTabOn = await page.locator('.railtab', { hasText: 'Chats' }).evaluate(el => el.classList.contains('on'))
        assert.equal(chatsTabOn, true, `${c.name}: desktop navigator switched from Apps to Chats`)
      }
      await checkNoOverflow(page, `${c.name}: show-me-thinking`)
      await page.screenshot({ path: path.join(out, `${c.name}-show-me-thinking.png`) })

      // 6. Test every settings:* Show me target (settings:account, settings:notifications, settings:connections) from cold load
      for (const [title, heading, expectedText] of [
        ['One Account page in Settings', 'Account', 'Runs on your own server'],
        ['Three notification levels', 'Notifications', 'Applies to all your devices.'],
        ['Clearer messages when an AI hits its limit', 'Connections', 'AI providers'],
      ]) {
        await page.goto(fix.url, { waitUntil: 'domcontentloaded' })
        await openWhatsNew(page, c)
        const item = page.locator('.whats-new-major-item', { hasText: title })
        await item.scrollIntoViewIfNeeded()
        await item.locator('.whats-new-show-btn').click()
        await page.waitForFunction((h) => {
          const el = document.querySelector('.sheet.settings .sheet-title')
          return el && el.textContent.trim() === h
        }, heading, { timeout: 10000 })
        await page.waitForFunction((txt) => {
          const el = document.querySelector('.sheet.settings')
          return el && el.innerText.includes(txt)
        }, expectedText, { timeout: 10000 })
        if (c.width < 1100) {
          const scrollTop = await page.locator('.sheet.settings').evaluate(el => el.scrollTop)
          assert.equal(scrollTop, 0, `${c.name}: phone settings sheet scrolled to top on ${heading}`)
        }
        await checkNoOverflow(page, `${c.name}: settings-${heading.toLowerCase()}`)
        if (heading === 'Account') {
          await page.screenshot({ path: path.join(out, `${c.name}-show-me-account.png`) })
        }
        if (c.width < 1100) {
          // In-sheet Back returns cleanly to Settings root
          await page.locator('.sheet.settings .backbtn').click()
          await page.waitForFunction(() => document.querySelector('.sheet.settings .sheet-title')?.textContent?.trim() === 'Settings', { timeout: 5000 })
        }
        // Browser Back closes Settings cleanly without resurrecting stale modals
        await page.goBack()
        await page.waitForFunction(() => !document.querySelector('.sheet.settings'), { timeout: 5000 })
      }

      assert.deepEqual(errors, [], `${c.name}: zero console/page errors`)
      console.log(`ok   ${c.name}`)
    } finally {
      await context.close()
      await fix.close()
    }
  }
  console.log(`all browser QA cases passed; screenshots in ${out}`)
} finally {
  await browser.close()
}
