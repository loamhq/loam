// Verify live and completed intermediary while-working messages in real Chromium
// at phone (390x844) and desktop (1440x900), light and dark modes (Latte + Plain).
import assert from 'node:assert/strict'
import { readFile, mkdir } from 'node:fs/promises'
import path from 'node:path'
import { oneProductFixture } from './one-product-fixture.mjs'

const out = process.env.INTERIM_EVIDENCE || ''
if (out) await mkdir(out, { recursive: true })
const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  headless: true,
  args: ['--no-sandbox', '--disable-gpu'],
})
const appSource = await readFile(new URL('../public/app.js', import.meta.url), 'utf8')
const id = 'a-quieter-week'
const at = '2026-12-06T03:24:00Z'

const NOTE_1 = 'Reading back through the record before I answer: our October conversation on craft, your pages from this week, and what you’ve actually built and how. A little longer.'
const NOTE_2 = 'Still reading: your own *principles* and leadership notes now, then how you’ve actually shaped **Loam’s agents**. Then I’ll write.'
const NOTE_3 = 'Nearly there. Checking two last things in your own words (how you make agents, and what you told Quill about onboarding), then writing.'
const LEGACY_NOTE = 'Looking back at our earlier notes before pulling the threads together into one place.'
const FINAL_REPLY = '**My answer: your craft is building the place where other people get good at something.**\n\nIt has two beats. You go into something alone and get good at it the hard way. Then you build the setting where others can do the same: in company, by doing the real thing, to a high standard.'

assert.ok(NOTE_1.length > 160, 'NOTE_1 must exceed the old 160-char truncation cap')

const batch1 = [
  'Bash: List workspace files and recent night notes',
  'Read: /home/owner/ai-labs/sprout/landscape.md',
  'Bash: Read this thread’s record and list vault top level',
  'Bash: Read the two newest night notes',
  'Bash: List recent daily notes and read today’s page',
  'Bash: Search vault for prior notes on craft and strengths',
  'Bash: Size up earlier craft conversations and read the first',
  'Read: /home/owner/vault/15_CONVERSATIONS/Finding my craft.md',
  'Bash: Count lines and list later turns in the craft conversation',
  'Bash: Read my summaries of the own-company threads',
  'Bash: Read journal pages for Dec 1, 3 and 4',
].map((label) => ({ label }))

const batch2 = [
  'Read: /home/owner/.claude/projects/sprout/tool-results/bl1de6ovf.txt',
  'Bash: List ATLAS notes, projects, plans and publish folders',
  'Bash: List remaining ATLAS notes and size the relevant ones',
  'Bash: Read ATLAS notes on craft, career, leadership and fit',
  'Bash: Read principles, vision and leadership notes',
].map((label) => ({ label }))

const batch3 = [
  'Read: /home/owner/.claude/projects/sprout/tool-results/bwj6kkk7k.txt',
  'Bash: Check onboarding notes from recent weeks',
  'Read: /home/owner/vault/40_PROJECTS/Essays/Hire the Person, Not the Skill.md',
].map((label) => ({ label }))

const looks = (process.env.INTERIM_LOOKS || 'latte,plain').split(',').filter(Boolean)

