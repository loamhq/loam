// Real-browser check of the composer's numbered lists, against the fixture app
// (never a real thread): what is typed is kept, the field and the sent bubble
// draw the same numbers, and Shift+Enter makes a soft line inside an item.
// Run with LOAM_PLAYWRIGHT and LOAM_CHROME set, from app/.
import test from 'node:test'
import assert from 'node:assert/strict'
import { oneProductFixture } from './one-product-fixture.mjs'

test('numbered lists keep the numbers typed, at a phone and a desktop width', {
  skip: !process.env.LOAM_PLAYWRIGHT, timeout: 60000,
}, async t => {
  const { chromium } = await import(process.env.LOAM_PLAYWRIGHT)
  const app = await oneProductFixture()
  let browser
  t.after(async () => { await browser?.close(); await app.close() })
  browser = await chromium.launch({ executablePath: process.env.LOAM_CHROME, args: ['--no-sandbox'] })
  for (const size of [{ width: 390, height: 800 }, { width: 1280, height: 800 }]) {
    const page = await browser.newPage({ serviceWorkers: 'block', viewport: size })
    await page.route('**/*', route => new URL(route.request().url()).origin === app.url ? route.continue() : route.abort())
    await page.goto(`${app.url}/threads/a-quieter-week`)
    const draft = page.locator('#draft')
    const value = () => draft.evaluate(node => node.value)
    const numbers = () => draft.evaluate(node => Array.from(node.querySelectorAll('ol')).map(ol => [ol.start, ol.children.length]))
    const set = md => draft.evaluate((node, md) => { node.value = md }, md)

    // Typing `3. ` and a word: a list that starts at 3.
    await draft.click()
    await draft.pressSequentially('3. do it')
    assert.equal(await value(), '3. do it')
    assert.deepEqual(await numbers(), [[3, 1]])

    // Typed numbers survive a redraw: a paragraph between keeps the second list's own start.
    await set('1. a\n\nnote\n2. b')
    await draft.evaluate(async node => { const { setMarkdown } = await import('/compose.js'); setMarkdown(node, node.value) })
    assert.equal(await value(), '1. a\n\nnote\n2. b')
    assert.deepEqual(await numbers(), [[1, 1], [2, 1]])

    // Shift+Enter inside an item: a soft line of the same item, items below untouched.
    await set('1. ab\n2. c')
    await draft.evaluate(node => {
      const text = node.querySelector('li').firstChild
      const range = document.createRange(); range.setStart(text, 1); range.collapse(true)
      const selection = getSelection(); selection.removeAllRanges(); selection.addRange(range)
      node.focus()
    })
    await draft.press('Shift+Enter')
    assert.equal(await value(), '1. a\nb\n2. c')
    assert.equal(await draft.locator('li').count(), 2)
    assert.deepEqual(await numbers(), [[1, 2]])
    await draft.pressSequentially('X')
    assert.equal(await value(), '1. a\nXb\n2. c')

    // Backspace at the start of an item joins the previous one; undo gives it back.
    await set('1. a\n2. b')
    await draft.evaluate(node => {
      const text = node.querySelectorAll('li')[1].firstChild
      const range = document.createRange(); range.setStart(text, 0); range.collapse(true)
      const selection = getSelection(); selection.removeAllRanges(); selection.addRange(range)
      node.focus()
    })
    await draft.press('Backspace')
    assert.equal(await value(), '1. a\nb')
    assert.equal(await draft.locator('li').count(), 1)
    await draft.press('Control+z')
    assert.equal(await value(), '1. a\n2. b')

    // A skipped number is drawn and sent as typed.
    await set('2. yes\n4. no')
    assert.equal(await value(), '2. yes\n4. no')
    assert.deepEqual(await draft.evaluate(node => Array.from(node.querySelectorAll('li')).map(li => li.getAttribute('value'))), [null, '4'])
    assert.equal(await draft.evaluate(node => node.querySelector('ol').start), 2)

    // Persian items stay a list, and the number is kept.
    await set('2. سلام\n3. دنیا')
    assert.deepEqual(await numbers(), [[2, 2]])
    // Shift+Enter at the end of an item: the next number, then out on an empty item.
    const caretEnd = () => draft.evaluate(node => { node.focus(); const r = document.createRange(); r.selectNodeContents(node); r.collapse(false); const sel = getSelection(); sel.removeAllRanges(); sel.addRange(r) })
    await set('7. seven')
    await caretEnd()
    await draft.press('Shift+Enter')
    assert.equal(await value(), '7. seven\n8. ')
    await draft.pressSequentially('eight')
    await draft.press('Shift+Enter')
    await page.screenshot({ path: process.env.COMPOSER_CAPTURE ? `${process.env.COMPOSER_CAPTURE}-${size.width}.png` : undefined })
    assert.equal(await value(), '7. seven\n8. eight\n9. ')
    await draft.press('Shift+Enter')
    assert.equal(await value(), '7. seven\n8. eight\n\n')
    // Undo right after an auto-number removes just the inserted marker.
    await set('- milk')
    await caretEnd()
    await draft.press('Shift+Enter')
    assert.equal(await value(), '- milk\n- ')
    await draft.press('Control+z')
    assert.equal(await value(), '- milk')
    // Persian digits continue in Persian digits.
    await set('۱. سلام')
    await caretEnd()
    await draft.press('Shift+Enter')
    assert.equal(await value(), '۱. سلام\n۲. ')
    // Alt+Enter is a soft line even at the end of an item.
    await set('1. a')
    await caretEnd()
    await draft.press('Alt+Enter')
    assert.equal(await value(), '1. a\n')
    await page.close()
  }
})
