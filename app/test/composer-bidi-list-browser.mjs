// Browser verification for composer Persian/RTL numbered lists, caret
// placement, English lists, manual dir override, IME composition, and zero
// directional control characters in sent text.
//
// When BIDI_PLUGIN_DIR is provided (read-only), also mounts the bidi-text
// plugin to verify real composer behavior and record concrete repro evidence
// of bidi-text's markEditor() behavior on lists.
//
// Run (from app/):
//   BIDI_EVIDENCE=<dir> BIDI_PLUGIN_DIR=<plugin-dir> LOAM_PLAYWRIGHT=<pw> LOAM_CHROME=<chrome> \
//     node test/composer-bidi-list-browser.mjs
import assert from 'node:assert/strict'
import { mkdir, readFile } from 'node:fs/promises'
import path from 'node:path'
import { profileHost } from './agent-profile-host.mjs'
const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const out = process.env.BIDI_EVIDENCE
const bidiDir = process.env.BIDI_PLUGIN_DIR

const app = await profileHost()
if (bidiDir) {
  const origPluginsRoute = app.routes['GET /v1/plugins']
  app.routes['GET /v1/plugins'] = async (req, res) => {
    let bodyStr = ''
    await origPluginsRoute(req, { writeHead() {}, end(b) { bodyStr = String(b) } })
    const parsed = JSON.parse(bodyStr)
    parsed.plugins.push({
      id: 'bidi-text', name: 'Persian text direction', version: '1.3.0', api: 0,
      kind: ['extension'], on: true, effective: true, switch: 'plugin', broken: false,
      has: { page_main: true, styles: ['page/style.css'] },
    })
    res.writeHead(200, { 'content-type': 'application/json' })
    res.end(JSON.stringify(parsed))
  }
  app.routes['GET /v1/plugins/bidi-text/files/page/main.js'] = async (req, res) => {
    res.writeHead(200, { 'content-type': 'text/javascript' })
    res.end(await readFile(path.join(bidiDir, 'page/main.js')))
  }
  app.routes['GET /v1/plugins/bidi-text/files/page/style.css'] = async (req, res) => {
    res.writeHead(200, { 'content-type': 'text/css' })
    res.end(await readFile(path.join(bidiDir, 'page/style.css')))
  }
  app.routes['GET /v1/plugins/bidi-text/files/page/fonts/Vazirmatn.woff2'] = async (req, res) => {
    res.writeHead(200, { 'content-type': 'font/woff2' })
    res.end(await readFile(path.join(bidiDir, 'page/fonts/Vazirmatn.woff2')))
  }
}

