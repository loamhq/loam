// Real browser checks for the plain `<textarea>` composer and auto-lists at
// 390px touch and 1440px desktop, light and dark:
//   - row one (#draft) and the expanded editor (#editor-draft) are `<textarea>`s
//   - bullet lists (`- `, `* `, indented) continue on newline and leave a blank line on exit
//   - numbered lists (`1. `, `1) `) increment and leave a blank line on exit
//   - mid-line newline carries the tail of the line into the new item
//   - native undo (Ctrl/Cmd+Z) undoes a list continuation in one step, and undoes exiting a list with a collapsed caret
//   - Shift+Enter continues and exits lists when Enter sends (desktop `send_key: 'enter'`)
//   - Android `beforeinput` (`insertLineBreak`) continues and exits lists under IME composition
//   - markdown (`**bold**`, `` `code` ``) stays literal while typing and renders in the sent bubble,
//     with follow-on text after leaving a list rendered as a separate `<p>` (not inside the last `<li>`)
//   - @mention suggestions, six-line growth (`DRAFT_MAX_PX`), and expanded editor sync all hold
//   - auto-grow reliably sizes `#draft` and `#side-draft` after dictation hide/reveal (`.draft-row.taking`),
//     thread switch/reopen with a local saved draft, broker-persisted draft loading, viewport/panel width resize,
//     and unrelated redraws without clobbering `scrollTop` on scrolled >6-line drafts
//
// Run:
//   LOAM_PLAYWRIGHT=/path/to/playwright/index.mjs \
//     LOAM_CHROME=/usr/bin/chromium-headless-shell \
//     node test/compose-browser.mjs
// Optional: set PLAIN_COMPOSER_EVIDENCE=<dir> to save screenshots and results.json.

import assert from 'node:assert/strict'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { oneProductFixture } from './one-product-fixture.mjs'

const out = process.env.PLAIN_COMPOSER_EVIDENCE || null
if (out) await mkdir(out, { recursive: true })

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  headless: true,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

const undoChord = process.platform === 'darwin' ? 'Meta+z' : 'Control+z'
const results = []
const appSource = await readFile(new URL('../public/app.js', import.meta.url), 'utf8')

const multiLineDraft = [
  'First paragraph of a dictated or restored note that wraps across multiple lines so we can see how the composer behaves.',
  'Second line with another thought to check height growth.',
  'Third line so the box clearly needs more than one row.',
  'Fourth line to confirm smooth multi-line sizing.',
].join('\n')

async function settle(page) {
  await page.evaluate(async () => {
    await document.fonts.ready
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))
  })
}

async function draftMetrics(page, selector = '#draft') {
  return page.locator(selector).evaluate((n) => ({
    value: n.value,
    styleHeight: n.style.height,
    offsetHeight: n.offsetHeight,
    clientHeight: n.clientHeight,
    clientWidth: n.clientWidth,
    scrollHeight: n.scrollHeight,
    scrollTop: n.scrollTop,
    rectHeight: n.getBoundingClientRect().height,
  }))
}

