// Evidence for work-only models in the pickers (lib/loam_work_scope.py):
// the real page against the fixture host, synthetic threads and agents, a
// fixture catalog. Nothing reaches a model source.
//
// Run (from app/):
//   WORK_SOURCE_EVIDENCE=<dir> LOAM_PLAYWRIGHT=<playwright> LOAM_CHROME=<chrome> \
//     node test/work-source-browser.mjs
import assert from 'node:assert/strict'
import { mkdir, readFile } from 'node:fs/promises'
import { profileHost } from './agent-profile-host.mjs'
const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const out = process.env.WORK_SOURCE_EVIDENCE
if (!out) throw new Error('Set WORK_SOURCE_EVIDENCE')
await mkdir(out, { recursive: true })

const SOURCE = 'Houshcode'
const app = await profileHost()
const cc = app.f.providers.find((p) => p.id === 'claude-code')
cc.models.push(
  { id: 'hooshcode/opus', name: 'Opus (Houshcode)', source: SOURCE, per_chat: true, work_only: true, agent_ok: false },
  { id: 'hooshcode/sonnet', name: 'Sonnet (Houshcode)', source: SOURCE, per_chat: true, work_only: true, agent_ok: false })
app.f.providers.push({ id: 'opencode', name: 'OpenCode', connected: true, efforts: [], models: [
  { id: 'fireworks-ai/kimi-k3', name: 'Kimi K3', source: 'Fireworks AI' },
  { id: 'hooshcode/glm-5.3', name: 'Houshcode · GLM-5.3', source: SOURCE, work_only: true, agent_ok: true, efforts: [] },
  { id: 'hooshcode-gpt/gpt-6.3-astra', name: 'Houshcode · GPT-6.3-Astra', source: SOURCE, work_only: true, agent_ok: true, efforts: ['low', 'high'] },
] })
app.f.workModels.sprout = { provider: 'opencode', model: 'hooshcode/glm-5.3', available: true, reason: null }
const profile = app.profiles.get('sprout')
profile.defaults.work_model = 'hooshcode/glm-5.3'
profile.defaults.work = { provider: 'opencode', model: 'hooshcode/glm-5.3', available: true, reason: null }

