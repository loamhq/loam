import test from 'node:test'
import assert from 'node:assert/strict'
import { installDom } from './fakedom.js'
import { all, find, text } from './browser.js'
import { h } from '../public/ui.js'
import {
  wiredProvider, comingLater, connectedCount, modelsOf, effortsOf,
  defaultsOf, modelLabel, providerRows, providerDetail,
} from '../public/providers.js'
import { createApiKeys, providerLine } from '../public/api-keys.js'
import { engineLabel } from '../public/activity-record.js'

const OPENCODE_BOTH = {
  id: 'opencode',
  name: 'OpenCode',
  sign_in: null,
  connected: true,
  reason: null,
  login: { source: 'fireworks+opencode-go', account: 'Fireworks & OpenCode Go', plan: 'Fireworks & OpenCode Go', expires_at: null, days_left: null, status: null },
  backends: [
    { id: 'fireworks', opencode_id: 'fireworks-ai', name: 'Fireworks AI', short_name: 'Fireworks', kind: 'shared-key', key_provider: 'fireworks', connected: true, shown: '…1234', models_count: 2 },
    { id: 'opencode-go', opencode_id: 'opencode-go', name: 'OpenCode Go', short_name: 'OpenCode Go', kind: 'api-key', where: 'https://opencode.ai/auth', connected: true, shown: '…5678', models_count: 2 },
  ],
  default_model: 'fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro',
  models: [
    { id: 'fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro', name: 'Kimi K3.1 Pro', default: true, backend: 'fireworks', source: 'Fireworks', efforts: ['low', 'medium', 'high'], context_window: 262144 },
    { id: 'fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash', name: 'DeepSeek V4.1 Flash', default: false, backend: 'fireworks', source: 'Fireworks', efforts: [], context_window: 131072 },
    { id: 'opencode-go/glm-5.3', name: 'GLM 5.3', default: false, backend: 'opencode-go', source: 'OpenCode Go', efforts: ['low', 'high'], context_window: 204800 },
    { id: 'opencode-go/kimi-k3.1-pro', name: 'Kimi K3.1 Pro', default: false, backend: 'opencode-go', source: 'OpenCode Go', efforts: [], context_window: 262144 },
  ],
  efforts: ['low', 'medium', 'high'],
  usage: {
    provider: 'opencode',
    seen_at: '2026-11-28T12:00:00Z',
    source: 'read',
    five_hour: { utilization: 0.14, resets_at: '2026-11-28T14:00:00Z', resets_at_epoch: 1795874400 },
    seven_day: { utilization: 0.22, resets_at: '2026-12-02T12:00:00Z', resets_at_epoch: 1796212800 },
    monthly: { utilization: 0.08, resets_at: '2026-12-12T12:00:00Z', resets_at_epoch: 1797076800 },
    spend: { provider: 'fireworks', source: 'loam-turns', amount_usd: 0.42, last_30d_usd: 0.42, today_usd: 0.12, turns_30d: 5, period: 'Last 30 days' },
  },
}

const OPENCODE_DISCONNECTED = {
  ...OPENCODE_BOTH,
  connected: false,
  reason: 'Add a Fireworks API key or connect OpenCode Go',
  login: { source: 'none', account: null, plan: null, expires_at: null, days_left: null, status: null },
  backends: OPENCODE_BOTH.backends.map(b => ({ ...b, connected: false, shown: null, models_count: 0 })),
  models: [],
  default_model: null,
  efforts: [],
  usage: null,
}

test('OpenCode is wired via backends, counts toward connectedCount, and is not comingLater', () => {
  assert.equal(wiredProvider(OPENCODE_DISCONNECTED), true)
  assert.equal(comingLater(OPENCODE_DISCONNECTED), false)
  assert.equal(connectedCount([OPENCODE_DISCONNECTED]).label, '0 of 1 connected')
  assert.equal(connectedCount([OPENCODE_BOTH]).label, '1 of 1 connected')
  assert.equal(providerRows([OPENCODE_DISCONNECTED])[0].line, 'Not connected')
  assert.equal(engineLabel('opencode'), 'OpenCode')
})

