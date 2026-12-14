// Browser regression test and screenshot evidence for composer model picker:
// disabled models (Houshcode in a personal-scope thread, and refused models in
// composer pickers) look gray, carry an accessible reason, and cannot be
// selected via mouse, touch, or keyboard while staying selectable in work
// threads.
//
// Run (from app/):
//   DISABLED_EVIDENCE=<dir> LOAM_PLAYWRIGHT=<playwright> LOAM_CHROME=<chrome> \
//     node test/composer-disabled-models-browser.mjs
import assert from 'node:assert/strict'
import { mkdir, readFile } from 'node:fs/promises'
import { profileHost } from './agent-profile-host.mjs'
const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const out = process.env.DISABLED_EVIDENCE

const SOURCE = 'Houshcode'
const app = await profileHost()
const cc = app.f.providers.find((p) => p.id === 'claude-code')
const why = 'Houshcode refused hooshcode/sonnet at 23:03 UTC (403 "Claude isn\'t available for you right now"); it is tried again in a few minutes'
cc.models.push(
  { id: 'haiku', name: 'Haiku', refused: 'Refused by Claude (403)' },
  { id: 'hooshcode/opus', name: 'Opus (Houshcode)', source: SOURCE, per_chat: true, work_only: true, agent_ok: false },
  { id: 'hooshcode/sonnet', name: 'Sonnet (Houshcode)', source: SOURCE, per_chat: true, work_only: true, agent_ok: false, refused: why },
)
app.f.providers.push({
  id: 'opencode', name: 'OpenCode', connected: true, efforts: [], models: [
    { id: 'fireworks-ai/kimi-k3', name: 'Kimi K3', source: 'Fireworks AI' },
    { id: 'hooshcode/glm-5.3', name: 'Houshcode · GLM-5.3', source: SOURCE, work_only: true, agent_ok: true, efforts: [] },
  ],
})

