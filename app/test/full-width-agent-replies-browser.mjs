// Browser regression test and before/after captures for full-width agent
// replies in the chat column (.msgcol, 760px on desktop; full width on phone).
//
// Verifies:
// - Agent reply prose (paragraphs, bullet list, blockquote, hr, headings,
//   intermediary text, expanded .tt-step-said) fills the full width of .msgcol
//   and aligns cleanly with the reply action footer (including speaker icon),
//   tables, code blocks, and the composer.
// - Owner bubble (.say.user) stays right-aligned with .line.right left inset.
// - Read & reply journey (no phone tab bar inside open chat, send message).
// - Desktop panels journey (1440: chat open -> browse Files -> open file -> back).
// - Zero horizontal overflow and zero page errors across Latte & Plain,
//   phone (390x844) & desktop (1440x900), light & dark.
//
// Run from app/:
//   LOAM_PLAYWRIGHT=/path/to/playwright-core/index.mjs \
//   LOAM_CHROME=/usr/bin/chromium-headless-shell \
//   FULL_WIDTH_EVIDENCE=docs/evidence/full-width-agent-replies \
//   node test/full-width-agent-replies-browser.mjs
//
// Pass FULL_WIDTH_BASELINE=1 before the CSS change to capture baseline shots.
import assert from 'node:assert/strict'
import { mkdir, readdir, readFile, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { oneProductFixture } from './one-product-fixture.mjs'
import { filesHost } from './files-host.js'
import { row, listAnswer, readAnswer } from './fixtures/files-contract.js'
import { shippedPlugins } from '../src/shipped-plugins.js'
import { audioRows } from './audio-plugins.mjs'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const out = process.env.FULL_WIDTH_EVIDENCE
const baseline = process.env.FULL_WIDTH_BASELINE === '1'
if (out) await mkdir(out, { recursive: true })

const at = '2026-12-08T18:00:00Z'
const threadId = 'a-quieter-week'

const ownerQuestion = 'Can you pull together the spring garden notes for this week and highlight what we should tackle first before the rain arrives?'

const interimNote = 'I checked the bed notes from last month and cross-referenced the frost dates so the first pass stays realistic for a single afternoon.'

const stepSaidNote = 'Comparing the north trellis layout with last season’s harvest log shows the early greens need full morning exposure before taller stems fill in.'

const mainReplyMd = [
  'The garden plan looks balanced, and most of the heavy lifting can wait until the ground dries out later in the week. Splitting the planting into two calm passes lets you see where the afternoon shade actually falls before committing the taller rows.',
  '',
  'Once the paths are marked out, everything else becomes much easier to place. Leaving steady room between the taller stems keeps airflow moving and makes harvesting quick without stepping into the damp soil.',
  '',
  '- Clear the winter mulch from the raised frames and check the corner joints before adding fresh compost along the east border.',
  '- Sow the snap peas along the north trellis where they will catch early light without casting shade over the shorter greens.',
  '- Label each row with the date and variety in `garden/notes.md` so germination rates are easy to compare next spring.',
].join('\n')

const blocksReplyMd = [
  '## Schedule and bed layout',
  '',
  'Keep the irrigation timer on the spring schedule (`zone-east` and `zone-south`) until night temperatures stay reliably above twelve degrees across the valley:',
  '',
  '> Keep the beds half-empty in week one. A garden always looks sparse on planting day and crowded six weeks later.',
  '',
  '```ini',
  '[schedule]',
  'zone_east = Tue,Fri 06:30 18m',
  'zone_south = Tue,Fri 06:50 14m',
  '```',
  '',
  '---',
  '',
  '| Bed | Exposure | First planting |',
  '| --- | --- | --- |',
  '| East raised | Morning sun | Basil, parsley, lettuce |',
  '| North trellis | Bright indirect | Snap peas, sweet peas |',
  '| South border | Full sun | Tomatoes, rosemary |',
].join('\n')

const previewNoteMd = [
  '# Spring garden notes',
  '',
  'A quiet reference note kept in Files so markdown preview typography stays steady.',
  '',
  '## Checklist',
  '',
  '- Check the east tap washer.',
  '- Refresh compost in the raised frames.',
].join('\n')

const baseMessages = [
  { id: 'm1', author: 'you', kind: 'message', at, text: ownerQuestion },
  {
    id: 'm2',
    author: 'sprout',
    kind: 'message',
    at,
    engine: 'claude-code',
    model: 'claude-sonnet-4-6',
    did: [],
    text: mainReplyMd,
  },
  {
    id: 'm3',
    author: 'sprout',
    kind: 'message',
    at,
    engine: 'claude-code',
    model: 'claude-sonnet-4-6',
    text: blocksReplyMd,
    segments: [
      {
        did: [
          { label: 'Read garden/notes.md' },
          { kind: 'said', text: stepSaidNote, label: stepSaidNote },
          { label: 'Checked seasonal frost table' },
        ],
      },
      { text: interimNote },
      { did: [{ label: 'Reviewed bed dimensions' }] },
    ],
    did: [
      { label: 'Read garden/notes.md' },
      { kind: 'said', text: stepSaidNote, label: stepSaidNote },
      { label: 'Checked seasonal frost table' },
      { kind: 'said', text: interimNote, label: interimNote },
      { label: 'Reviewed bed dimensions' },
    ],
  },
]

const metrics = []
const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  headless: true,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

async function runCase({ width, mode, theme = 'latte', capture = false }) {
  const wide = width === 1440
  const app = await oneProductFixture()
  const record = await app.f.api('GET', `/threads/${threadId}`)
  record.thread.unread = 0
  const messages = structuredClone(baseMessages)
  const json = (res, body, status = 200) => { res.writeHead(status, { 'content-type': 'application/json' }); res.end(JSON.stringify(body)) }
  Object.assign(app.routes, filesHost().routes)
  app.routes['GET /v1/files/stat'] = (req, res, url) => json(res, row('vault', url.searchParams.get('path') || 'Plan.md'))
  app.routes['GET /v1/files/list'] = (req, res) => json(res, listAnswer(row('vault', ''), [row('vault', 'Plan.md')]))
  app.routes['GET /v1/files/read'] = (req, res) => json(res, readAnswer(row('vault', 'Plan.md'), previewNoteMd, 'sha256:garden-fixture'))
  app.routes[`GET /v1/threads/${threadId}`] = (req, res) => json(res, { ...record, messages, has_more: false, turn: null, turns: [] })
  app.routes[`GET /v1/threads/${threadId}/steps`] = (req, res) => json(res, { error: 'No full record' }, 404)
  const handleSend = (req, res, url, raw) => {
    const body = raw ? JSON.parse(raw) : {}
    const msg = { id: `m-sent-${messages.length + 1}`, author: 'you', kind: 'message', at, text: body.text || '' }
    messages.push(msg)
    app.emit(threadId, { type: 'message.done', message: msg })
    json(res, { message: msg }, 201)
  }
  app.routes[`POST /v1/threads/${threadId}/messages`] = handleSend
  app.routes[`PUT /v1/threads/${threadId}/messages`] = handleSend
  const appearance = { theme, mode, size: 100, options: {} }
  app.routes['GET /v1/settings/appearance'] = (req, res) => json(res, { phone: appearance, desktop: appearance })
  const shipped = await shippedPlugins(path.resolve('public'))
  const audio = await audioRows()
  const plugins = [...shipped.filter((p) => !audio.some((a) => a.id === p.id)), ...audio]
  app.routes['GET /v1/plugins'] = (req, res) => json(res, { plugins })
  for (const plugin of ['dictation', 'read-aloud']) {
    for (const file of await readdir(`../plugins/_listed/${plugin}/page`)) {
      app.routes[`GET /v1/plugins/${plugin}/files/page/${file}`] = async (req, res) => {
        res.writeHead(200, { 'content-type': file.endsWith('.css') ? 'text/css' : 'text/javascript', 'cache-control': 'no-store' })
        res.end(await readFile(`../plugins/_listed/${plugin}/page/${file}`))
      }
    }
  }

  const context = await browser.newContext({
    viewport: { width, height: wide ? 900 : 844 },
    colorScheme: mode,
    isMobile: !wide,
    hasTouch: !wide,
    reducedMotion: 'reduce',
  })
  // Enable read-aloud speech status so the speaker icon renders in the action footer.
  await context.route('**/api/health', (route) => route.fulfill({ json: { configured: true, ok: true, speech: true } }))
  await context.route('**/x/read-aloud/status', (route) => route.fulfill({ json: { speech: true } }))
  await context.route(/\/x\/read-aloud\/speech(?:\/.*)?$/, (route) => {
    const url = new URL(route.request().url())
    if (url.pathname.endsWith('/lookup')) return route.fulfill({ json: { status: 'none' } })
    return route.fulfill({ json: { id: 'a'.repeat(32), status: 'ready', duration_s: 42, url: '/x/read-aloud/speech/' + 'a'.repeat(32) + '/audio.mp3' } })
  })

  const page = await context.newPage()
  const errors = []
  page.setDefaultTimeout(15000)
  page.on('pageerror', (e) => errors.push(e.message))

  const settle = async () => {
    await page.mouse.move(0, 0)
    await page.evaluate(async () => {
      document.activeElement?.blur()
      await document.fonts.ready
      await new Promise(requestAnimationFrame)
      await new Promise(requestAnimationFrame)
    })
    await page.waitForTimeout(200)
  }

  const tag = `${baseline ? 'before' : 'after'}-${theme}-${width}-${mode}`
  try {
    await page.goto(`${app.url}/threads/${threadId}`)
    await page.locator('[data-message-id="m2"]').waitFor()
    await page.locator('[data-message-id="m3"] table').waitFor()
    await settle()

    // Scroll to the very top so user bubble (m1), multi-line agent reply (m2: paragraphs + bullet list + action footer with speaker icon), and composer are framed together.
    await page.locator('.tt-stream').evaluate((pane) => { pane.scrollTop = 0 })
    await page.locator('[data-message-id="m2"] .tt-prose-content p').first().waitFor()
    await page.locator('[data-message-id="m2"] .tt-reply-footer .speakbtn').waitFor()
    await settle()

    if (capture && out) {
      await page.screenshot({ path: path.join(out, `${tag}.png`) })
    }

    // Scroll down to m3 and expand its first step fold so progressive prose and .tt-step-said are mounted too.
    await page.locator('[data-message-id="m3"]').evaluate((node) => {
      const pane = node.closest('.tt-stream')
      if (pane) pane.scrollTop = Math.max(0, pane.scrollTop + node.getBoundingClientRect().top - pane.getBoundingClientRect().top - 16)
    })
    await page.locator('[data-message-id="m3"] .tt-prose-content h2').waitFor()
    await page.locator('[data-message-id="m3"] .fold-head').first().click()
    await page.locator('[data-message-id="m3"] .fold-body .tt-step-said').waitFor()
    await settle()

    const measured = await page.evaluate(() => {
      const overflow = document.documentElement.scrollWidth > innerWidth
      const navVisible = [...document.querySelectorAll('.nav, .navpill, nav[aria-label="Primary"]')].some((el) => {
        const s = getComputedStyle(el)
        const r = el.getBoundingClientRect()
        return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0
      })
      const msgcol = document.querySelector('.msgcol')
      const m1Line = document.querySelector('[data-message-id="m1"] .line.right')
      const m1Bubble = document.querySelector('[data-message-id="m1"] .say.user')
      const m2 = document.querySelector('[data-message-id="m2"]')
      const m2MainSay = [...m2.querySelectorAll('.say.agent')].at(-1)
      const m2P = m2MainSay.querySelector('.tt-prose-content > p')
      const m2Ul = m2MainSay.querySelector('.tt-prose-content > ul')
      const m2Footer = m2.querySelector('.tt-reply-footer')
      const m2Speaker = m2.querySelector('.tt-reply-footer .speakbtn')
      const m3 = document.querySelector('[data-message-id="m3"]')
      const m3Interim = m3.querySelector('.say.agent.tt-interim')
      const m3StepSaid = m3.querySelector('.fold-body .tt-step-said')
      const m3Bq = m3.querySelector('.tt-prose-content > blockquote')
      const m3H2 = m3.querySelector('.tt-prose-content > h2')
      const m3Hr = m3.querySelector('.tt-prose-content > hr')
      const m3Pre = m3.querySelector('.code-frame')
      const m3Table = m3.querySelector('.table-frame')
      const composer = document.querySelector('.composer-box')

      const rect = (el) => {
        if (!el) return null
        const r = el.getBoundingClientRect()
        return { left: +r.left.toFixed(1), right: +r.right.toFixed(1), width: +r.width.toFixed(1), offsetWidth: Math.round(el.offsetWidth) }
      }
      const cs = (el) => el ? getComputedStyle(el) : null

      return {
        overflow,
        navVisible,
        msgcol: rect(msgcol),
        msgcolMaxWidth: cs(msgcol)?.maxWidth,
        userLinePaddingLeft: parseFloat(cs(m1Line)?.paddingLeft || '0'),
        userBubble: rect(m1Bubble),
        p: rect(m2P),
        pMaxWidth: cs(m2P)?.maxWidth,
        ul: rect(m2Ul),
        ulMaxWidth: cs(m2Ul)?.maxWidth,
        blockquote: rect(m3Bq),
        blockquoteMaxWidth: cs(m3Bq)?.maxWidth,
        interimP: rect(m3Interim?.querySelector('.tt-prose-content > p') || m3Interim),
        interimMaxWidth: cs(m3Interim?.querySelector('.tt-prose-content > p') || m3Interim)?.maxWidth,
        stepSaid: rect(m3StepSaid),
        stepSaidMaxWidth: cs(m3StepSaid)?.maxWidth,
        h2: rect(m3H2),
        hr: rect(m3Hr),
        pre: rect(m3Pre),
        table: rect(m3Table),
        footer: rect(m2Footer),
        speaker: rect(m2Speaker),
        composer: rect(composer),
      }
    })

    // QA Journey 1: Reply in chat (type and send, verify clean bubble + zero overflow).
    const draft = page.locator('.draft')
    await draft.click()
    await draft.fill('Sounds good — let us start with the east bed on Saturday.')
    await page.locator('.roundsend').click()
    await page.locator('.say.user', { hasText: 'Sounds good' }).waitFor()
    await settle()
    const overflowAfterSend = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)

    // QA Journey 2 (desktop 1440): chat open -> browse Files -> open file -> back -> chat still clean.
    let panelJourney = null
    if (wide) {
      await page.locator('.rail button', { hasText: 'Files' }).click()
      await page.getByRole('button', { name: /Your files/ }).first().click()
      await page.locator('.fs-entry', { hasText: 'Plan.md' }).waitFor()
      await page.locator('.fs-entry', { hasText: 'Plan.md' }).click()
      await page.locator('.fs-preview.md h1', { hasText: 'Spring garden notes' }).waitFor()
      await settle()
      const overflowInFiles = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)

      // Navigate back to the chat via panel history Back (or Chats rail fallback).
      const backBtn = page.locator('.pane .panel-history-back, .pane button[aria-label="Back"]').first()
      if (await backBtn.isVisible()) {
        await backBtn.click()
      } else {
        await page.locator('.rail button', { hasText: 'Chats' }).click()
      }
      await page.locator('[data-message-id="m2"]').waitFor()
      await page.locator('.tt-stream').evaluate((pane) => { pane.scrollTop = 0 })
      await page.locator('[data-message-id="m2"] .tt-prose-content p').first().waitFor()
      await settle()
      const backCheck = await page.evaluate(() => {
        const msgcol = document.querySelector('.msgcol')
        const p = [...document.querySelectorAll('[data-message-id="m2"] .say.agent')].at(-1)?.querySelector('.tt-prose-content > p')
        return {
          overflow: document.documentElement.scrollWidth > innerWidth,
          msgcolWidth: msgcol ? Math.round(msgcol.offsetWidth) : null,
          pWidth: p ? Math.round(p.offsetWidth) : null,
        }
      })
      panelJourney = { overflowInFiles, ...backCheck }
    }

    metrics.push({ tag, width, mode, theme, ...measured, overflowAfterSend, panelJourney })
    assert.deepEqual(errors, [], `${tag}: page errors`)
    assert.equal(measured.overflow, false, `${tag}: horizontal overflow`)
    assert.equal(overflowAfterSend, false, `${tag}: horizontal overflow after reply`)

    if (!wide) {
      assert.equal(measured.navVisible, false, `${tag}: phone tab bar must be hidden inside open chat`)
    }

    if (!baseline) {
      // .msgcol remains 760px on desktop.
      assert.equal(measured.msgcolMaxWidth, '760px', `${tag}: .msgcol stays max-width: 760px`)
      if (wide) {
        assert.equal(measured.msgcol.offsetWidth, 760, `${tag}: .msgcol desktop width is 760px`)
      }

      // Agent reply prose fills .msgcol edge-to-edge (no 56ch cap).
      assert.equal(measured.pMaxWidth, 'none', `${tag}: paragraph has no max-width cap`)
      assert.equal(measured.ulMaxWidth, 'none', `${tag}: bullet list has no max-width cap`)
      assert.equal(measured.blockquoteMaxWidth, 'none', `${tag}: blockquote has no max-width cap`)
      assert.equal(measured.interimMaxWidth, 'none', `${tag}: interim prose has no max-width cap`)
      assert.equal(measured.stepSaidMaxWidth, 'none', `${tag}: .tt-step-said has no max-width cap`)

      const colRight = measured.msgcol.right
      const colW = measured.msgcol.offsetWidth
      assert.ok(Math.abs(measured.p.offsetWidth - colW) <= 1, `${tag}: paragraph width (${measured.p.offsetWidth}) matches .msgcol (${colW})`)
      assert.ok(Math.abs(measured.p.right - colRight) <= 1.5, `${tag}: paragraph right (${measured.p.right}) aligns with .msgcol right (${colRight})`)
      assert.ok(Math.abs(measured.ul.offsetWidth - colW) <= 1, `${tag}: list width (${measured.ul.offsetWidth}) matches .msgcol (${colW})`)
      assert.ok(Math.abs(measured.blockquote.offsetWidth - colW) <= 1, `${tag}: blockquote width (${measured.blockquote.offsetWidth}) matches .msgcol (${colW})`)
      assert.ok(Math.abs(measured.hr.offsetWidth - colW) <= 1, `${tag}: hr width (${measured.hr.offsetWidth}) matches .msgcol (${colW})`)
      assert.ok(Math.abs(measured.h2.offsetWidth - colW) <= 1, `${tag}: h2 width (${measured.h2.offsetWidth}) matches .msgcol (${colW})`)
      assert.ok(Math.abs(measured.interimP.offsetWidth - colW) <= 1, `${tag}: interim width (${measured.interimP.offsetWidth}) matches .msgcol (${colW})`)
      assert.ok(Math.abs(measured.stepSaid.offsetWidth - colW) <= 2, `${tag}: step-said width (${measured.stepSaid.offsetWidth}) matches .msgcol (${colW})`)

      // Action footer (with speaker icon) & composer align with agent prose right edge.
      assert.ok(measured.speaker && measured.speaker.width > 0, `${tag}: speaker icon present in action footer`)
      assert.ok(Math.abs(measured.footer.right - measured.p.right) <= 1.5, `${tag}: action footer right (${measured.footer.right}) matches prose right (${measured.p.right})`)
      if (wide) {
        assert.ok(Math.abs(measured.composer.right - measured.p.right) <= 1.5, `${tag}: composer right (${measured.composer.right}) matches prose right (${measured.p.right})`)
      }

      // Code block & table stay within column bounds.
      assert.ok(measured.pre.offsetWidth <= colW + 1, `${tag}: code block fits column`)
      assert.ok(measured.table.offsetWidth <= colW + 1, `${tag}: table fits column`)

      // User message stays right-aligned with its 56px left inset untouched.
      assert.equal(measured.userLinePaddingLeft, 56, `${tag}: .line.right keeps 56px left padding`)
      assert.ok(Math.abs(measured.userBubble.right - colRight) <= 1.5, `${tag}: user bubble right (${measured.userBubble.right}) aligns with .msgcol right (${colRight})`)
      assert.ok(measured.userBubble.left > measured.msgcol.left + 40, `${tag}: user bubble stays inset on the left`)

      // Desktop Files panel journey stayed clean.
      if (wide) {
        assert.equal(panelJourney.overflowInFiles, false, `${tag}: no overflow in Files`)
        assert.equal(panelJourney.overflow, false, `${tag}: no overflow back in chat`)
        assert.ok(Math.abs(panelJourney.pWidth - panelJourney.msgcolWidth) <= 1, `${tag}: prose stays full-width after Files round-trip`)
      }
    }
  } finally {
    await context.close()
    await app.close()
  }
}

try {
  for (const width of [390, 1440]) {
    for (const mode of ['light', 'dark']) {
      await runCase({ width, mode, theme: 'latte', capture: true })
    }
  }
  await runCase({ width: 390, mode: 'light', theme: 'plain', capture: false })
  await runCase({ width: 1440, mode: 'dark', theme: 'plain', capture: false })

  if (out) {
    await writeFile(path.join(out, `${baseline ? 'before' : 'after'}-metrics.json`), JSON.stringify(metrics, null, 2) + '\n')
  }
  console.log(JSON.stringify(metrics, null, 2))
} finally {
  await browser.close()
}