const source = await readFile(new URL('../public/app.js', import.meta.url), 'utf8')
const browser = await chromium.launch({ executablePath: process.env.LOAM_CHROME, headless: true, args: ['--no-sandbox', '--disable-dev-shm-usage'] })
const shots = []
try {
  for (const width of [390, 1440]) for (const theme of ['light', 'dark']) {
    const context = await browser.newContext({ viewport: { width, height: width === 390 ? 844 : 1000 }, colorScheme: theme, isMobile: width === 390, hasTouch: width === 390 })
    await context.route('**/app.js*', (route) => route.fulfill({ contentType: 'text/javascript', body: source + '\nglobalThis.__w = { threads, state, goProfile };' }))
    const page = await context.newPage(), errors = []
    page.setDefaultTimeout(12000); page.on('pageerror', (e) => errors.push(e.message))
    const settle = () => page.evaluate(async () => { await document.fonts.ready; await new Promise(requestAnimationFrame); await new Promise(requestAnimationFrame); await Promise.all([...document.querySelectorAll('[data-menu-surface]')].flatMap((n) => n.getAnimations().map((a) => a.finished.catch(() => {})))) })
    const shot = async (name) => { await page.mouse.move(0, 0); await settle(); const file = `${out}/${name}-${width}-${theme}.png`; await page.screenshot({ path: file, animations: 'disabled' }); shots.push(file) }
    const api = async (method, path, data) => { const r = await page.request.fetch(`${app.url}/api${path}`, { method, data }); assert.ok(r.ok(), `${method} ${path} ${r.status()}`); return r.json() }
    const details = async (id) => {
      await page.evaluate((id) => __w.threads.open(id), id)
      await page.waitForFunction((id) => __w.threads.st.open?.thread.id === id && !__w.threads.st.open.loading, id)
      await page.evaluate(() => __w.threads.setView('details'))
      await page.locator('.tt-scope').waitFor()
    }
    const into = (selector) => page.locator(selector).first().evaluate((n) => n.scrollIntoView({ block: 'start' }))
    const control = (label) => page.locator(`.tt-details button[aria-label="${label}"]`)
    await page.goto(app.url); await page.locator('.tt-row').first().waitFor()

    // 1. A thread marked work: the member's pick under the one source.
    const work = (await api('POST', '/threads', { persona: 'sprout', title: 'Quarterly report draft' })).id
    await api('PATCH', `/threads/${work}`, { scope: 'work' })
    const member = async () => (await api('GET', `/threads/${work}`)).thread.members[0]
    const waitForPick = async (engine, model, effort = null) => {
      await page.waitForFunction(({ model, effort }) => {
        const m = __w.threads.st.open.thread.members[0]
        return !__w.threads.st.open.patching && m.model === model && m.effort === effort
      }, { model, effort })
      const saved = await member()
      assert.equal(saved.engine_override, engine); assert.equal(saved.model, model); assert.equal(saved.effort, effort)
    }
    const showChat = async () => {
      await page.evaluate((id) => __w.threads.open(id), work)
      await page.waitForFunction((id) => __w.threads.st.open?.thread.id === id && !__w.threads.st.open.loading, work)
      await page.evaluate(() => __w.threads.setView(null))
    }
    const composer = page.getByRole('button', { name: 'Providers & models', exact: true })
    const sheet = page.getByRole('dialog', { name: 'Providers & models' })
    const choose = (value) => page.locator(`.tt-configuration-options [data-value="${value}"]`)
    await showChat()
    const inheritedTip = await composer.getAttribute('title')
    const inheritedMark = await composer.locator('[data-mark]').getAttribute('data-mark')
    await composer.click()
    await sheet.getByRole('button', { name: 'Model for Sprout' }).click()
    await page.locator('.tt-configuration-options [role=option]').first().waitFor()
    const inheritedOptions = await page.locator('.tt-configuration-options [role=option]').evaluateAll((n) => n.map((x) => x.getAttribute('data-value')))
    console.log(`${width} ${theme} inherited model menu: ${inheritedOptions.join(', ')}; ${inheritedMark}; ${inheritedTip}`)
    assert.ok(inheritedOptions.includes('hooshcode-gpt/gpt-6.3-astra'))
    assert.equal(inheritedMark, 'houshcode'); assert.match(inheritedTip, /Houshcode · GLM-5\.3/)
    await shot('composer-work-models')
    await choose('hooshcode-gpt/gpt-6.3-astra').click()
    await waitForPick('opencode', 'hooshcode-gpt/gpt-6.3-astra')
    await sheet.getByRole('button', { name: 'Thinking for Sprout' }).click()
    await choose('high').click()
    await waitForPick('opencode', 'hooshcode-gpt/gpt-6.3-astra', 'high')
    await sheet.getByRole('button', { name: 'Done', exact: true }).click()
    const explicitTip = await composer.getAttribute('title')
    assert.equal((explicitTip.match(/Houshcode/g) ?? []).length, 1)
    assert.match(explicitTip, /GPT-6\.3-Astra · Thinking: high/)
    assert.equal(await composer.locator('[data-mark]').getAttribute('data-mark'), 'houshcode')
    await shot('composer-work-saved')

    await details(work)
    await into('.tt-scope')
    assert.equal(await page.locator('.tt-scope-chip.on').innerText(), 'Work')
    assert.match(await control('Model for Sprout').innerText(), /GPT-6\.3-Astra/)
    await shot('work-thread-details')
    await control('Provider for Sprout').click()
    const sourceRow = page.locator(`.tt-configuration-options [data-value="hooshcode"]`)
    await sourceRow.waitFor(); assert.equal(await sourceRow.getAttribute('aria-disabled'), 'false')
    await shot('work-provider-menu')
    await sourceRow.click()
    await page.locator('.tt-configuration-options [data-value="hooshcode/opus"]').waitFor()
    assert.deepEqual(await page.locator('.tt-configuration-options [role=option]').evaluateAll((n) => n.map((x) => x.getAttribute('data-value'))),
      ['', 'hooshcode/opus', 'hooshcode/sonnet', 'hooshcode/glm-5.3', 'hooshcode-gpt/gpt-6.3-astra'])
    await shot('work-source-models')
    await choose('hooshcode/opus').click()
    await waitForPick('claude-code', 'hooshcode/opus')
    await into('.tt-scope')
    await shot('work-picked')
    await control('Model for Sprout').click()
    await choose('').click()
    await waitForPick(null, null)
    await control('Model for Sprout').click()
    await choose('hooshcode/glm-5.3').click()
    await waitForPick('opencode', 'hooshcode/glm-5.3')
    await control('Provider for Sprout').click()
    await choose('opencode').click()
    await waitForPick('opencode', null)
    await control('Model for Sprout').click()
    await choose('fireworks-ai/kimi-k3').waitFor()
    assert.equal(await choose('hooshcode/glm-5.3').count(), 0)
    await page.keyboard.press('Escape')

    const inherited = app.f.workModels.sprout
    app.f.workModels.sprout = { ...inherited, model: 'hooshcode-gpt/gpt-6.3-astra' }
    try {
      await api('PATCH', `/threads/${work}`, { engine: { sprout: null }, scope: 'work' })
      await showChat()
      await composer.click()
      await sheet.getByRole('button', { name: 'Thinking for Sprout' }).click()
      await choose('low').click()
      await waitForPick('opencode', 'hooshcode-gpt/gpt-6.3-astra', 'low')
      await sheet.getByRole('button', { name: 'Done', exact: true }).click()
    } finally { app.f.workModels.sprout = inherited }

    // 2. A thread with messages that is not marked: a saved pick is kept and
    //    says why it will not run; the source cannot be chosen; marking it
    //    work asks first.
    const old = 'a-quieter-week'
    const who = (await api('GET', `/threads/${old}`)).thread.members[0].persona
    const label = (await page.evaluate((p) => __w.threads.catalog().find((a) => a.id === p)?.name, who)) ?? who
    await api('PATCH', `/threads/${old}`, { engine: { [who]: 'opencode' }, model: { [who]: 'hooshcode/glm-5.3' } })
    await details(old)
    await into('.tt-scope')
    await page.locator('.tt-work-note').first().waitFor()
    await shot('unmarked-refused')
    await control(`Provider for ${label}`).click()
    const off = page.locator(`.tt-configuration-options [data-value="hooshcode"]`)
    await off.waitFor(); assert.equal(await off.getAttribute('aria-disabled'), 'true')
    await shot('unmarked-provider-menu')
    await page.keyboard.press('Escape')
    await page.locator('.tt-scope-chip', { hasText: 'Work' }).click()
    await page.locator('.tt-scope-confirm').waitFor()
    await into('.tt-scope')
    await shot('unmarked-confirm')

    // 2b. The header chip: Work or Personal and whether it was automatic.
    const headChip = page.locator('.tt-scope-head')
    await page.evaluate((id) => { __w.threads.setView?.('thread'); __w.threads.st.manage = false; return __w.threads.open(id) }, work)
    await headChip.waitFor()
    assert.equal(await headChip.innerText(), 'Work')
    await shot('header-chip-work-owner')
    await page.evaluate((id) => { __w.threads.st.open.thread.scope_by = 'auto'; __w.threads.st.open.thread.scope = 'work' }, work)
    await page.evaluate(() => __w.threads.setView?.('thread')); await page.evaluate(() => globalThis.dispatchEvent(new Event('resize')))
    assert.match(await headChip.innerText(), /^Work( · auto)?$/)
    await headChip.click()
    await page.waitForFunction(() => __w.threads.st.open.thread.scope === 'personal')
    assert.equal(await headChip.innerText(), 'Personal')
    await shot('header-chip-personal-owner')
    await api('PATCH', `/threads/${work}`, { scope: null })
    await page.evaluate((id) => __w.threads.open(id), work)
    await page.waitForFunction(() => __w.threads.st.open.thread.scope == null && !__w.threads.st.open.loading)
    assert.equal(await headChip.innerText(), 'Personal · auto')
    await shot('header-chip-auto')

    // 3. The agent's profile: its model in work threads.
    await page.evaluate(() => { __w.state.sheet = null; __w.goProfile('sprout') })
    await page.getByRole('tab', { name: 'Settings', exact: true }).click()
    const row = page.locator('select[aria-label="In work threads"]')
    await row.waitFor(); assert.equal(await row.inputValue(), 'hooshcode/glm-5.3')
    await row.evaluate((n) => n.scrollIntoView({ block: 'center' }))
    await shot('profile-work-model')
    assert.deepEqual(errors, [])
    await context.close()
  }
} finally {
  await browser.close(); await app.close()
}
console.log(shots.join('\n'))