const source = await readFile(new URL('../public/app.js', import.meta.url), 'utf8')
const browser = await chromium.launch({ executablePath: process.env.LOAM_CHROME, headless: true, args: ['--no-sandbox', '--disable-dev-shm-usage'] })
try {
  if (out) await mkdir(out, { recursive: true })
  for (const width of [390, 1440]) for (const theme of ['light', 'dark']) {
    const phone = width === 390
    const context = await browser.newContext({ viewport: { width, height: phone ? 844 : 1000 }, colorScheme: theme, isMobile: phone, hasTouch: phone, reducedMotion: 'reduce' })
    await context.route('**/app.js*', (route) => route.fulfill({ contentType: 'text/javascript', body: source + '\nglobalThis.__w = { threads, state };' }))
    const page = await context.newPage(), errors = []
    page.setDefaultTimeout(12000)
    page.on('pageerror', (e) => errors.push(e.message))
    const api = async (method, path, data) => { const r = await page.request.fetch(`${app.url}/api${path}`, { method, data }); assert.ok(r.ok(), `${method} ${path} ${r.status()}`); return r.json() }
    const settle = () => page.evaluate(async () => { await document.fonts.ready; await new Promise(requestAnimationFrame); await new Promise(requestAnimationFrame); await Promise.all([...document.querySelectorAll('[data-menu-surface]')].flatMap((n) => n.getAnimations().map((a) => a.finished.catch(() => {})))) })
    const tapOrClick = async (loc) => {
      const box = await loc.boundingBox()
      assert.ok(box)
      if (phone) await page.touchscreen.tap(box.x + box.width / 2, box.y + box.height / 2)
      else await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2)
    }

    await page.goto(app.url)
    await page.locator('.tt-row').first().waitFor()

    // 1. Personal-scope thread: Houshcode provider and saved Houshcode models look gray and cannot be selected.
    const personal = (await api('POST', '/threads', { persona: 'sprout', title: 'Weekend notes' })).id
    await api('PATCH', `/threads/${personal}`, { scope: 'personal' })
    await page.evaluate((id) => __w.threads.open(id), personal)
    await page.waitForFunction((id) => __w.threads.st.open?.thread.id === id && !__w.threads.st.open.loading, personal)

    const composerBtn = page.getByRole('button', { name: 'Providers & models', exact: true })
    await composerBtn.click()
    const sheet = page.getByRole('dialog', { name: 'Providers & models' })
    await sheet.waitFor()

    // Check Houshcode in Provider menu.
    await sheet.getByRole('button', { name: 'Provider for Sprout' }).click()
    const hooshProvider = page.locator('.tt-configuration-options [data-value="hooshcode"]')
    await hooshProvider.waitFor()
    assert.equal(await hooshProvider.isDisabled(), true)
    assert.equal(await hooshProvider.getAttribute('aria-disabled'), 'true')
    assert.match(await hooshProvider.innerText(), /Work threads only/)
    assert.match((await hooshProvider.getAttribute('aria-description')) || '', /Work threads only/)
    const provStyle = await hooshProvider.evaluate((n) => {
      const enabled = n.parentElement.querySelector('[data-value="claude-code"] .setrow-title')
      const title = n.querySelector('.setrow-title')
      return {
        opacity: Number.parseFloat(getComputedStyle(n).opacity),
        cursor: getComputedStyle(n).cursor,
        disabledColor: getComputedStyle(title).color,
        enabledColor: getComputedStyle(enabled).color,
      }
    })
    assert.ok(provStyle.opacity < 0.7, `expected grayed opacity, got ${provStyle.opacity}`)
    assert.equal(provStyle.cursor, 'default')
    assert.notEqual(provStyle.disabledColor, provStyle.enabledColor)

    // Mouse/touch tap on disabled Houshcode provider does nothing and keeps menu open.
    await tapOrClick(hooshProvider)
    assert.equal(await page.locator('.tt-configuration-options').count(), 1)
    assert.equal((await api('GET', `/threads/${personal}`)).thread.members[0].engine_override, null)
    // Keyboard navigation and typeahead skip disabled Houshcode provider.
    await page.keyboard.press('End')
    assert.notEqual(await page.evaluate(() => document.activeElement?.getAttribute('data-value')), 'hooshcode')
    await page.keyboard.press('h')
    assert.notEqual(await page.evaluate(() => document.activeElement?.getAttribute('data-value')), 'hooshcode')
    await page.keyboard.press('Escape')
    await sheet.getByRole('button', { name: 'Done', exact: true }).click()
    await sheet.waitFor({ state: 'detached' })

    // Saved Houshcode pick in a personal-scope thread: every Houshcode model is gray & disabled.
    await api('PATCH', `/threads/${personal}`, { engine: { sprout: 'opencode' }, model: { sprout: 'hooshcode/glm-5.3' } })
    await page.evaluate((id) => __w.threads.open(id), personal)
    await page.waitForFunction(() => __w.threads.st.open?.thread.members[0]?.model === 'hooshcode/glm-5.3')
    await composerBtn.click()
    await sheet.waitFor()
    await sheet.getByRole('button', { name: 'Model for Sprout' }).click()
    const glm = page.locator('.tt-configuration-options [data-value="hooshcode/glm-5.3"]')
    await glm.waitFor()
    assert.equal(await glm.isDisabled(), true)
    assert.equal(await glm.getAttribute('aria-disabled'), 'true')
    assert.match(await glm.innerText(), /Work threads only/)
    const modelStyle = await glm.evaluate((n) => {
      const enabled = n.parentElement.querySelector('[data-value=""] .setrow-title')
      const title = n.querySelector('.setrow-title')
      return {
        opacity: Number.parseFloat(getComputedStyle(n).opacity),
        disabledColor: getComputedStyle(title).color,
        enabledColor: getComputedStyle(enabled).color,
      }
    })
    assert.ok(modelStyle.opacity < 0.7, `expected grayed model opacity, got ${modelStyle.opacity}`)
    assert.notEqual(modelStyle.disabledColor, modelStyle.enabledColor)
    await tapOrClick(glm)
    await page.keyboard.press('End')
    assert.notEqual(await page.evaluate(() => document.activeElement?.getAttribute('data-value')), 'hooshcode/glm-5.3')
    await page.keyboard.press('g')
    assert.notEqual(await page.evaluate(() => document.activeElement?.getAttribute('data-value')), 'hooshcode/glm-5.3')
    await page.mouse.move(0, 0)
    await settle()
    if (out) await page.screenshot({ path: `${out}/composer-personal-disabled-${width}-${theme}.png`, animations: 'disabled' })
    await page.keyboard.press('Escape')
    await sheet.getByRole('button', { name: 'Done', exact: true }).click()

    // 2. Eligible work thread: Houshcode models stay selectable, while refused models look gray & stay disabled.
    const work = (await api('POST', '/threads', { persona: 'sprout', title: 'Quarterly work' })).id
    await api('PATCH', `/threads/${work}`, { scope: 'work' })
    await page.evaluate((id) => __w.threads.open(id), work)
    await page.waitForFunction((id) => __w.threads.st.open?.thread.id === id && !__w.threads.st.open.loading, work)

    await composerBtn.click()
    await sheet.waitFor()
    // Regular Claude refused model (`haiku`) is disabled in composer's Model menu.
    await sheet.getByRole('button', { name: 'Model for Sprout' }).click()
    const haiku = page.locator('.tt-configuration-options [data-value="haiku"]')
    await haiku.waitFor()
    assert.equal(await haiku.isDisabled(), true)
    assert.equal(await haiku.getAttribute('aria-disabled'), 'true')
    assert.match(await haiku.innerText(), /Refused by Claude \(403\)/)
    await tapOrClick(haiku)
    assert.equal((await api('GET', `/threads/${work}`)).thread.members[0].model, null)
    await page.keyboard.press('Escape')

    // Houshcode provider -> Houshcode models: Sonnet refused & gray; Opus selectable.
    await sheet.getByRole('button', { name: 'Provider for Sprout' }).click()
    const hooshWork = page.locator('.tt-configuration-options [data-value="hooshcode"]')
    assert.equal(await hooshWork.isDisabled(), false)
    assert.equal(await hooshWork.getAttribute('aria-disabled'), 'false')
    await hooshWork.click()
    const sonnet = page.locator('.tt-configuration-options [data-value="hooshcode/sonnet"]')
    const opus = page.locator('.tt-configuration-options [data-value="hooshcode/opus"]')
    await opus.waitFor()
    assert.equal(await sonnet.isDisabled(), true)
    assert.equal(await sonnet.getAttribute('aria-disabled'), 'true')
    assert.match(await sonnet.innerText(), /Refused by Houshcode \(403\)/)
    assert.equal(await sonnet.evaluate((n) => Number.parseFloat(getComputedStyle(n).opacity) < 0.7), true)
    assert.equal(await opus.isDisabled(), false)
    assert.equal(await opus.getAttribute('aria-disabled'), 'false')
    await tapOrClick(sonnet)
    assert.equal((await api('GET', `/threads/${work}`)).thread.members[0].model, null)
    await page.keyboard.press('s')
    assert.notEqual(await page.evaluate(() => document.activeElement?.getAttribute('data-value')), 'hooshcode/sonnet')
    await page.mouse.move(0, 0)
    await settle()
    if (out) await page.screenshot({ path: `${out}/composer-work-refused-${width}-${theme}.png`, animations: 'disabled' })
    await opus.click()
    await page.waitForFunction(() => !__w.threads.st.open.patching && __w.threads.st.open.thread.members[0].model === 'hooshcode/opus')
    assert.equal((await api('GET', `/threads/${work}`)).thread.members[0].model, 'hooshcode/opus')

    assert.deepEqual(errors, [])
    console.log(`PASS ${width} ${theme}`)
    await context.close()
  }
} finally {
  await browser.close()
  await app.close?.()
}