try {
  for (const width of [390, 1440]) {
    for (const theme of ['light', 'dark']) {
      const mobile = width === 390
      const app = await oneProductFixture()
      let sendKey = 'modifier'
      let brokerDraft = null
      app.routes['GET /v1/settings/composer'] = (_, res) => {
        res.setHeader('content-type', 'application/json')
        res.end(JSON.stringify({ send_key: sendKey }))
      }
      const origGetThread = app.routes['GET /v1/threads/a-quieter-week']
      app.routes['GET /v1/threads/a-quieter-week'] = async (req, res, url, raw) => {
        if (brokerDraft === null) return origGetThread(req, res, url, raw)
        const origEnd = res.end.bind(res)
        res.end = (chunk) => {
          const parsed = JSON.parse(String(chunk))
          parsed.thread.draft = brokerDraft
          return origEnd(JSON.stringify(parsed))
        }
        return origGetThread(req, res, url, raw)
      }
      const context = await browser.newContext({
        viewport: { width, height: mobile ? 844 : 900 },
        colorScheme: theme,
        isMobile: mobile,
        hasTouch: mobile,
        ...(mobile ? { userAgent: 'Mozilla/5.0 (Linux; Android 15) Chrome/140.0 Mobile Safari/537.36' } : {}),
      })
      await context.route('**/app.js', (route) =>
        route.fulfill({
          contentType: 'text/javascript',
          body: `${appSource}\nglobalThis.__compose = { draft, growDraft, syncDraftHeight: page.syncDraftHeight, schedule, registry, panels, sidePanel, threads, state };\n`,
        }),
      )
      await context.route(/\/(?:assets\/)?style(?:\.[^/]+)?\.css$/, async (route) => {
        const res = await route.fetch()
        const css = await res.text()
        await route.fulfill({
          response: res,
          body: `${css}\n.draft-row.taking .draft { display: none; }\n`,
        })
      })
      const page = await context.newPage()
      const errors = []
      page.setDefaultTimeout(15000)
      page.on('pageerror', (e) => errors.push(e.message))

      try {
        await page.goto(`${app.url}/threads/a-quieter-week`)
        const draft = page.locator('#draft')
        await draft.waitFor()
        await page.locator('[data-message-id="m3"]').waitFor()

        // 1. Plain `<textarea>` with no contenteditable.
        assert.equal(await draft.evaluate((n) => n.tagName), 'TEXTAREA')
        assert.equal(await draft.getAttribute('contenteditable'), null)

        // Focus cleanly at both widths.
        if (mobile) await draft.tap()
        else await draft.click()

        // 2. Bullet list continued and ended, plus native undo after continuation and end.
        await draft.pressSequentially('- First item')
        await page.keyboard.press('Enter')
        assert.equal(await draft.inputValue(), '- First item\n- ')
        assert.equal(await draft.evaluate((n) => n.selectionStart), '- First item\n- '.length)

        // One Ctrl/Cmd+Z undoes the list continuation!
        await page.keyboard.press(undoChord)
        assert.equal(await draft.inputValue(), '- First item', 'single undo removes the continued bullet')

        // Continue again, type second item with literal markdown, continue, then exit on empty item.
        await page.keyboard.press('Enter')
        assert.equal(await draft.inputValue(), '- First item\n- ')
        await draft.pressSequentially('Second **bold** item')
        await page.keyboard.press('Enter')
        assert.equal(await draft.inputValue(), '- First item\n- Second **bold** item\n- ')
        // Exit the list on the empty `- `: leaves a blank line so follow-on text
        // starts a new paragraph rather than lazy-continuing the last item.
        await page.keyboard.press('Enter')
        assert.equal(await draft.inputValue(), '- First item\n- Second **bold** item\n\n')
        assert.equal(await draft.evaluate((n) => n.selectionStart), '- First item\n- Second **bold** item\n\n'.length)
        // One undo restores `- ` with a collapsed caret at its end (not selected).
        await page.keyboard.press(undoChord)
        const restored = '- First item\n- Second **bold** item\n- '
        assert.equal(await draft.inputValue(), restored, 'single undo restores the exited bullet marker')
        assert.deepEqual(
          await draft.evaluate((n) => [n.selectionStart, n.selectionEnd]),
          [restored.length, restored.length],
          'undo restores a collapsed caret at the end of the bullet marker',
        )
        // Exit again cleanly.
        await page.keyboard.press('Enter')
        assert.equal(await draft.inputValue(), '- First item\n- Second **bold** item\n\n')

        // 3. Numbered list continued (`1. ` -> `2. ` and `1) ` -> `2) `), plus indentation.
        await draft.pressSequentially('1. Step one')
        await page.keyboard.press('Enter')
        assert.equal(await draft.inputValue(), '- First item\n- Second **bold** item\n\n1. Step one\n2. ')
        await draft.pressSequentially('Step two')
        await page.keyboard.press('Enter')
        assert.equal(await draft.inputValue(), '- First item\n- Second **bold** item\n\n1. Step one\n2. Step two\n3. ')
        // Exit numbered list: leaves a blank line.
        await page.keyboard.press('Enter')
        assert.equal(await draft.inputValue(), '- First item\n- Second **bold** item\n\n1. Step one\n2. Step two\n\n')

        // Optional AFTER screenshot of the composer with a list and literal bold text.
        await draft.fill('- First item\n- Second **bold** item\n1. Step one')
        await draft.focus()
        await settle(page)
        const composerShot = out ? `after-composer-${width}-${theme}.png` : null
        if (out) await page.screenshot({ path: path.join(out, composerShot), animations: 'disabled' })

        // 4. Expanded editor is also a `<textarea>`, carries the same text, and continues lists.
        await page.locator('.expandbtn').click()
        const editor = page.locator('#editor-draft')
        await editor.waitFor()
        assert.equal(await editor.evaluate((n) => n.tagName), 'TEXTAREA')
        assert.equal(await editor.getAttribute('contenteditable'), null)
        assert.equal(await editor.inputValue(), '- First item\n- Second **bold** item\n1. Step one')
        await settle(page)
        const editorShot = out ? `after-editor-${width}-${theme}.png` : null
        if (out) await page.screenshot({ path: path.join(out, editorShot), animations: 'disabled' })

        await editor.evaluate((n) => { n.focus(); n.setSelectionRange(n.value.length, n.value.length) })
        await page.keyboard.press('Enter')
        assert.equal(await editor.inputValue(), '- First item\n- Second **bold** item\n1. Step one\n2. ')
        await page.locator('.editor-done').click()
        await editor.waitFor({ state: 'detached' })
        assert.equal(await draft.inputValue(), '- First item\n- Second **bold** item\n1. Step one\n2. ')

        // 5. Indented `  1) ` and mid-line Enter.
        await draft.fill('  1) alpha beta')
        await draft.evaluate((n) => { n.focus(); n.setSelectionRange(11, 11) })
        await page.keyboard.press('Enter')
        assert.equal(await draft.inputValue(), '  1) alpha \n  2) beta')

        // 6. Android `beforeinput` `insertLineBreak` path (when keydown was composition 229).
        await draft.fill('- mobile item')
        await draft.evaluate((n) => {
          n.focus()
          n.setSelectionRange(n.value.length, n.value.length)
          n.dispatchEvent(new InputEvent('beforeinput', { inputType: 'insertLineBreak', cancelable: true, bubbles: true }))
        })
        assert.equal(await draft.inputValue(), '- mobile item\n- ')

        // 7. Grow from 1 line to 6 (`DRAFT_MAX_PX = 132`) and scroll internally,
        //    and shrink back to 1 line when cleared.
        await draft.fill('')
        await settle(page)
        const empty = await draftMetrics(page)
        assert.equal(empty.offsetHeight, 36, 'empty composer stays compact at 1 line (36px)')
        await draft.fill('Line 1\nLine 2\nLine 3\nLine 4\nLine 5\nLine 6\nLine 7\nLine 8')
        await settle(page)
        const tall = await draftMetrics(page)
        assert.ok(tall.offsetHeight > empty.offsetHeight, 'composer grows with lines')
        assert.equal(tall.offsetHeight, 132, `composer caps at DRAFT_MAX_PX (got ${tall.offsetHeight})`)
        assert.ok(tall.scrollHeight > tall.clientHeight, 'composer scrolls internally past six lines')
        await draft.fill('')
        await settle(page)
        assert.equal((await draftMetrics(page)).offsetHeight, 36, 'clearing draft shrinks composer back to 1 line')

        // 7b. Dictation hide/reveal race: `.draft-row.taking` hides `#draft` with
        //     `display: none`, dictation sets `.value` and calls `growDraft()` while
        //     hidden (plus a pre-rAF `setTimeout(..., 0)`), then clears taking and
        //     schedules a render without calling `growDraft()` again.
        await page.evaluate((text) => {
          let taking = true
          const scope = __compose.registry.scope('test-dictation-race')
          scope.places.composer.tool.add({
            id: 'test-dictation-race-state',
            slot: 'state',
            render: ({ target, host }) => (taking && target === 'draft' && host?.panelId !== 'side' ? { active: true, phase: 'recording' } : null),
          })
          globalThis.__dictationTest = {
            setTaking: (v) => { taking = v },
            dispose: () => scope.dispose(),
            text,
          }
          __compose.schedule()
        }, multiLineDraft)
        await page.waitForFunction(() => document.querySelector('.draft-row')?.classList.contains('taking'))
        const hiddenState = await page.evaluate(() => {
          const el = __compose.draft
          const display = getComputedStyle(el).display
          const widthWhileHidden = el.clientWidth
          el.value = __dictationTest.text
          __compose.growDraft()
          setTimeout(() => __compose.growDraft(), 0)
          __dictationTest.setTaking(false)
          __compose.schedule()
          return { display, widthWhileHidden }
        })
        assert.equal(hiddenState.display, 'none', 'dictation take hides #draft with display: none')
        assert.equal(hiddenState.widthWhileHidden, 0, 'hidden #draft has clientWidth === 0')
        await page.waitForFunction(() => !document.querySelector('.draft-row')?.classList.contains('taking'))
        await settle(page)
        const afterDictation = await draftMetrics(page)
        assert.equal(afterDictation.value, multiLineDraft)
        assert.equal(
          afterDictation.offsetHeight,
          Math.min(afterDictation.scrollHeight, 132),
          `dictation reveal immediately grows #draft (got ${afterDictation.offsetHeight}, scrollHeight ${afterDictation.scrollHeight})`,
        )
        assert.ok(afterDictation.offsetHeight >= 100, `dictation reveal grew well past 1 line (got ${afterDictation.offsetHeight})`)
        await page.evaluate(() => { __dictationTest.dispose(); delete globalThis.__dictationTest })

        // 7c. Unrelated redraws while a >6-line draft is scrolled preserve `scrollTop`
        //     and never bounce composer height.
        await draft.fill('L1\nL2\nL3\nL4\nL5\nL6\nL7\nL8\nL9\nL10')
        await settle(page)
        const scrolledBefore = await page.evaluate(() => {
          const el = document.querySelector('#draft')
          el.scrollTop = 40
          return { height: el.offsetHeight, scrollTop: el.scrollTop }
        })
        assert.equal(scrolledBefore.height, 132)
        assert.ok(scrolledBefore.scrollTop >= 35, 'scrolled partway through long draft')
        app.emit('a-quieter-week', {
          type: 'message.done',
          message: { id: 'm-stream-scroll', author: 'quill', kind: 'message', text: 'Checking unrelated redraw stability.' },
        })
        await page.getByText('Checking unrelated redraw stability.', { exact: true }).waitFor({ state: 'attached' })
        await settle(page)
        const scrolledAfter = await draftMetrics(page)
        assert.equal(scrolledAfter.offsetHeight, 132, 'unrelated redraw keeps height at DRAFT_MAX_PX')
        assert.equal(scrolledAfter.scrollTop, scrolledBefore.scrollTop, 'unrelated redraw preserves composer scrollTop')

        // 7d. Switching away from a thread with a multi-line draft and reopening it
        //     opens `#draft` already grown to fit.
        await draft.fill(multiLineDraft)
        await settle(page)
        if (mobile) {
          assert.equal(await page.locator('.navpill').isVisible().catch(() => false), false, 'no phone tab bar inside an open chat at 390')
          await page.locator('.tt-head button').first().click()
          await page.locator('.tt-list').waitFor()
          await page.locator('.tt-row').filter({ hasNotText: 'A little room for the week' }).first().click()
          await draft.waitFor()
          await page.locator('.tt-head button').first().click()
          await page.locator('.tt-list').waitFor()
          await page.locator('.tt-row', { hasText: 'A little room for the week' }).click()
        } else {
          await page.locator('.tt-row').filter({ hasNotText: 'A little room for the week' }).first().click()
          await page.waitForFunction(() => document.querySelector('#draft')?.value === '')
          await page.locator('.tt-row', { hasText: 'A little room for the week' }).click()
        }
        await page.waitForFunction((expected) => document.querySelector('#draft')?.value === expected, multiLineDraft)
        await settle(page)
        const reopened = await draftMetrics(page)
        assert.equal(
          reopened.offsetHeight,
          Math.min(reopened.scrollHeight, 132),
          `reopened thread opens #draft already grown (got ${reopened.offsetHeight}, scrollHeight ${reopened.scrollHeight})`,
        )
        assert.ok(reopened.offsetHeight >= 100)

        // 7e. Viewport / panel width resize re-measures wrapped text, and at 1440px
        //     side panel `#side-draft` also auto-grows and re-measures cleanly.
        const longWrapped = 'Wrapped prose '.repeat(20).trim()
        await draft.fill(longWrapped)
        await settle(page)
        if (!mobile) {
          const wideBefore = await draftMetrics(page)
          // Open a second thread in the side panel with a multi-line draft, which narrows main
          // and mounts `#side-draft`.
          const sideThreadId = await page.evaluate(() => {
            const other = __compose.threads.st.threads.find((t) => t.id !== 'a-quieter-week')
            __compose.sidePanel.threads.st.drafts.set(other.id, { text: 'Side 1\nSide 2\nSide 3\nSide 4', attachments: [], replyTo: null })
            __compose.panels.openSide({ kind: 'thread', id: other.id })
            return other.id
          })
          assert.ok(sideThreadId)
          const sideDraft = page.locator('#side-draft')
          await sideDraft.waitFor()
          await page.waitForFunction(() => document.querySelector('#side-draft')?.value === 'Side 1\nSide 2\nSide 3\nSide 4')
          await settle(page)
          const sideMetrics = await draftMetrics(page, '#side-draft')
          assert.equal(
            sideMetrics.offsetHeight,
            Math.min(sideMetrics.scrollHeight, 132),
            `#side-draft grows on open (got ${sideMetrics.offsetHeight}, scrollHeight ${sideMetrics.scrollHeight})`,
          )
          assert.ok(sideMetrics.offsetHeight >= 85, `#side-draft grew past 3 lines (got ${sideMetrics.offsetHeight})`)

          // Resize desktop viewport narrower so wrapped lines in `#draft` and `#side-draft` increase.
          await sideDraft.fill(longWrapped)
          await settle(page)
          const sideBeforeNarrow = await draftMetrics(page, '#side-draft')
          await page.setViewportSize({ width: 1120, height: 900 })
          await settle(page)
          const mainAfterNarrow = await draftMetrics(page)
          const sideAfterNarrow = await draftMetrics(page, '#side-draft')
          assert.ok(mainAfterNarrow.clientWidth < wideBefore.clientWidth, 'main #draft narrowed on resize + split')
          assert.ok(mainAfterNarrow.offsetHeight > wideBefore.offsetHeight, `main #draft grew on width narrowing (${wideBefore.offsetHeight} -> ${mainAfterNarrow.offsetHeight})`)
          assert.ok(sideAfterNarrow.offsetHeight >= sideBeforeNarrow.offsetHeight, `#side-draft re-measured cleanly on resize (${sideBeforeNarrow.offsetHeight} -> ${sideAfterNarrow.offsetHeight})`)
          assert.equal(sideAfterNarrow.offsetHeight, Math.min(sideAfterNarrow.scrollHeight, 132))
          await page.evaluate(() => __compose.panels.close())
          await page.setViewportSize({ width: 1440, height: 900 })
          await settle(page)
        } else {
          const portrait = await draftMetrics(page)
          await page.setViewportSize({ width: 640, height: 390 })
          await settle(page)
          const landscape = await draftMetrics(page)
          assert.ok(landscape.clientWidth > portrait.clientWidth, 'phone rotation widened #draft')
          assert.ok(landscape.offsetHeight < portrait.offsetHeight, `phone rotation shrank wrapped #draft (${portrait.offsetHeight} -> ${landscape.offsetHeight})`)
          assert.equal(landscape.offsetHeight, Math.min(landscape.scrollHeight, 132))
          await page.setViewportSize({ width: 390, height: 844 })
          await settle(page)
        }

        // 8. @mention picker works and inserts at caret.
        await draft.fill('')
        await draft.focus()
        await draft.pressSequentially('Ask @qu')
        await page.locator('.tt-mentions').waitFor()
        await page.keyboard.press('Enter')
        await page.locator('.tt-mentions').waitFor({ state: 'detached' })
        assert.equal(await draft.inputValue(), 'Ask @quill ')

        // 9. Typing a list, leaving it with Enter, typing follow-on text, and sending
        // renders the list plus a separate `<p>` paragraph (never lazy-continued inside `<li>`),
        // and shrinks `#draft` back to 1 line (`36px`).
        await draft.fill('')
        await draft.focus()
        await draft.pressSequentially('- milk')
        await page.keyboard.press('Enter')
        await draft.pressSequentially('**eggs**')
        await page.keyboard.press('Enter')
        await page.keyboard.press('Enter')
        await draft.pressSequentially('thanks')
        assert.equal(await draft.inputValue(), '- milk\n- **eggs**\n\nthanks')
        await page.locator('.roundsend').click()
        await page.waitForFunction(() => document.querySelector('#draft')?.value === '')
        await settle(page)
        assert.equal((await draftMetrics(page)).offsetHeight, 36, 'send clears and shrinks composer back to 1 line')
        const lastBubble = page.locator('.say.user.md').last()
        await lastBubble.locator('ul li strong', { hasText: 'eggs' }).waitFor()
        const bubbleShape = await lastBubble.evaluate((el) => {
          const body = el.querySelector('ul').parentElement
          return {
            blocks: [...body.children].map((c) => c.tagName.toLowerCase()),
            items: [...body.querySelectorAll('ul > li')].map((li) => li.textContent),
            paragraphs: [...body.querySelectorAll(':scope > p')].map((p) => p.textContent),
          }
        })
        assert.deepEqual(bubbleShape, {
          blocks: ['ul', 'p'],
          items: ['milk', 'eggs'],
          paragraphs: ['thanks'],
        }, 'follow-on text after exiting a list must render as a paragraph, not inside the last item')

        // 9b. Loading a thread with a broker-persisted multi-line draft opens `#draft`
        //     already grown to fit.
        brokerDraft = multiLineDraft
        await page.goto(`${app.url}/threads/a-quieter-week`)
        await draft.waitFor()
        await page.waitForFunction((expected) => document.querySelector('#draft')?.value === expected, multiLineDraft)
        await settle(page)
        const persisted = await draftMetrics(page)
        assert.equal(
          persisted.offsetHeight,
          Math.min(persisted.scrollHeight, 132),
          `broker-persisted draft opens #draft grown (got ${persisted.offsetHeight}, scrollHeight ${persisted.scrollHeight})`,
        )
        assert.ok(persisted.offsetHeight >= 100)
        brokerDraft = null

        // 10. Enter-sends mode (`send_key: 'enter'`): Shift+Enter continues and ends lists,
        // Ctrl/Cmd+Z undoes the Shift+Enter continuation, and plain Enter sends on desktop
        // (while on mobile, Return still makes a line and continues lists).
        sendKey = 'enter'
        await page.goto(`${app.url}/threads/a-quieter-week`)
        await draft.waitFor()
        await page.locator('[data-message-id="m3"]').waitFor()
        if (mobile) await draft.tap()
        else await draft.click()

        if (!mobile) {
          await draft.pressSequentially('- desktop bullet')
          await page.keyboard.press('Shift+Enter')
          assert.equal(await draft.inputValue(), '- desktop bullet\n- ', 'Shift+Enter continues bullet list when Enter sends')
          await page.keyboard.press(undoChord)
          assert.equal(await draft.inputValue(), '- desktop bullet', 'undo removes Shift+Enter continuation')
          await page.keyboard.press('Shift+Enter')
          assert.equal(await draft.inputValue(), '- desktop bullet\n- ')
          await page.keyboard.press('Shift+Enter')
          assert.equal(await draft.inputValue(), '- desktop bullet\n\n', 'Shift+Enter exits empty list item with a blank line when Enter sends')
          await page.keyboard.press(undoChord)
          assert.equal(await draft.inputValue(), '- desktop bullet\n- ', 'undo restores Shift+Enter exited marker')
          assert.deepEqual(
            await draft.evaluate((n) => [n.selectionStart, n.selectionEnd]),
            ['- desktop bullet\n- '.length, '- desktop bullet\n- '.length],
          )
          await page.keyboard.press('Shift+Enter')
          assert.equal(await draft.inputValue(), '- desktop bullet\n\n')
          await draft.pressSequentially('1. one')
          await page.keyboard.press('Shift+Enter')
          assert.equal(await draft.inputValue(), '- desktop bullet\n\n1. one\n2. ', 'Shift+Enter continues numbered list when Enter sends')
          // Plain Enter sends in Enter-sends mode.
          await page.keyboard.press('Enter')
          await page.waitForFunction(() => document.querySelector('#draft')?.value === '')
        } else {
          // On a phone, Enter still makes a line even when desktop preference is Enter-sends.
          await draft.pressSequentially('- phone bullet')
          await page.keyboard.press('Enter')
          assert.equal(await draft.inputValue(), '- phone bullet\n- ', 'phone Return continues bullet list even when desktop prefers Enter-sends')
          await page.keyboard.press(undoChord)
          assert.equal(await draft.inputValue(), '- phone bullet')
        }

        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
        assert.deepEqual(errors, [])

        results.push({
          width,
          theme,
          mobile,
          textarea: true,
          bulletContinueAndEnd: true,
          numberedContinueAndEnd: true,
          undoAfterContinuation: true,
          shiftEnterWithEnterSends: !mobile,
          phoneReturnUnderEnterSends: mobile,
          androidBeforeInput: true,
          editorSync: true,
          dictationHideReveal: true,
          threadReopenDraft: true,
          brokerPersistedDraft: true,
          sidePanelAndResize: true,
          scrollTopPreservedOnRedraw: true,
          mentions: true,
          sentMarkdown: true,
          ...(out ? { screenshots: [composerShot, editorShot] } : {}),
          errors,
        })
        console.log(`PASS ${width} ${theme}`)
      } finally {
        await context.close()
        await app.close()
      }
    }
  }
} finally {
  await browser.close()
}

if (out) await writeFile(path.join(out, 'results.json'), JSON.stringify(results, null, 2) + '\n')