test('OpenCode models preserve Fireworks vs OpenCode Go source, dynamic default, and per-model thinking levels', () => {
  const models = modelsOf(OPENCODE_BOTH)
  assert.equal(models.length, 4)
  assert.deepEqual(models.map(m => m.source), ['Fireworks', 'Fireworks', 'OpenCode Go', 'OpenCode Go'])
  assert.equal(defaultsOf(OPENCODE_BOTH).model, 'fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro')
  assert.deepEqual(effortsOf(OPENCODE_BOTH, 'fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro').map(e => e.id), ['low', 'medium', 'high'])
  assert.deepEqual(effortsOf(OPENCODE_BOTH, 'fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash'), [])
  assert.equal(modelLabel(OPENCODE_BOTH, 'fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro').name, 'Kimi K3.1 Pro')
  assert.equal(modelLabel(OPENCODE_BOTH, 'opencode-go/glm-5.3').name, 'GLM 5.3')
})

test('OpenCode usage parses Go windows including monthly and Fireworks spend without inventing quota bars', () => {
  const now = Date.parse('2026-11-28T12:05:00Z')
  const bothDetail = providerDetail(OPENCODE_BOTH, { now })
  assert.deepEqual(bothDetail.usage.windows.map(w => w.key), ['five_hour', 'seven_day', 'monthly'])
  assert.equal(bothDetail.usage.windows[2].label, 'Monthly')
  assert.equal(bothDetail.usage.spend.amount, '$0.42')
  assert.equal(bothDetail.usage.spend.today, '$0.12')
  assert.equal(bothDetail.usage.spend.turns, 5)

  // Fireworks-only spend has zero quota windows (never invents a bar).
  const fwOnly = {
    ...OPENCODE_BOTH,
    login: { ...OPENCODE_BOTH.login, plan: 'Fireworks', account: 'Fireworks' },
    usage: {
      provider: 'opencode',
      seen_at: '2026-11-28T12:00:00Z',
      source: 'event',
      spend: { provider: 'fireworks', source: 'loam-turns', amount_usd: 0.42, last_30d_usd: 0.42, turns_30d: 5 },
    },
  }
  const fwDetail = providerDetail(fwOnly, { now })
  assert.deepEqual(fwDetail.usage.windows, [])
  assert.equal(fwDetail.usage.spend.amount, '$0.42')
  assert.match(providerRows([fwOnly], { now })[0].line, /Fireworks · \$0\.42 across 5 turns/)
})

test('Fireworks shared API key row lists OpenCode in providerLine and Used by, and calls onChange/openProvider', async () => {
  installDom()
  const fw = (over = {}) => ({
    id: 'fireworks', name: 'Fireworks AI', where: 'https://app.fireworks.ai/settings/users/api-keys', checks: true,
    fields: [{ name: 'FIREWORKS_API_KEY', label: 'API key', secret: true }],
    set: false, source: null, shown: {}, checked: null, refused: null,
    core_users: [{ id: 'opencode', name: 'OpenCode', why: 'Runs Fireworks models in OpenCode' }],
    plugins: [],
    ...over,
  })
  assert.equal(providerLine(fw()), 'No key · for OpenCode')
  assert.equal(providerLine(fw({ set: true, source: 'saved' })), 'Key saved · OpenCode')

  let openedProvider = null
  let changedCalls = 0
  const list = [fw()]
  const api = async (method) => {
    if (method === 'GET') return { providers: list }
    if (method === 'PUT') {
      list[0] = fw({ set: true, source: 'saved', shown: { FIREWORKS_API_KEY: '…1234' }, checked: { ok: true, why: 'Fireworks accepted the key.' } })
      return list[0]
    }
    return list[0]
  }
  const keys = createApiKeys({ api, openProvider: id => { openedProvider = id }, onChange: () => { changedCalls++ } })
  await keys.load()
  const detail = h('div', {}, keys.view({ provider: 'fireworks', back: null }))
  assert.ok(text(detail).includes('OpenCode'))
  const coreBtn = find(detail, 'keys-core-user')
  assert.ok(coreBtn)
  coreBtn.__on.click()
  assert.equal(openedProvider, 'opencode')

  const form = find(detail, 'keys-form'), input = find(form, 'keys-input')
  input.value = 'fw_synthetic_test_1234'
  form.__on.submit({ preventDefault() {}, currentTarget: form })
  await new Promise(r => setTimeout(r, 0))
  assert.equal(changedCalls, 1)
  assert.equal(input.value, '')
})
