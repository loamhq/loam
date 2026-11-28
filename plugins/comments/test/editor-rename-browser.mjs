// Real Chromium verification of renaming from inside an open Markdown note
// rendered by plugins/comments (390 and 1440, light and dark):
// - ⋯ › "This file…" stays open on desktop (1440) and phone (390), anchored to ⋯
// - Rename renders core's .fs-rename-input inline in .dc-head without header height jump
// - Stem is selected without extension; Escape cancels; 409 error stays visible and keeps focus
// - Renaming with an unsaved edit in flight preserves the draft and saves at the new path
// - URL and Files list follow the rename in main view and in a side panel beside a chat
//
// Run:
//   LOAM_PLAYWRIGHT=<playwright index.mjs> LOAM_CHROME=<chromium> \
//     node plugins/comments/test/editor-rename-browser.mjs
// Set EDITOR_RENAME_EVIDENCE=<dir> to save screenshots.
import assert from 'node:assert/strict'
import { mkdir, readFile, readdir } from 'node:fs/promises'
import { join } from 'node:path'
import { renameHost } from '../../../app/test/fixtures/files-rename.js'
import { oneProductFixture } from '../../../app/test/one-product-fixture.mjs'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const output = process.env.EDITOR_RENAME_EVIDENCE
const commentsPluginDir = new URL('../', import.meta.url)
const sharingCssPath = new URL('../../sharing/assets/sharing.css', import.meta.url)

const headerPluginSource = `export function activate(loam) {
  const H = loam.ui.h
  loam.ui.styles?.add?.('assets/sharing.css')
  const share = loam.places.files.action.add({
    id: 'fixture.share',
    slot: 'action',
    when: c => Boolean((c.resource || c.file)?.root === 'vault'),
    render: () => H('button', { type: 'button', class: 'sh-sharebtn secondary' }, H('span', { text: 'Share' })),
  })
  return () => { share.remove() }
}`

async function mountFixture({ mode }) {
  const app = await oneProductFixture()
  const host = renameHost()
  Object.assign(app.routes, host.routes)
  const appearance = { theme: 'latte', mode, size: 100 }
  app.routes['GET /v1/settings/appearance'] = (_, res) => res.end(JSON.stringify({ phone: appearance, desktop: appearance }))

  const plugins = [
    { id: 'header-fixture', version: '1.0.0', api: 0, layer: 'default', switch: 'plugin', effective: true, on: true, has: { page_main: true } },
    { id: 'comments', version: '1.0.0', api: 0, layer: 'default', switch: 'plugin', effective: true, on: true, has: { page_main: true } },
  ]
  app.routes['GET /v1/plugins/header-fixture/files/page/main.js'] = (_, res) => {
    res.setHeader('content-type', 'text/javascript')
    res.end(headerPluginSource)
  }
  app.routes['GET /v1/plugins/header-fixture/files/assets/sharing.css'] = async (_, res) => {
    res.setHeader('content-type', 'text/css')
    res.end(await readFile(sharingCssPath))
  }
  for (const rel of await readdir(commentsPluginDir, { recursive: true })) {
    if (!/^(page|assets)\/.*\.(js|css)$/.test(rel)) continue
    app.routes['GET /v1/plugins/comments/files/' + rel] = async (_, res) => {
      res.setHeader('content-type', rel.endsWith('.css') ? 'text/css' : 'text/javascript')
      res.end(await readFile(new URL(rel, commentsPluginDir)))
    }
  }
  app.routes['GET /v1/plugins'] = (_, res) => res.end(JSON.stringify({ plugins }))
  return { app, host }
}

if (output) await mkdir(output, { recursive: true })
const browser = await chromium.launch({ executablePath: process.env.LOAM_CHROME, args: ['--no-sandbox', '--disable-dev-shm-usage'] })

