// Browser regression test and before/after captures for thread reading type
// (agent reply size, leading, rhythm, full-width 760px column fill, owner
// bubble, and Files preview non-regression) at 390x844 (phone) and 1440x900
// (desktop), light and dark, at the default 100% app size (--ui-scale: 0.9).
//
// Run from app/:
//   LOAM_PLAYWRIGHT=/path/to/playwright-core/index.mjs \
//   LOAM_CHROME=/usr/bin/chromium-headless-shell \
//   THREAD_TYPE_EVIDENCE=/tmp/out node test/thread-reading-type-browser.mjs
//
// Pass THREAD_TYPE_BASELINE=1 against an archive of main to capture the
// pre-change baseline screenshots and metrics.
import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { oneProductFixture } from './one-product-fixture.mjs'
import { filesHost } from './files-host.js'
import { row, listAnswer, readAnswer } from './fixtures/files-contract.js'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const out = process.env.THREAD_TYPE_EVIDENCE
const baseline = process.env.THREAD_TYPE_BASELINE === '1'
if (out) await mkdir(out, { recursive: true })

const at = '2026-12-04T18:00:00Z'
const threadId = 'a-quieter-week'

const longReplyMd = [
  'The garden plan looks balanced, and most of the heavy work can wait until the ground dries out later in the week. Rather than trying to finish every bed in one afternoon, it helps to split the planting into two calm passes so you can see where the shade actually falls.',
  '',
  'Once the paths are marked out, everything else becomes much easier to place. Leaving a little breathing room between the taller stems keeps airflow steady and makes harvesting quick without stepping into the soil.',
  '',
  '**Morning light.** The east bed catches four uninterrupted hours before noon, which is ideal for herbs and early greens that bolt in late-day heat.',
  '',
  '**Watering cadence.** Deep watering twice a week beats a light daily misting; roots travel down into cooler soil and handle warm afternoons far better.',
  '',
  '**Path clearance.** Keep at least sixty centimetres along the south border so a barrow turns cleanly without brushing the rosemary.',
  '',
  '## Starting this week',
  '',
  'Focus on the beds that need the longest lead time first, and leave the trailing flowers for the weekend:',
  '',
  '- Clear the winter mulch from the raised frames and check the corner joints before adding fresh compost.',
  '- Sow the snap peas along the north trellis where they will not cast afternoon shade over the shorter greens.',
  '- Label each row with the date and variety in `garden/notes.md` so you can compare germination rates next spring.',
  '- Set aside a shallow tray near the tap for seedlings that need a few days of shelter before going into open ground.',
  '',
  '### Notes for later',
  '',
  '> Keep the beds half-empty in week one. A garden always looks sparse on planting day and crowded six weeks later.',
  '',
  '---',
  '',
  '#### Quick reference',
  '',
  'Keep the irrigation timer on the spring schedule (`zone-east` and `zone-south`) until night temperatures stay above twelve degrees:',
  '',
  '```ini',
  '[schedule]',
  'zone_east = Tue,Fri 06:30 18m',
  'zone_south = Tue,Fri 06:50 14m',
  '```',
  '',
  '| Bed | Exposure | First planting |',
  '| --- | --- | --- |',
  '| East raised | Morning sun | Basil, parsley, lettuce |',
  '| North trellis | Bright indirect | Snap peas, sweet peas |',
  '| South border | Full sun | Tomatoes, rosemary |',
].join('\n')

const ownerQuestion = 'Could we review the spring garden plan for this week? I want the beds split into manageable steps so we do not rush the planting.'

const longOwnerMessage = [
  'Here are all the extra notes from last season so we remember what worked in the raised beds and along the south fence.',
  '',
  'The early tomatoes did well near the bricks where warmth held overnight, while the lettuce bolted fast once late May arrived. We also noticed the east tap dripped slightly after long runs, so checking the washer before turning the timer back on will save a muddy patch by the gate. Please keep the herbs close to the kitchen steps.',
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
  '',
  '> Leave room between taller stems for steady airflow.',
].join('\n')