const browser = await chromium.launch({ executablePath: process.env.LOAM_CHROME, headless: true, args: ['--no-sandbox', '--disable-dev-shm-usage'] })
try {
  if (out) await mkdir(out, { recursive: true })
  for (const width of [390, 1440]) for (const theme of ['light', 'dark']) {
    const phone = width === 390
    const context = await browser.newContext({ viewport: { width, height: phone ? 844 : 1000 }, colorScheme: theme, isMobile: phone, hasTouch: phone, reducedMotion: 'reduce' })
    const page = await context.newPage(), errors = []
    page.setDefaultTimeout(12000)
    page.on('pageerror', (e) => errors.push(e.message))
    await page.goto(app.url)
    await page.locator('.tt-row').first().waitFor()
    await page.locator('.tt-row').first().click()
    const draft = page.locator('#draft')
    await draft.waitFor()
    await page.waitForTimeout(200)

    const clearDraft = async () => {
      await page.evaluate(() => {
        const d = document.querySelector('#draft')
        d.removeAttribute('dir')
        d.removeAttribute('data-bidi')
        d.value = ''
        d.dispatchEvent(new Event('input', { bubbles: true }))
      })
      await page.waitForTimeout(40)
    }

    // 1. English numbered list stays LTR and places caret inside new list item.
    await clearDraft()
    await draft.click()
    await page.keyboard.type('1. first item')
    await page.keyboard.press('Enter')
    await page.waitForTimeout(60)
    const engState = await page.evaluate(() => {
      const d = document.querySelector('#draft')
      const sel = getSelection()
      return {
        value: d.value,
        cdir: getComputedStyle(d).direction,
        selTag: sel.focusNode?.nodeName,
        selOffset: sel.focusOffset,
        olPadStart: getComputedStyle(d.querySelector('ol')).paddingInlineStart,
      }
    })
    assert.equal(engState.value, '1. first item\n2. ')
    assert.equal(engState.cdir, 'ltr')
    assert.equal(engState.selTag, 'LI')
    assert.equal(engState.selOffset, 0)
    assert.equal(engState.olPadStart, '20px')

    // 2. Manual dir="rtl" override on #draft stays RTL across Enter and list exit, with caret inside empty line.
    await clearDraft()
    await page.evaluate(() => document.querySelector('#draft').setAttribute('dir', 'rtl'))
    await draft.click()
    await page.keyboard.type('1. سلام world')
    await page.keyboard.press('Enter')
    await page.waitForTimeout(60)
    const manualList = await page.evaluate(() => {
      const d = document.querySelector('#draft')
      const sel = getSelection()
      return {
        dir: d.getAttribute('dir'),
        cdir: getComputedStyle(d).direction,
        liDir: getComputedStyle(d.querySelectorAll('li')[1]).direction,
        selTag: sel.focusNode?.nodeName,
        selOffset: sel.focusOffset,
        olPadStart: getComputedStyle(d.querySelector('ol')).paddingInlineStart,
        value: d.value,
      }
    })
    assert.equal(manualList.dir, 'rtl')
    assert.equal(manualList.cdir, 'rtl')
    assert.equal(manualList.liDir, 'rtl')
    assert.equal(manualList.selTag, 'LI')
    assert.equal(manualList.selOffset, 0)
    assert.equal(manualList.olPadStart, '20px')
    assert.doesNotMatch(manualList.value, /[\u200E\u200F\u202A-\u202E\u2066-\u2069]/)

    // Second Enter exits the list and lands caret inside <div class="ln"><br></div>, keeping manual RTL.
    await page.keyboard.press('Enter')
    await page.waitForTimeout(60)
    const manualExit = await page.evaluate(() => {
      const d = document.querySelector('#draft')
      const sel = getSelection()
      return {
        dir: d.getAttribute('dir'),
        cdir: getComputedStyle(d).direction,
        selTag: sel.focusNode?.nodeName,
        selClass: sel.focusNode?.className,
        selOffset: sel.focusOffset,
      }
    })
    assert.equal(manualExit.dir, 'rtl')
    assert.equal(manualExit.cdir, 'rtl')
    assert.equal(manualExit.selTag, 'DIV')
    assert.equal(manualExit.selClass, 'ln')
    assert.equal(manualExit.selOffset, 0)

    // 3. IME composition does not lose composition or inject directional characters.
    await clearDraft()
    await draft.click()
    await page.evaluate(() => {
      const d = document.querySelector('#draft')
      d.dispatchEvent(new CompositionEvent('compositionstart', { bubbles: true, data: '' }))
      d.textContent = '1. '
      d.dispatchEvent(new Event('input', { bubbles: true }))
    })
    assert.equal(await page.evaluate(() => document.querySelector('#draft').__composing), true)
    assert.equal(await page.evaluate(() => document.querySelector('#draft').querySelector('ol')), null, 'no DOM rebuild during IME composition')
    await page.evaluate(() => {
      const d = document.querySelector('#draft')
      d.textContent = '1. سلام'
      d.dispatchEvent(new CompositionEvent('compositionend', { bubbles: true, data: '1. سلام' }))
    })
    assert.equal(await page.evaluate(() => Boolean(document.querySelector('#draft').querySelector('ol'))), true)
    assert.doesNotMatch(await page.evaluate(() => document.querySelector('#draft').value), /[\u200E\u200F\u202A-\u202E\u2066-\u2069]/)

    // 4. With real bidi-text plugin: capture RTL caret on new empty list line AND record repro evidence.
    if (bidiDir) {
      await clearDraft()
      await draft.click()
      await page.keyboard.type('1. سلام world')
      await page.keyboard.press('Enter')
      await page.waitForTimeout(120)
      const bidiItem2 = await page.evaluate(() => {
        const d = document.querySelector('#draft')
        const sel = getSelection()
        return {
          draftDir: d.getAttribute('dir'),
          draftBidi: d.hasAttribute('data-bidi'),
          liDir: getComputedStyle(d.querySelectorAll('li')[1]).direction,
          selTag: sel.focusNode?.nodeName,
          selOffset: sel.focusOffset,
          value: d.value,
        }
      })
      assert.equal(bidiItem2.draftDir, 'rtl')
      assert.equal(bidiItem2.draftBidi, true)
      assert.equal(bidiItem2.liDir, 'rtl')
      assert.equal(bidiItem2.selTag, 'LI')
      assert.equal(bidiItem2.selOffset, 0)
      assert.doesNotMatch(bidiItem2.value, /[\u200E\u200F\u202A-\u202E\u2066-\u2069]/)
      if (out) await page.screenshot({ path: `${out}/composer-rtl-list-caret-${width}-${theme}.png`, caret: 'initial', animations: 'disabled' })

      // Repro evidence of bidi-text v1.3.0 plugin flips:
      // (a) Second Enter exits list into <ol>...</ol><div class="ln"><br></div> -> bidi-text ignores <ol> and strips dir="rtl" from #draft.
      await page.keyboard.press('Enter')
      await page.waitForTimeout(80)
      const bidiExit = await page.evaluate(() => {
        const d = document.querySelector('#draft')
        const sel = getSelection()
        return {
          html: d.innerHTML,
          draftDir: d.getAttribute('dir'),
          computedDir: getComputedStyle(d).direction,
          selTag: sel.focusNode?.nodeName,
          selClass: sel.focusNode?.className,
        }
      })
      // (b) 1. سلام API test + Enter -> bidi-text word-majority flips #draft to ltr until Persian words outnumber English.
      await clearDraft()
      await draft.click()
      await page.keyboard.type('1. سلام API test')
      await page.keyboard.press('Enter')
      await page.waitForTimeout(80)
      const bidiMajorityLtr = await page.evaluate(() => ({
        draftDir: document.querySelector('#draft').getAttribute('dir'),
        computedDir: getComputedStyle(document.querySelector('#draft')).direction,
      }))
      console.log(`${width} ${theme} bidi-text repro:`, JSON.stringify({ bidiExit, bidiMajorityLtr }))
      if (out) await page.locator('.composer-box').screenshot({ path: `${out}/composer-bidi-repro-flip-${width}-${theme}.png`, caret: 'initial', animations: 'disabled' })
    }

    assert.deepEqual(errors, [])
    console.log(`PASS ${width} ${theme}`)
    await context.close()
  }
} finally {
  await browser.close()
  await app.close?.()
}