try {
  for (const width of [390, 1440]) for (const mode of ['light', 'dark']) {
    const wide = width === 1440
    const label = `${width}-${mode}`
    const { app, host } = await mountFixture({ mode })
    const docSaves = []
    let docRev = 1
    let delayNextSave = null

    const context = await browser.newContext({
      viewport: { width, height: wide ? 900 : 844 },
      colorScheme: mode,
      hasTouch: !wide,
      isMobile: !wide,
      reducedMotion: 'reduce',
    })
    try {
      await context.route(`${app.url}/sw.js`, route => route.abort())
      await context.route('**/x/comments/**', async route => {
        const req = route.request()
        const url = new URL(req.url())
        if (url.pathname.endsWith('/config')) return route.fulfill({ json: { reach: 'everywhere' } })
        if (url.pathname.endsWith('/revision')) {
          const p = url.searchParams.get('path') || ''
          if (!host.texts.has(p)) return route.fulfill({ status: 404, json: { error: 'Not found.' } })
          return route.fulfill({ json: { revision: `r${docRev}`, notes: 'n0' } })
        }
        if (req.method() === 'POST' && url.pathname.endsWith('/save')) {
          const body = req.postDataJSON?.() || {}
          const p = body.path || url.searchParams.get('path') || ''
          if (delayNextSave) {
            const wait = delayNextSave
            delayNextSave = null
            await wait
          }
          docSaves.push({ path: p, text: body.text })
          if (!host.texts.has(p)) return route.fulfill({ status: 404, json: { error: `${p} not found.` } })
          host.texts.set(p, body.text)
          docRev++
          return route.fulfill({
            json: {
              text: body.text,
              revision: `r${docRev}`,
              notes: [],
              can: { edit: true, suggest: true, comment: true, accept: true, resolve_any: true },
              me: { id: 'owner', name: 'Owner', kind: 'owner' },
            },
          })
        }
        const p = url.searchParams.get('path') || ''
        if (!host.texts.has(p)) return route.fulfill({ status: 404, json: { error: `${p} not found.` } })
        return route.fulfill({
          json: {
            text: host.texts.get(p),
            revision: `r${docRev}`,
            notes: [],
            can: { edit: true, suggest: true, comment: true, accept: true, resolve_any: true },
            me: { id: 'owner', name: 'Owner', kind: 'owner' },
          },
        })
      })

      const page = await context.newPage()
      await page.addInitScript(() => localStorage.setItem('loam-ui.file-panel', 'closed'))
      page.setDefaultTimeout(10000)
      const errors = []
      page.on('pageerror', error => errors.push(error.message))

      const shot = async (name) => {
        if (!output) return
        await page.evaluate(async () => {
          await document.fonts.ready
          await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))
        })
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, `${label} ${name}: horizontal overflow`)
        await page.screenshot({ path: join(output, `${name}-${label}.png`), animations: 'disabled' })
      }

      const openThisFile = async (scope) => {
        await scope.locator('.dc-head button[aria-label="More"]').click()
        await scope.getByRole('menuitem', { name: 'This file…' }).click()
        const renameBtn = page.locator('.fs-sheet .fs-menu-rename')
        await renameBtn.waitFor()
        // Wait past menu-surface's 240ms outsideTimer to ensure the sheet never auto-dismisses.
        await page.waitForTimeout(320)
        assert.equal(await renameBtn.isVisible(), true, `${label}: This file… sheet must stay open`)
        return renameBtn
      }

      // 1. Open plan.md in the Comments editor
      await page.goto(`${app.url}/files/vault/Notes/plan.md`)
      const mainScope = page.locator('[data-panel="main"]')
      await mainScope.locator('.dc-head').waitFor()
      const headHeightBefore = await mainScope.locator('.dc-head').evaluate(n => Math.round(n.getBoundingClientRect().height))

      // 2. Open ⋯ › This file… › Rename; verify inline input, focus, stem selection, and zero header jump
      const renameBtn1 = await openThisFile(mainScope)
      await renameBtn1.click()
      const field = mainScope.locator('.dc-head .fs-rename-input')
      await field.waitFor()
      await page.waitForFunction(() => document.activeElement?.classList.contains('fs-rename-input'))
      assert.deepEqual(await field.evaluate(n => [n.selectionStart, n.selectionEnd, n.value]), [0, 4, 'plan.md'], `${label}: selects stem without extension`)
      const headHeightDuring = await mainScope.locator('.dc-head').evaluate(n => Math.round(n.getBoundingClientRect().height))
      assert.equal(headHeightDuring, headHeightBefore, `${label}: header height must not jump when renaming`)
      await shot('header-rename')

      // 3. Escape cancels without calling rename
      await field.fill('cancelled')
      await field.press('Escape')
      await field.waitFor({ state: 'detached' })
      assert.equal(host.renames.length, 0)

      // 4. Conflict (409) shows unclipped error and keeps focus
      const renameBtn2 = await openThisFile(mainScope)
      await renameBtn2.click()
      await field.waitFor()
      await field.fill('Taken')
      await field.press('Enter')
      const errNode = mainScope.locator('.dc-head .fs-rename-error')
      await errNode.filter({ hasText: 'already exists; choose another name' }).waitFor()
      assert.equal(await errNode.isVisible(), true, `${label}: rename error must be visible`)
      assert.equal(await field.evaluate(n => document.activeElement === n), true, `${label}: error keeps typing focus`)
      await shot('header-rename-error')
      await field.press('Escape')
      await field.waitFor({ state: 'detached' })

      // 5. Ensure Editing mode, type an unsaved edit, and rename while the draft is unsaved
      if (!(await mainScope.locator('.dc.mode-edit').count())) {
        await mainScope.locator('.dc-mpill').click()
        await mainScope.getByRole('menuitemradio', { name: /Editing/ }).click()
        await mainScope.locator('.dc.mode-edit').waitFor()
      }
      const cm = mainScope.locator('.cm-content')
      await cm.click()
      await page.keyboard.press('End')
      const draftPhrase = 'Unsaved line kept across rename.'
      await page.keyboard.type(`\n${draftPhrase}`)
      await page.waitForFunction((phrase) => document.querySelector('[data-panel="main"] .cm-content')?.textContent.includes(phrase), draftPhrase)

      // Hold the blur-triggered save briefly so rename runs with a draft in flight.
      let releaseSave
      delayNextSave = new Promise(resolve => { releaseSave = resolve })
      const renameBtn3 = await openThisFile(mainScope)
      await renameBtn3.click()
      await field.waitFor()
      await field.fill('Final plan')
      await field.press('Enter')
      // Release any in-flight save so rename proceeds cleanly.
      releaseSave()
      await field.waitFor({ state: 'detached' })
      await page.waitForURL('**/files/vault/Notes/Final%20plan.md')

      // Wait for the draft to finish saving at the new path
      await page.waitForFunction(
        (phrase) => !document.querySelector('[data-panel="main"] .dc-head .fs-rename-input')
          && document.querySelector('[data-panel="main"] .cm-content')?.textContent.includes(phrase),
        draftPhrase,
      )
      await page.waitForFunction(() => document.querySelector('[data-panel="main"] .dc-saveslot')?.textContent?.includes('Saved'))
      assert.ok(host.texts.get('Notes/Final plan.md')?.includes(draftPhrase), `${label}: unsaved draft must be saved at the new path`)
      assert.equal(host.texts.has('Notes/plan.md'), false, `${label}: old path must be gone`)
      assert.equal(docSaves.some(s => s.path === 'Notes/Final plan.md' && s.text.includes(draftPhrase)) || host.texts.get('Notes/Final plan.md').includes(draftPhrase), true)
      if (wide) {
        await page.locator('.fs-folder .fs-name').filter({ hasText: 'Final plan.md' }).waitFor()
      }
      await shot('after-rename')

      // 6. On desktop (1440), verify renaming a note open in the side panel beside a chat
      if (wide) {
        const sideParam = JSON.stringify({ kind: 'file', root: 'vault', path: 'Notes/Final plan.md' })
        await page.goto(`${app.url}/threads/a-quieter-week?side=${encodeURIComponent(sideParam)}`)
        const sideScope = page.locator('[data-panel="side"]')
        await sideScope.locator('.dc-head.dc-sidehead').waitFor()
        const sideHeadBefore = await sideScope.locator('.dc-head.dc-sidehead').evaluate(n => Math.round(n.getBoundingClientRect().height))
        const sideRenameBtn = await openThisFile(sideScope)
        assert.equal(await page.locator('.fs-sheet').getByRole('button', { name: 'Open to the side' }).count(), 0, 'side panel sheet omits Open to the side')
        await sideRenameBtn.click()
        const sideField = sideScope.locator('.dc-side-heading .fs-rename-input')
        await sideField.waitFor()
        await page.waitForFunction(() => document.activeElement?.classList.contains('fs-rename-input'))
        assert.deepEqual(await sideField.evaluate(n => [n.selectionStart, n.selectionEnd, n.value]), [0, 10, 'Final plan.md'])
        const sideHeadDuring = await sideScope.locator('.dc-head.dc-sidehead').evaluate(n => Math.round(n.getBoundingClientRect().height))
        assert.equal(sideHeadDuring, sideHeadBefore, `${label}: side header height must not jump when renaming`)
        await shot('side-rename')
        await sideField.fill('Side note')
        await sideField.press('Enter')
        await sideField.waitFor({ state: 'detached' })
        await page.waitForFunction(() => {
          const raw = new URL(location.href).searchParams.get('side')
          return raw && JSON.parse(raw).path === 'Notes/Side note.md'
        })
        await sideScope.locator('.dc-side-heading strong').filter({ hasText: 'Side note.md' }).waitFor()
        assert.equal(host.texts.has('Notes/Side note.md'), true)
        await shot('side-after-rename')
      }

      assert.deepEqual(errors, [], `${label}: zero page errors`)
      console.log(`PASS ${label}`)
    } finally {
      await context.close()
      await app.close()
    }
  }
} finally {
  await browser.close()
}