const messages = [
  { id: 'm1', author: 'you', kind: 'message', at, text: ownerQuestion },
  { id: 'm2', author: 'sprout', kind: 'message', at, engine: 'claude-code', did: [], text: longReplyMd },
  { id: 'm3', author: 'you', kind: 'message', at, text: longOwnerMessage },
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
  const json = (res, body, status = 200) => { res.writeHead(status, { 'content-type': 'application/json' }); res.end(JSON.stringify(body)) }
  Object.assign(app.routes, filesHost().routes)
  app.routes['GET /v1/files/stat'] = (req, res, url) => json(res, row('vault', url.searchParams.get('path') || 'Plan.md'))
  app.routes['GET /v1/files/list'] = (req, res) => json(res, listAnswer(row('vault', ''), [row('vault', 'Plan.md')]))
  app.routes['GET /v1/files/read'] = (req, res) => json(res, readAnswer(row('vault', 'Plan.md'), previewNoteMd, 'sha256:garden-fixture'))
  app.routes[`GET /v1/threads/${threadId}`] = (req, res) => json(res, { ...record, messages, has_more: false, turn: null, turns: [] })
  app.routes[`GET /v1/threads/${threadId}/steps`] = (req, res) => json(res, { error: 'No full record' }, 404)
  const appearance = { theme, mode, size: 100, options: {} }
  app.routes['GET /v1/settings/appearance'] = (req, res) => json(res, { phone: appearance, desktop: appearance })

  const context = await browser.newContext({
    viewport: { width, height: wide ? 900 : 844 },
    colorScheme: mode,
    isMobile: !wide,
    hasTouch: !wide,
    reducedMotion: 'reduce',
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

  const scrollToMessage = async (mid, offset = 18) => {
    await page.locator(`[data-message-id="${mid}"]`).evaluate((node, off) => {
      const pane = node.closest('.tt-stream')
      if (pane) pane.scrollTop += node.getBoundingClientRect().top - pane.getBoundingClientRect().top - off
    }, offset)
    await settle()
  }

  const tag = `${baseline ? 'before' : 'after'}-${theme}-${width}-${mode}`
  try {
    await page.goto(`${app.url}/threads/${threadId}`)
    await page.locator('[data-message-id="m2"]').waitFor()
    await scrollToMessage('m1', 14)
    await page.locator('[data-message-id="m2"] h2').waitFor()
    await page.locator('[data-message-id="m2"] table').waitFor()
    await settle()

    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)
    assert.equal(overflow, false, `${tag}: page horizontal overflow`)

    const measured = await page.evaluate(() => {
      const rootScale = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--ui-scale')) || 1
      const m1 = document.querySelector('[data-message-id="m1"] .say.user')
      const m2 = document.querySelector('[data-message-id="m2"] .say.agent')
      const m3 = document.querySelector('[data-message-id="m3"] .say.user')
      const ps = [...m2.querySelectorAll('.tt-prose-content > p')]
      const p1 = ps[0], p2 = ps[1]
      const h2 = m2.querySelector('h2')
      const h3 = m2.querySelector('h3')
      const h4 = m2.querySelector('h4')
      const ul = m2.querySelector('ul')
      const lis = [...m2.querySelectorAll('ul > li')]
      const bq = m2.querySelector('blockquote')
      const hr = m2.querySelector('hr')
      const inlineCode = m2.querySelector('li code, p code')
      const preCode = m2.querySelector('pre code')
      const table = m2.querySelector('table')
      const msgcol = m2.closest('.msgcol')

      // Measure actual characters on the first rendered line of the first paragraph.
      const measureFirstLineChars = (el) => {
        const textNode = el.firstChild
        if (!textNode || textNode.nodeType !== Node.TEXT_NODE) return null
        const text = textNode.nodeValue || ''
        const range = document.createRange()
        range.setStart(textNode, 0)
        range.setEnd(textNode, 1)
        const firstTop = range.getBoundingClientRect().top
        let count = 0
        for (let i = 1; i <= text.length; i++) {
          range.setStart(textNode, i - 1)
          range.setEnd(textNode, i)
          const r = range.getBoundingClientRect()
          if (r.height > 0 && Math.abs(r.top - firstTop) > r.height * 0.5) break
          count = i
        }
        return count
      }

      const cs = (el) => el ? getComputedStyle(el) : null
      const userStyle = cs(m1)
      const agentStyle = cs(m2)
      const pStyle = cs(p1)
      const h2Style = cs(h2)
      const h4Style = cs(h4)
      const ulStyle = cs(ul)
      const liStyle = cs(lis[0])
      const bqStyle = cs(bq)
      const hrStyle = cs(hr)
      const m3After = m3 ? getComputedStyle(m3, '::after') : null
      const m3Style = cs(m3)

      return {
        uiScale: rootScale,
        look: document.documentElement.dataset.look,
        mode: document.documentElement.dataset.theme,
        user: {
          fontSize: parseFloat(userStyle.fontSize),
          lineHeight: parseFloat(userStyle.lineHeight),
          pMarginBottom: parseFloat(cs(m3.querySelector('p')).marginBottom),
          clamped: m3?.classList.contains('clamped') ?? false,
          clampedFadeHeight: m3After ? parseFloat(m3After.height) : null,
          clampedLineHeight: m3Style ? parseFloat(m3Style.lineHeight) : null,
        },
        agent: {
          fontSize: parseFloat(agentStyle.fontSize),
          effectiveFontSize: +(parseFloat(agentStyle.fontSize) * rootScale).toFixed(2),
          lineHeight: parseFloat(agentStyle.lineHeight),
          effectiveLineHeight: +(parseFloat(agentStyle.lineHeight) * rootScale).toFixed(2),
          lineHeightRatio: +(parseFloat(agentStyle.lineHeight) / parseFloat(agentStyle.fontSize)).toFixed(3),
          pMarginBottom: parseFloat(pStyle.marginBottom),
          pMaxWidth: pStyle.maxWidth,
          pRenderedWidth: Math.round(p1.getBoundingClientRect().width),
          pLayoutWidth: Math.round(p1.offsetWidth),
          msgcolLayoutWidth: msgcol ? Math.round(msgcol.offsetWidth) : null,
          firstLineChars: measureFirstLineChars(p1),
          pGapPx: +(p2.getBoundingClientRect().top - p1.getBoundingClientRect().bottom).toFixed(1),
          h2FontSize: parseFloat(h2Style.fontSize),
          h2MarginTop: parseFloat(h2Style.marginTop),
          h2MarginBottom: parseFloat(h2Style.marginBottom),
          h3MarginTop: parseFloat(cs(h3).marginTop),
          h4FontSize: parseFloat(h4Style.fontSize),
          ulMarginTop: parseFloat(ulStyle.marginTop),
          ulMarginBottom: parseFloat(ulStyle.marginBottom),
          liMarginTop: parseFloat(liStyle.marginTop),
          liMarginBottom: parseFloat(liStyle.marginBottom),
          bqMarginTop: parseFloat(bqStyle.marginTop),
          bqMarginBottom: parseFloat(bqStyle.marginBottom),
          hrMarginTop: parseFloat(hrStyle.marginTop),
          hrMarginBottom: parseFloat(hrStyle.marginBottom),
          inlineCodeSize: inlineCode ? parseFloat(cs(inlineCode).fontSize) : null,
          preCodeSize: preCode ? parseFloat(cs(preCode).fontSize) : null,
          tableFontSize: table ? parseFloat(cs(table).fontSize) : null,
          tableLayoutWidth: table ? Math.round(table.closest('.table-frame').offsetWidth) : null,
        },
      }
    })

    // Capture main view (owner question + paragraphs + bold label lines + h2 + list).
    if (capture && out) {
      await scrollToMessage('m1', 14)
      await page.screenshot({ path: path.join(out, `${tag}-top.png`) })
      // Scroll to the h2 + list + blockquote + hr + code + table section.
      await page.locator('[data-message-id="m2"] h2').evaluate((node) => {
        const pane = node.closest('.tt-stream')
        if (pane) pane.scrollTop += node.getBoundingClientRect().top - pane.getBoundingClientRect().top - 24
      })
      await settle()
      await page.screenshot({ path: path.join(out, `${tag}-lower.png`) })
    }

    // Verify Files markdown preview (.fs-preview.md) has no regression.
    await page.goto(`${app.url}/files/vault/Plan.md`)
    await page.locator('.fs-preview.md h2').waitFor()
    await settle()
    const fsPreview = await page.evaluate(() => {
      const box = document.querySelector('.fs-preview.md')
      const s = getComputedStyle(box)
      const p = getComputedStyle(box.querySelector('p'))
      const li = getComputedStyle(box.querySelector('li'))
      return {
        fontSize: parseFloat(s.fontSize),
        lineHeight: parseFloat(s.lineHeight),
        pMarginBottom: parseFloat(p.marginBottom),
        liMarginTop: parseFloat(li.marginTop),
      }
    })

    metrics.push({ tag, width, mode, theme, ...measured, fsPreview })
    assert.deepEqual(errors, [], `${tag}: page errors`)

    if (!baseline) {
      // Global --ui-scale stays 0.9 at 100%.
      assert.equal(measured.uiScale, 0.9, `${tag}: --ui-scale at 100% must stay 0.9`)

      // Agent reply prose: ~17px before scale (~15.3px effective), line-height ~1.6.
      assert.equal(measured.agent.fontSize, 17, `${tag}: agent font-size`)
      assert.ok(measured.agent.lineHeightRatio >= 1.58 && measured.agent.lineHeightRatio <= 1.68, `${tag}: agent line-height ratio ${measured.agent.lineHeightRatio}`)
      assert.ok(measured.agent.pMarginBottom >= 14 && measured.agent.pMarginBottom <= 18, `${tag}: paragraph margin-bottom ${measured.agent.pMarginBottom}`)
      assert.ok(measured.agent.liMarginTop >= 5.5 && measured.agent.liMarginTop <= 8, `${tag}: list item gap ${measured.agent.liMarginTop}`)
      assert.ok(measured.agent.ulMarginBottom >= 14 && measured.agent.ulMarginBottom <= 18, `${tag}: list margin-bottom ${measured.agent.ulMarginBottom}`)
      assert.ok(measured.agent.h2MarginTop > measured.agent.h2MarginBottom * 2.5, `${tag}: heading needs clearly more room above than below`)
      assert.ok(measured.agent.h4FontSize >= measured.agent.fontSize, `${tag}: h4 should not shrink below body size`)
      assert.ok(measured.agent.bqMarginTop >= 14 && measured.agent.bqMarginBottom >= 14, `${tag}: blockquote spacing`)
      assert.ok(measured.agent.hrMarginTop >= 18 && measured.agent.hrMarginBottom >= 18, `${tag}: hr spacing`)

      // Desktop agent prose fills the full 760px .msgcol column (no inner ch cap).
      if (wide) {
        assert.equal(measured.agent.pMaxWidth, 'none', `${tag}: prose has no narrow max-width cap`)
        assert.equal(measured.agent.msgcolLayoutWidth, 760, `${tag}: .msgcol stays 760px on desktop`)
        assert.ok(Math.abs(measured.agent.pLayoutWidth - measured.agent.msgcolLayoutWidth) <= 1, `${tag}: prose fills full 760px column (${measured.agent.pLayoutWidth} vs ${measured.agent.msgcolLayoutWidth})`)
      }

      // Code blocks and tables keep their own sizes.
      assert.equal(measured.agent.preCodeSize, 12.5, `${tag}: code block font-size unchanged`)
      assert.equal(measured.agent.tableFontSize, 15, `${tag}: table font-size unchanged`)

      // Owner bubble: modestly looser line-height (~1.45), stays compact, clamp fade covers 3 lines.
      assert.equal(measured.user.fontSize, 16, `${tag}: owner bubble stays 16px`)
      assert.ok(Math.abs(measured.user.lineHeight / measured.user.fontSize - 1.45) < 0.02, `${tag}: owner bubble line-height ~1.45`)
      assert.equal(measured.user.pMarginBottom, 8, `${tag}: owner bubble paragraph margin stays compact`)
      if (measured.user.clamped) {
        assert.ok(measured.user.clampedFadeHeight >= measured.user.clampedLineHeight * 2.9, `${tag}: clamped fade clears 3 lines`)
      }

      // Files markdown preview unchanged (16px / 1.6, no regression).
      assert.equal(fsPreview.fontSize, 16, `${tag}: .fs-preview font-size unchanged`)
      assert.ok(Math.abs(fsPreview.lineHeight / fsPreview.fontSize - 1.6) < 0.02, `${tag}: .fs-preview line-height unchanged`)
    }
  } finally {
    await context.close()
    await app.close()
  }
}

try {
  // Primary captures: Latte in phone + desktop, light + dark.
  for (const width of [390, 1440]) {
    for (const mode of ['light', 'dark']) {
      await runCase({ width, mode, theme: 'latte', capture: true })
    }
  }
  // Cross-theme verification: Plain (system-ui) in phone light & desktop dark.
  await runCase({ width: 390, mode: 'light', theme: 'plain', capture: false })
  await runCase({ width: 1440, mode: 'dark', theme: 'plain', capture: false })

  if (out) {
    await writeFile(path.join(out, `${baseline ? 'before' : 'after'}-metrics.json`), JSON.stringify(metrics, null, 2))
  }
  console.log(JSON.stringify(metrics, null, 2))
} finally {
  await browser.close()
}
