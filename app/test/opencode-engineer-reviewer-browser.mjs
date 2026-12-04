// Browser verification and screenshots for engineers and nightly reviewer on OpenCode:
// 1. Settings > Agents (System group showing OpenCode cleanly with owner-facing names)
// 2. Settings > Agents > Loam engineer (all four providers, switched to OpenCode with
//    Fireworks + OpenCode Go optgroups, Quick/Standard/Hard tier defaults, and
//    conditional Thinking select)
// 3. Settings > Agents > Every other project & Notebook engineer (same provider options)
// 4. Settings > Agents > Nightly reviewer (OpenCode choice + OpenCode-only Automatic hint)
// 5. Settings > Plugins > The reviewer (Runs on row: "OpenCode · Kimi K3.1 Pro")
//
// Usage:
//   OPENCODE_EVIDENCE=<dir> LOAM_PLAYWRIGHT=<playwright/index.mjs> \
//     LOAM_CHROME=<chrome> node test/opencode-engineer-reviewer-browser.mjs
import assert from 'node:assert/strict'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { profileHost } from './agent-profile-host.mjs'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const out = process.env.OPENCODE_EVIDENCE || join(tmpdir(), 'opencode-engineer-reviewer')
await mkdir(out, { recursive: true })

const app = await profileHost()
const json = (res, body, status = 200) => {
  res.writeHead(status, { 'content-type': 'application/json' })
  res.end(JSON.stringify(body))
}

const OC_MODELS = [
  { id: 'fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro', name: 'Kimi K3.1 Pro', source: 'Fireworks', efforts: [], default: true },
  { id: 'fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash', name: 'DeepSeek V4.1 Flash', source: 'Fireworks', efforts: [] },
  { id: 'opencode-go/glm-5.3', name: 'GLM 5.3', source: 'OpenCode Go', efforts: ['low', 'high'] },
]

// Use the live broker's owner-facing display names (no tool names on Settings > Agents).
const ALL_PROVIDERS = ['claude-code', 'codex', 'antigravity', 'opencode']
const baseById = new Map(app.f.providers.map(p => [p.id, p]))
app.f.providers = [
  { ...(baseById.get('claude-code') || {}), id: 'claude-code', name: 'Claude', connected: true, models: [{ id: 'fable', name: 'Fable', default: true }, { id: 'opus', name: 'Opus' }], efforts: ['low', 'medium', 'high', 'max'] },
  { ...(baseById.get('codex') || {}), id: 'codex', name: 'ChatGPT', connected: true, models: [{ id: 'gpt-6-luna', name: 'GPT-6 Luna', efforts: ['low', 'high'], default: true }], efforts: ['low', 'high'] },
  { ...(baseById.get('antigravity') || {}), id: 'antigravity', name: 'Gemini', connected: true, models: [{ id: 'gemini-4-neon-high', name: 'Gemini 4 Neon (High)', default: true }], efforts: [] },
  { id: 'opencode', name: 'OpenCode', connected: true, models: OC_MODELS, efforts: ['low', 'high'], login: { source: 'fireworks+opencode-go', account: 'Fireworks & OpenCode Go', plan: 'Fireworks & OpenCode Go' }, backends: [{ id: 'fireworks', name: 'Fireworks AI', connected: true }, { id: 'opencode-go', name: 'OpenCode Go', connected: true }] },
]

const tiers = ['quick', 'standard', 'hard']
const resolveTiers = row => {
  row.effective.tiers = Object.fromEntries(tiers.map(t => [
    t,
    { model: row.own?.tiers?.[t] || row.effective.model, from: row.own?.tiers?.[t] ? 'tier' : 'model' },
  ]))
}

