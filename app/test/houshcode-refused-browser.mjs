// Evidence that a Houshcode Claude model its gateway refused a moment ago is
// listed in the model picker, marked with why, and not offered
// (lib/loam_claude_alt.py). The real page against the fixture host; nothing
// reaches a model source.
//
// Run (from app/):
//   REFUSED_EVIDENCE=<dir> LOAM_PLAYWRIGHT=<playwright> LOAM_CHROME=<chrome> \
//     node test/houshcode-refused-browser.mjs
import assert from 'node:assert/strict'
import { mkdir, readFile } from 'node:fs/promises'
import { profileHost } from './agent-profile-host.mjs'
const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const out = process.env.REFUSED_EVIDENCE
if (!out) throw new Error('Set REFUSED_EVIDENCE')
await mkdir(out, { recursive: true })

const SOURCE = 'Houshcode'
const app = await profileHost()
const cc = app.f.providers.find((p) => p.id === 'claude-code')
const why = 'Houshcode refused hooshcode/sonnet at 23:03 UTC (403 "Claude isn\'t available for you right now"); it is tried again in a few minutes'
cc.models.push(
  { id: 'hooshcode/opus', name: 'Opus (Houshcode)', source: SOURCE, per_chat: true, work_only: true, agent_ok: false },
  { id: 'hooshcode/sonnet', name: 'Sonnet (Houshcode)', source: SOURCE, per_chat: true, work_only: true, agent_ok: false, refused: why },
  { id: 'hooshcode/haiku', name: 'Haiku (Houshcode)', source: SOURCE, per_chat: true, work_only: true, agent_ok: false })
app.f.providers.push({ id: 'opencode', name: 'OpenCode', connected: true, efforts: [], models: [
  { id: 'hooshcode/glm-5.3', name: 'Houshcode · GLM-5.3', source: SOURCE, work_only: true, agent_ok: true, efforts: [] },
  { id: 'hooshcode-gpt/gpt-6.2-sol', name: 'Houshcode · GPT-6.2-Sol', source: SOURCE, work_only: true, agent_ok: true, efforts: ['low', 'high'] },
] })

const source = await readFile(new URL('../public/app.js', import.meta.url), 'utf8')
const browser = await chromium.launch({ executablePath: process.env.LOAM_CHROME, headless: true, args: ['--no-sandbox', '--disable-dev-shm-usage'] })
try {
  for (const width of [390, 1440]) for (const theme of ['light', 'dark']) {
    const context = await browser.newContext({ viewport: { width, height: width === 390 ? 844 : 1000 }, colorScheme: theme, isMobile: width === 390, hasTouch: width === 390 })
    await context.route('**/app.js*', (route) => route.fulfill({ contentType: 'text/javascript', body: source + '\nglobalThis.__w = { threads, state, goProfile };' }))
    const page = await context.newPage()
    page.setDefaultTimeout(12000)
    const api = async (method, path, data) => { const r = await page.request.fetch(`${app.url}/api${path}`, { method, data }); assert.ok(r.ok(), `${method} ${path} ${r.status()}`); return r.json() }
    await page.goto(app.url); await page.locator('.tt-row').first().waitFor()
    const work = (await api('POST', '/threads', { persona: 'sprout', title: 'Quarterly report draft' })).id
    await api('PATCH', `/threads/${work}`, { scope: 'work' })
    await page.evaluate((id) => __w.threads.open(id), work)
    await page.waitForFunction((id) => __w.threads.st.open?.thread.id === id && !__w.threads.st.open.loading, work)
    await page.evaluate(() => __w.threads.setView('details'))
    await page.locator('.tt-scope').waitFor()
    await page.locator('.tt-details button[aria-label="Provider for Sprout"]').click()
    await page.locator('.tt-configuration-options [data-value="hooshcode"]').click()
    await page.locator('.tt-configuration-options [data-value="hooshcode/opus"]').waitFor()
    const sonnet = page.locator('.tt-configuration-options [data-value="hooshcode/sonnet"]')
    assert.match(await sonnet.innerText(), /Refused by Houshcode \(403\)/)
    assert.equal(await sonnet.getAttribute('aria-disabled'), 'true')
    assert.equal(await page.locator('.tt-configuration-options [data-value="hooshcode/opus"]').getAttribute('aria-disabled'), 'false')
    await page.locator('.tt-configuration-options').first().evaluate((n) => n.scrollIntoView({ block: 'center' }))
    await page.mouse.move(0, 0)
    await page.evaluate(async () => { await document.fonts.ready; await new Promise(requestAnimationFrame); await new Promise(requestAnimationFrame); await Promise.all([...document.querySelectorAll('[data-menu-surface]')].flatMap((n) => n.getAnimations().map((a) => a.finished.catch(() => {})))) })
    await page.screenshot({ path: `${out}/model-picker-refused-${width}-${theme}.png`, animations: 'disabled' })
    console.log(`${width} ${theme}: Sonnet marked refused and disabled; Opus offered`)
    await context.close()
  }
} finally { await browser.close(); await app.close?.() }
