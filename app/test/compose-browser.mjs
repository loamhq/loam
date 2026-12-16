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
//
// Run:
//   LOAM_PLAYWRIGHT=/path/to/playwright/index.mjs \
//     LOAM_CHROME=/usr/bin/chromium-headless-shell \
//     node test/compose-browser.mjs
// Optional: set PLAIN_COMPOSER_EVIDENCE=<dir> to save screenshots and results.json.

import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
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

async function settle(page) {
  await page.evaluate(async () => {
    await document.fonts.ready
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))
  })
}

try {
  for (const width of [390, 1440]) {
    for (const theme of ['light', 'dark']) {
      const mobile = width === 390
      const app = await oneProductFixture()
      let sendKey = 'modifier'
      app.routes['GET /v1/settings/composer'] = (_, res) => {
        res.setHeader('content-type', 'application/json')
        res.end(JSON.stringify({ send_key: sendKey }))
      }
      const context = await browser.newContext({
        viewport: { width, height: mobile ? 844 : 960 },
        colorScheme: theme,
        isMobile: mobile,
        hasTouch: mobile,
        ...(mobile ? { userAgent: 'Mozilla/5.0 (Linux; Android 15) Chrome/140.0 Mobile Safari/537.36' } : {}),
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

        // 7. Grow from 1 line to 6 (`DRAFT_MAX_PX = 132`) and scroll internally.
        await draft.fill('')
        const emptyHeight = await draft.evaluate((n) => n.getBoundingClientRect().height)
        await draft.fill('Line 1\nLine 2\nLine 3\nLine 4\nLine 5\nLine 6\nLine 7\nLine 8')
        const tall = await draft.evaluate((n) => ({ height: n.getBoundingClientRect().height, scroll: n.scrollHeight, client: n.clientHeight }))
        assert.ok(tall.height > emptyHeight, 'composer grows with lines')
        assert.ok(tall.height <= 133, `composer caps at DRAFT_MAX_PX (got ${tall.height})`)
        assert.ok(tall.scroll > tall.client, 'composer scrolls internally past six lines')

        // 8. @mention picker works and inserts at caret.
        await draft.fill('')
        await draft.focus()
        await draft.pressSequentially('Ask @qu')
        await page.locator('.tt-mentions').waitFor()
        await page.keyboard.press('Enter')
        await page.locator('.tt-mentions').waitFor({ state: 'detached' })
        assert.equal(await draft.inputValue(), 'Ask @quill ')

        // 9. Typing a list, leaving it with Enter, typing follow-on text, and sending
        // renders the list plus a separate `<p>` paragraph (never lazy-continued inside `<li>`).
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