try {
  for (const look of looks) for (const width of [390, 1440]) for (const theme of ['light', 'dark']) {
    const app = await oneProductFixture()
    const clients = new Set()
    const listClients = new Set()
    const errors = []
    let members = [{
      persona: 'sprout', engine: 'claude-code', model: 'claude-fable-5-2', effort: 'max',
      working: true, busy: true, running: true, background: 0, background_tasks: [],
    }]
    let turns = [{
      persona: 'sprout', engine: 'claude-code', model: 'claude-fable-5-2', effort: 'max',
      started_at: at,
      step: batch2.at(-1).label,
      steps: batch1.length + 1 + batch2.length + 1,
      segments: [
        { did: batch1 },
        { text: NOTE_1 },
        { did: batch2 },
      ],
      draft: NOTE_2,
    }]
    const messages = [
      { id: 'm1', author: 'you', kind: 'message', at: '2026-12-06T03:18:00Z', text: 'Quick check on our earlier notes first?' },
      {
        id: 'm2', author: 'sprout', kind: 'message', at: '2026-12-06T03:19:00Z',
        engine: 'claude-code', model: 'claude-fable-5-2',
        text: 'Found them — ready whenever you want to dig in.',
        // Legacy saved message: NO segments, NO /steps record, only old `Said: ` label!
        did: [{ label: `Said: ${LEGACY_NOTE}` }, { label: 'Read: /home/owner/vault/30_NOTES/Earlier draft.md' }],
      },
      { id: 'm3', author: 'you', kind: 'message', at, text: 'What do you think my real craft is across everything I’ve written and built?' },
    ]
    const original = await app.f.api('GET', `/threads/${id}`)
    const summary = () => ({
      ...original.thread, title: 'I was listening to a conversation on craft', default: 'sprout',
      members, unread: 0, background: 0, working: Number(members[0].working), last: messages.at(-1),
    })
    const snapshot = () => ({ type: 'thread.snapshot', thread: id, members, turns, turn: turns[0] ?? null, pending: [] })
    const json = (res, body, status = 200) => { res.writeHead(status, { 'content-type': 'application/json' }); res.end(JSON.stringify(body)) }
    const emit = (event) => { for (const res of clients) res.write(`data: ${JSON.stringify(event)}\n\n`) }
    const publish = () => {
      emit({ type: 'members', members, working: Number(members[0].working), background: 0 })
      const ev = { type: 'thread.changed', thread: id, summary: summary() }
      for (const res of listClients) res.write(`data: ${JSON.stringify(ev)}\n\n`)
    }

    app.routes['GET /v1/providers'] = (req, res) => json(res, {
      providers: [{ id: 'claude-code', name: 'Claude', connected: true, models: [{ id: 'claude-fable-5-2', name: 'Fable 5.2' }] }],
    })
    app.routes['GET /v1/threads'] = (req, res) => json(res, { threads: [summary()], agents: app.f.agents })
    app.routes['GET /v1/threads/events'] = (req, res) => {
      res.writeHead(200, { 'content-type': 'text/event-stream' })
      res.write(`data: ${JSON.stringify({ type: 'threads.snapshot', threads: [summary()], agents: app.f.agents })}\n\n`)
      listClients.add(res); res.on('close', () => listClients.delete(res))
    }
    app.routes[`GET /v1/threads/${id}`] = (req, res) => json(res, {
      ...original, thread: summary(), messages, has_more: false, turn: turns[0] ?? null, turns,
    })
    app.routes[`GET /v1/threads/${id}/events`] = (req, res) => {
      res.writeHead(200, { 'content-type': 'text/event-stream' })
      res.write(`data: ${JSON.stringify(snapshot())}\n\n`)
      clients.add(res); res.on('close', () => clients.delete(res))
    }
    app.routes[`GET /v1/threads/${id}/steps`] = (req, res) => json(res, { error: 'No full record' }, 404)

    const context = await browser.newContext({
      viewport: { width, height: width === 390 ? 844 : 900 },
      colorScheme: theme,
      reducedMotion: 'reduce',
      timezoneId: 'America/Los_Angeles',
      isMobile: width === 390,
      hasTouch: width === 390,
    })
    await context.route('**/app.js', (route) => route.fulfill({
      contentType: 'text/javascript',
      body: appSource + '\nglobalThis.__interim = { threads };',
    }))
    const page = await context.newPage()
    page.setDefaultTimeout(12000)
    page.on('pageerror', (e) => errors.push(e.message))
    const settle = () => page.evaluate(async () => {
      await document.fonts.ready
      await new Promise(requestAnimationFrame)
      await new Promise(requestAnimationFrame)
    })
    const applyLook = () => page.evaluate(({ look, theme }) => {
      document.documentElement.dataset.look = look
      document.documentElement.dataset.theme = theme
    }, { look, theme })
    const capture = async (label) => {
      await applyLook()
      await settle()
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)
      assert.equal(overflow, false, `${label}-${width}-${look}-${theme} horizontal overflow`)
      if (out) {
        const file = `${label}-${width}-${look}-${theme}.png`
        await page.screenshot({ path: path.join(out, file), animations: 'disabled' })
        console.log('saved', file)
      }
    }

    try {
      await page.goto(app.url)
      await page.locator('.tt-row').first().waitFor()
      await page.locator('.tt-row').first().click()

      const draft = page.locator('[data-message-id="draft:sprout"]')
      await draft.waitFor()
      await applyLook()
      await settle()

      // Verify snapshot hydrated full untruncated NOTE_1 + inline-markdown NOTE_2.
      await draft.getByText('A little longer.').waitFor()
      await draft.getByText('Then I’ll write.').waitFor()

      // Now stream batch3 step 0 (closing NOTE_2 via live SSE), NOTE_3, and live spinning tool!
      emit({ type: 'turn.step', persona: 'sprout', label: batch3[0].label, steps: 19, said: NOTE_2 })
      emit({ type: 'turn.step', persona: 'sprout', label: batch3[1].label, steps: 20 })
      emit({ type: 'message.delta', persona: 'sprout', draft: NOTE_3 })
      await draft.getByText(NOTE_3).waitFor()
      emit({ type: 'turn.step', persona: 'sprout', label: batch3[2].label, steps: 22, said: NOTE_3 })
      await draft.locator('.fold-head .live').filter({ hasText: 'Hire the Person' }).waitFor()

      // Verify no "Said:" anywhere, full >160-char note visible, upright markdown em/strong rendered.
      const draftText = await draft.innerText()
      assert.ok(draftText.includes('A little longer.'), 'NOTE_1 must not be truncated at 160 chars')
      assert.ok(draftText.includes('Nearly there.'), 'NOTE_3 must arrive live over SSE')
      assert.doesNotMatch(draftText, /\bSaid:\s/, 'No robotic Said: prefix')
      assert.equal(await draft.locator('.say.agent.tt-interim em', { hasText: 'principles' }).count(), 1)
      assert.equal(await draft.locator('.say.agent.tt-interim strong', { hasText: 'Loam’s agents' }).count(), 1)

      // Align draft into view for clean glanceable collapsed live shot.
      await draft.evaluate((node) => {
        const pane = node.closest('.msgs')
        pane.scrollTop = pane.scrollHeight
      })
      if (look === 'latte' || (width === 390 && theme === 'dark')) {
        await capture('live-collapsed')
      }

      // Expand tool folds mid-run to inspect upright intermediary prose vs muted italic tool calls!
      const heads = draft.locator('.fold-head')
      const count = await heads.count()
      assert.equal(count, 4, '4 tool-step folds interleaved around 3 intermediary notes')
      for (let i = 0; i < count; i++) {
        await heads.nth(i).click()
      }
      await draft.locator('.fold-body .thinking').first().waitFor()

      // Verify typography/color hierarchy programmatically.
      const styles = await page.evaluate(() => {
        const interim = document.querySelector('[data-message-id="draft:sprout"] .say.agent.tt-interim')
        const tool = document.querySelector('[data-message-id="draft:sprout"] .fold-body .thinking')
        const ci = getComputedStyle(interim)
        const ct = getComputedStyle(tool)
        return {
          interimStyle: ci.fontStyle,
          interimColor: ci.color,
          interimSize: parseFloat(ci.fontSize),
          toolStyle: ct.fontStyle,
          toolColor: ct.color,
          toolSize: parseFloat(ct.fontSize),
        }
      })
      assert.equal(styles.interimStyle, 'normal', 'intermediary message must be upright')
      assert.equal(styles.toolStyle, 'italic', 'tool call row must remain italic')
      assert.notEqual(styles.interimColor, styles.toolColor, 'intermediary ink must contrast against muted tool ink')
      assert.ok(styles.interimSize > styles.toolSize, 'intermediary text larger than tool line')

      // Scroll so batch1 tail, NOTE_1, batch2, NOTE_2 sit right in frame.
      await draft.locator('.say.agent.tt-interim').first().evaluate((node) => {
        const pane = node.closest('.msgs')
        pane.scrollTop += node.getBoundingClientRect().top - pane.getBoundingClientRect().top - 220
      })
      await capture('live-expanded')

      // Finish the turn with message.done and verify saved message + legacy m2 compatibility.
      const doneMsg = {
        id: 'm4', author: 'sprout', kind: 'message', at: '2026-12-06T03:28:47Z',
        engine: 'claude-code', model: 'claude-fable-5-2', effort: 'max',
        text: FINAL_REPLY,
        segments: [
          { did: batch1.slice(0, 3) },
          { text: NOTE_1 },
          {
            // Also verify mixed inline `did` fold fallback renders `.tt-step-said` cleanly.
            did: [
              batch2[0],
              { kind: 'said', text: NOTE_2, label: NOTE_2 },
              batch2[1],
            ],
          },
          { text: NOTE_3 },
          { did: batch3.slice(0, 2) },
        ],
        did: [
          ...batch1.slice(0, 3),
          { kind: 'said', text: NOTE_1, label: NOTE_1 },
          ...batch2.slice(0, 2),
          { kind: 'said', text: NOTE_2, label: NOTE_2 },
          { kind: 'said', text: NOTE_3, label: NOTE_3 },
          ...batch3.slice(0, 2),
        ],
      }
      messages.push(doneMsg)
      turns = []
      members = [{ ...members[0], working: false, busy: false, running: false }]
      emit({ type: 'message.done', message: doneMsg })
      emit({ type: 'turn.finished', persona: 'sprout' })
      publish()

      const settled = page.locator('[data-message-id="m4"]')
      await settled.waitFor()
      // Open the mixed fold and the legacy m2 fold.
      const m4Folds = settled.locator('.fold-head')
      for (let i = 0; i < await m4Folds.count(); i++) {
        if (await m4Folds.nth(i).getAttribute('aria-expanded') !== 'true') await m4Folds.nth(i).click()
      }
      await settled.locator('.fold-body .tt-step-said').waitFor()
      const inlineSaidStyle = await settled.locator('.fold-body .tt-step-said').evaluate((el) => ({
        fontStyle: getComputedStyle(el).fontStyle,
        color: getComputedStyle(el).color,
        text: el.innerText,
      }))
      assert.equal(inlineSaidStyle.fontStyle, 'normal')
      assert.doesNotMatch(inlineSaidStyle.text, /\bSaid:\s/)
      assert.equal(inlineSaidStyle.color, styles.interimColor)

      // Check legacy m2 renders upright without "Said:" prefix.
      const legacy = page.locator('[data-message-id="m2"]')
      const legacyText = await legacy.innerText()
      assert.ok(legacyText.includes(LEGACY_NOTE), 'legacy Said: note extracted into readable text')
      assert.doesNotMatch(legacyText, /\bSaid:\s/, 'legacy Said: prefix hidden')
      await legacy.locator('.fold-head').click()
      await legacy.locator('.fold-body .thinking').waitFor()

      await settled.evaluate((node) => {
        const pane = node.closest('.msgs')
        pane.scrollTop = pane.scrollHeight - pane.clientHeight
      })
      if (look === 'latte') {
        await capture('done-expanded')
      }

      assert.deepEqual(errors, [], `pageerrors: ${errors.join('; ')}`)
      console.log(`PASS ${look} ${width} ${theme}`)
    } finally {
      await context.close()
      await app.close()
    }
  }
} finally {
  await browser.close()
}