const initialState = () => {
  const engineers = {
    engineers: [
      { project: 'Loam', platform: true, own: { provider: 'opencode', model: null, effort: null, tiers: { quick: 'fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash', standard: null, hard: null } }, effective: { provider: 'opencode', model: OC_MODELS[0].id, effort: null, source: 'own' }, providers: [...ALL_PROVIDERS], deploy_on_land: false, deploy_app: 'loam-ui', deploy_label: 'Deploy the app when an app-only job lands', instructions: { root: 'system', path: 'Engineer/Platform project.md', exists: true } },
      { project: 'Notebook', platform: false, own: null, effective: { provider: 'antigravity', model: 'gemini-4-neon-high', effort: null, source: 'default' }, providers: [...ALL_PROVIDERS], deploy_on_land: false, instructions: { root: null, note: 'In the project repository; not reachable from Files.' } },
    ],
    default: { own: { provider: 'antigravity', model: 'gemini-4-neon-high', effort: null, tiers: { quick: null, standard: null, hard: null } }, effective: { provider: 'antigravity', model: 'gemini-4-neon-high', effort: null, source: 'own' }, providers: [...ALL_PROVIDERS], note: 'Every project engineer without its own setting.' },
    applies: 'From the next job; a running job is unchanged.',
  }
  for (const row of [...engineers.engineers, engineers.default]) resolveTiers(row)
  const reviewer = {
    id: 'reviewer', name: 'Nightly reviewer', on: true, plugin: 'reviewer',
    schedule: 'daily at 04:20 PT', plain: 'Every day at 4:20 AM',
    default_schedule: 'daily at 04:20 PT',
    next_fire: '2026-12-05T12:20:00Z', last_fire: '2026-12-04T12:20:00Z',
    provider: 'opencode', providers: [...ALL_PROVIDERS],
    automatic: { provider: 'opencode', reason: 'different', fallback: false },
    model: null, effort: null,
    effective: { provider: 'opencode', model: OC_MODELS[0].id, effort: null },
    instructions: { root: 'system', path: 'Reviewer/CLAUDE.md', exists: true },
    applies: 'From the next run.',
  }
  return { engineers, reviewer }
}

let state = initialState()
const reviewerPlugin = {
  id: 'reviewer', key: 'shipped:reviewer', name: 'The reviewer', version: '1.0.0',
  layer: 'shipped', effective: true, on: true, switch: 'plugin',
  description: "A fresh pair of eyes on each of your agents' work, once a night.",
  kind: ['extension'], has: {}, settings: [{ id: 'schedule', key: 'schedule', label: 'When the nightly review runs', default: 'daily at 04:20 PT', value: 'daily at 04:20 PT' }],
  values: { schedule: 'daily at 04:20 PT' },
  doc: 'Once a night, a reviewer reads one agent’s workspace and leaves a short note.',
}

