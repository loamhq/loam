// Captures of the composer's + menu, for the "Take a photo" row: the phone's
// sheet at 390px and the desktop popover at 1440px, light and dark. Run from
// app/ with LOAM_PLAYWRIGHT (a playwright or playwright-core entry), LOAM_CHROME
// (a Chromium) and CAMERA_ROW_EVIDENCE (where the pictures go). It finds the
// controls by role and text that exist before and after the change, so the same
// script run in a checkout of the commit before gives the "before" pictures.
import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import path from 'node:path'
import { oneProductFixture } from './one-product-fixture.mjs'

const out = process.env.CAMERA_ROW_EVIDENCE
if (!out) throw new Error('Set CAMERA_ROW_EVIDENCE')
await mkdir(out, { recursive: true })
const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const browser = await chromium.launch({ executablePath: process.env.LOAM_CHROME, args: ['--no-sandbox', '--disable-dev-shm-usage'] })
const json = (res, body, status = 200) => { res.writeHead(status, { 'content-type': 'application/json' }); res.end(JSON.stringify(body)) }
const report = []
try {
  for (const width of [390, 1440]) for (const mode of ['light', 'dark']) {
    const phone = width < 1100
    const app = await oneProductFixture()
    const settings = { mode, theme: 'latte', size: 100 }
    app.routes['GET /v1/settings/appearance'] = (req, res) => json(res, { phone: settings, desktop: settings })
    app.routes['POST /v1/threads/a-quieter-week/attachments'] = (req, res) => json(res, { attachments: [{ path: '98_ATTACHMENTS/preview/photo.png', name: 'photo.png', size: 68, type: 'image/png' }] }, 201)
    const context = await browser.newContext({ viewport: { width, height: phone ? 844 : 900 }, colorScheme: mode, isMobile: phone, hasTouch: phone, reducedMotion: 'reduce', serviceWorkers: 'block' })
    const page = await context.newPage(); page.setDefaultTimeout(8000)
    const errors = []; page.on('pageerror', (e) => errors.push(e.message))
    try {
      await page.goto(app.url + '/threads/a-quieter-week')
      await page.locator('#draft').waitFor()
      await page.evaluate(() => document.fonts.ready)
      await page.getByTitle('Attach a file', { exact: true }).click()
      const menu = page.locator('[data-menu-title="Add to this message"], .sheet').filter({ hasText: 'Pick from Files' }).first()
      await menu.waitFor()
      await page.waitForTimeout(400)
      await page.screenshot({ path: path.join(out, `plus-${width}-${mode}.png`), animations: 'disabled' })
      const camera = page.getByRole('button', { name: /^Take a photo/ })
      const row = { width, mode, kind: await page.evaluate(() => document.documentElement.dataset.deviceKind), camera: await camera.count(),
        library: (await page.getByRole('button', { name: /^Photo or video/ }).textContent())?.trim() }
      if (await camera.count()) {
        // The row opens the camera chooser; a picture "taken" there joins the
        // draft as any picked image does.
        const chooser = page.waitForEvent('filechooser')
        await camera.click()
        const fc = await chooser
        row.chooser = await fc.element().evaluate((n) => ({ id: n.id, accept: n.accept, capture: n.getAttribute('capture'), multiple: n.multiple }))
        await fc.setFiles({ name: 'photo.png', mimeType: 'image/png', buffer: Buffer.from('89504e470d0a1a0a0000000d4948445200000001000000010806000000', 'hex') })
        await page.locator('.attach-chip, .chip, [class*="chip"]').filter({ hasText: 'photo' }).first().waitFor()
        row.chip = true
        await page.waitForTimeout(300)
        await page.screenshot({ path: path.join(out, `taken-${width}-${mode}.png`), animations: 'disabled' })
      }
      row.errors = errors
      report.push(row)
    } finally { await context.close(); await app.close?.() }
  }
} finally { await browser.close() }
console.log(JSON.stringify(report, null, 1))
for (const r of report) assert.deepEqual(r.errors, [])