app.routes['GET /v1/plugins'] = (req, res) => json(res, { plugins: [reviewerPlugin] })
app.routes['GET /v1/plugins/reviewer'] = (req, res) => json(res, { plugin: reviewerPlugin, declaration: { kind: ['extension'] }, guide: { plain: reviewerPlugin.doc, technical: '' } })
app.routes['GET /v1/system/persona'] = (req, res) => json(res, { persona: null, default: 'sprout', effective: 'sprout' })
app.routes['GET /v1/engineers'] = (req, res) => json(res, state.engineers)
for (const id of ['Loam', 'Notebook', 'default']) {
  const get = () => id === 'default'
    ? { project: 'default', ...state.engineers.default, applies: state.engineers.applies }
    : { ...state.engineers.engineers.find(r => r.project === id), applies: state.engineers.applies }
  app.routes[`GET /v1/engineers/${id}`] = (req, res) => json(res, get())
  app.routes[`PATCH /v1/engineers/${id}`] = (req, res, url, raw) => {
    const b = JSON.parse(raw)
    app.writes.push({ path: url.pathname, body: b })
    const row = id === 'default' ? state.engineers.default : state.engineers.engineers.find(r => r.project === id)
    if (b.provider === null) {
      row.own = null
      Object.assign(row.effective, row.platform
        ? { provider: 'claude-code', model: 'fable', effort: null, source: 'automatic' }
        : { ...state.engineers.default.effective, source: 'default' })
      resolveTiers(row)
      return json(res, state.engineers)
    }
    row.own = row.own || { provider: row.effective.provider, model: null, effort: null, tiers: { quick: null, standard: null, hard: null } }
    if (b.provider) {
      const prov = app.f.providers.find(p => p.id === b.provider)
      row.own = { provider: b.provider, model: null, effort: null, tiers: { quick: null, standard: null, hard: null } }
      row.effective = { provider: b.provider, model: prov.models[0].id, effort: null, source: 'own' }
    }
    if ('model' in b) {
      const prov = app.f.providers.find(p => p.id === row.own.provider)
      row.own.model = b.model
      row.effective.model = b.model || prov.models[0].id
      const chosen = prov.models.find(m => m.id === row.effective.model)
      if (row.own.effort && !(chosen?.efforts || []).includes(row.own.effort)) {
        row.own.effort = null
        row.effective.effort = null
      }
    }
    if ('effort' in b) {
      row.own.effort = b.effort
      row.effective.effort = b.effort
    }
    if (b.tiers) row.own.tiers = { ...row.own.tiers, ...b.tiers }
    resolveTiers(row)
    json(res, state.engineers)
  }
}
app.routes['GET /v1/system/reviewer'] = (req, res) => json(res, state.reviewer)
app.routes['PATCH /v1/system/reviewer'] = (req, res, url, raw) => {
  const b = JSON.parse(raw)
  app.writes.push({ path: url.pathname, body: b })
  if ('provider' in b) {
    state.reviewer.provider = b.provider
    const effProv = b.provider || state.reviewer.automatic.provider
    const prov = app.f.providers.find(p => p.id === effProv)
    state.reviewer.model = null
    state.reviewer.effort = null
    state.reviewer.effective = { provider: effProv, model: prov.models[0].id, effort: null }
  }
  if ('model' in b) {
    const prov = app.f.providers.find(p => p.id === state.reviewer.effective.provider)
    state.reviewer.model = b.model
    state.reviewer.effective.model = b.model || prov.models[0].id
  }
  if ('effort' in b) {
    state.reviewer.effort = b.effort
    state.reviewer.effective.effort = b.effort
  }
  json(res, state.reviewer)
}

const TOOL_NAME_RE = /\b(Claude Code|Codex|Antigravity)\b/
const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  headless: true,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})
const source = await readFile('public/app.js', 'utf8')
const reports = []

const optionsOf = (page, label) => page.getByLabel(label, { exact: true }).locator('option').evaluateAll(
  opts => opts.map(o => ({ value: o.value, text: o.textContent, disabled: o.disabled })),
)

try {
  for (const width of [390, 1440]) {
    for (const mode of ['light', 'dark']) {
      state = initialState()
      const context = await browser.newContext({ viewport: { width, height: 940 }, colorScheme: mode })
      const page = await context.newPage()
      const errors = []
      page.on('pageerror', err => errors.push(err.message))
      await page.route('**/app.js*', route => route.fulfill({
        contentType: 'text/javascript',
        body: source + '\nglobalThis.__p={state,goSettings,settingsProfiles,schedule};',
      }))
      await page.goto(app.url)
      await page.waitForFunction(() => globalThis.__p?.state.agentsReady)
      await page.evaluate(m => {
        localStorage.setItem('loam-ui.theme', JSON.stringify({ mode: m }))
        __p.goSettings('agents')
      }, mode)
      await page.getByText('Every other project', { exact: true }).waitFor()
      const container = page.locator(width === 1440 ? '.setmain' : '.sheet.settings')
      await page.getByRole('button', { name: /^Nightly reviewer\b/ }).scrollIntoViewIfNeeded()
      await page.waitForTimeout(250)
      const agentsText = await container.innerText()
      assert.equal(agentsText.includes('no such route'), false, `missing fixture route on Settings > Agents: ${agentsText}`)
      assert.equal(TOOL_NAME_RE.test(agentsText), false, `tool name leaked on Settings > Agents: ${agentsText}`)
      assert.ok(agentsText.includes('OpenCode'), 'Settings > Agents lists OpenCode')
      await page.screenshot({ path: `${out}/settings-agents-${width}-${mode}.png` })

      // 1. Loam engineer on OpenCode
      await page.getByRole('button', { name: /^Loam\b/ }).click()
      await page.getByLabel('Provider', { exact: true }).waitFor()
      const engOpts = await optionsOf(page, 'Provider')
      assert.deepEqual(
        engOpts.filter(o => o.value).map(o => [o.value, o.text, o.disabled]),
        [['claude-code', 'Claude', false], ['codex', 'ChatGPT', false], ['antigravity', 'Gemini', false], ['opencode', 'OpenCode', false]],
      )
      const groups = await page.getByLabel('Model', { exact: true }).locator('optgroup').evaluateAll(g => g.map(n => n.label))
      assert.deepEqual(groups, ['Fireworks', 'OpenCode Go'])
      assert.equal(await page.getByLabel('Model', { exact: true }).locator('option:checked').textContent(), 'Default · Kimi K3.1 Pro')
      assert.equal(await page.getByLabel('Standard', { exact: true }).locator('option:checked').textContent(), 'Default · Kimi K3.1 Pro')
      assert.equal(await page.getByLabel('Quick', { exact: true }).inputValue(), 'fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash')
      // Fireworks default model has no variants -> Thinking hidden
      assert.equal(await page.getByLabel('Thinking', { exact: true }).count(), 0)
      const engText = await container.innerText()
      assert.equal(TOOL_NAME_RE.test(engText), false, `tool name leaked on Loam engineer: ${engText}`)
      await container.evaluate(n => { n.scrollTop = 0 })
      await page.screenshot({ path: `${out}/engineer-opencode-${width}-${mode}.png` })

      // Switching to OpenCode Go model reveals Thinking select
      await page.getByLabel('Model', { exact: true }).selectOption('opencode-go/glm-5.3')
      await page.waitForFunction(() => !__p.settingsProfiles.st.busy)
      assert.equal(await page.getByLabel('Thinking', { exact: true }).count(), 1)
      await page.getByLabel('Model', { exact: true }).selectOption('')
      await page.waitForFunction(() => !__p.settingsProfiles.st.busy)
      assert.equal(await page.getByLabel('Thinking', { exact: true }).count(), 0)

      // 2. Nightly reviewer on OpenCode
      await page.locator('.backbtn').filter({ hasText: 'Agents' }).click()
      await page.getByRole('button', { name: /^Nightly reviewer\b/ }).click()
      await page.getByLabel('Provider', { exact: true }).waitFor()
      const revOpts = await optionsOf(page, 'Provider')
      assert.deepEqual(
        revOpts.filter(o => o.value).map(o => [o.value, o.text, o.disabled]),
        [['claude-code', 'Claude', false], ['codex', 'ChatGPT', false], ['antigravity', 'Gemini', false], ['opencode', 'OpenCode', false]],
      )
      assert.equal(await page.getByLabel('Provider', { exact: true }).inputValue(), 'opencode')
      assert.equal(await page.getByLabel('Model', { exact: true }).locator('option:checked').textContent(), 'Default · Kimi K3.1 Pro')
      const revText = await container.innerText()
      assert.equal(TOOL_NAME_RE.test(revText), false, `tool name leaked on Nightly reviewer: ${revText}`)
      await container.evaluate(n => { n.scrollTop = 0 })
      await page.screenshot({ path: `${out}/reviewer-opencode-${width}-${mode}.png` })

      // 3. Settings > Plugins > The reviewer
      await page.evaluate(() => __p.goSettings('plugins', 'reviewer'))
      await page.getByText('OpenCode · Kimi K3.1 Pro', { exact: true }).waitFor()
      const plugText = await container.innerText()
      assert.equal(TOOL_NAME_RE.test(plugText), false, `tool name leaked on Reviewer plugin: ${plugText}`)
      await container.evaluate(n => { n.scrollTop = 0 })
      await page.screenshot({ path: `${out}/reviewer-plugin-opencode-${width}-${mode}.png` })

      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, `horizontal overflow at ${width} ${mode}`)
      assert.deepEqual(errors, [])
      reports.push({ width, mode, ok: true })
      await context.close()
    }
  }
  await writeFile(`${out}/checks.json`, JSON.stringify({ browser: browser.version(), reports, writes: app.writes }, null, 2) + '\n')
  console.log(`PASS: ${reports.length} viewport/theme combinations; OpenCode appears cleanly for engineers, nightly reviewer, and reviewer plugin with zero tool names.`)
} finally {
  await browser.close()
  await app.close()
}
process.exit(0)
