import test from 'node:test'
import assert from 'node:assert/strict'
import { installDom } from './fakedom.js'
import { find, all, text } from './browser.js'
import { until } from './harness.js'
import { morph } from '../public/ui.js'
import { createProviderSignIn, signInRoute } from '../public/provider-sign-in.js'
import { welcomeScreen } from '../public/onboarding.js'
import { providerFixture, flowFixture } from './fixtures/provider-sign-in.js'

installDom()
function setup(provider = providerFixture(), override = {}) {
  const { api: customApi, ...options } = override
  let row = structuredClone(provider), state = 'pending', changed = 0
  const root = document.createElement('div')
  const calls = [], tabs = [], copies = []
  const controller = createProviderSignIn({
    api: async (method, path, body) => {
      calls.push({ method, path, body })
      if (customApi) return customApi(method, path, body)
      return path.endsWith('/logout') ? { login: providerFixture().login, removed: true }
        : flowFixture(row, state)
    }, changed: () => changed++, refresh: () => {},
    update: (id, login, done) => { row = { ...row, login, connected: login.connected ?? done } },
    openTab: () => { const tab = { opener: 'original', closed: false, close() { this.closed = true }, location: { replace(url) { tab.url = url } } }; tabs.push(tab); return tab },
    copy: async (value) => { copies.push(value); return true }, ...options,
  })
  return { controller, calls, tabs, copies, get changed() { return changed }, card: () => { const card = controller.card(row); morph(root, card ? [card] : []); return root.firstChild },
    setState(value) { state = value } }
}
const click = (node) => node.fire('click')

test('descriptor routes remain local and restricted to provider endpoints', () => {
  assert.equal(signInRoute('/v1/providers/new-provider/login/code'), '/providers/new-provider/login/code')
  for (const path of ['https://example.invalid/v1/providers/test/login', '/api/providers/test/login', '/v1/threads', '/v1/providers/test/login?other', null]) assert.equal(signInRoute(path), null)
})

for (const [id, kind] of [['antigravity', 'paste-code'], ['claude-code', 'paste-code'], ['codex', 'device-code'], ['future', 'paste-code']]) {
  test(`${id}: one descriptor card handles signed out, waiting, failure and signed in`, async () => {
    const f = setup(providerFixture(id, kind))
    assert.equal(text(find(f.card(), 'signline')), 'Not signed in')
    assert.equal(text(find(f.card(), 'primary')), 'Sign in')
    assert.equal(find(f.card(), 'loginflow'), null)
    click(find(f.card(), 'primary'))
    assert.equal(f.tabs.length, 1, 'the new tab must be opened during the tap')
    assert.equal(f.tabs[0].opener, null)
    await until(() => find(f.card(), 'loginlink'))
    assert.equal(f.tabs[0].url, `https://sign-in.example.invalid/${id}`)
    assert.deepEqual(f.calls[0], { method: 'POST', path: `/providers/${id}/login`, body: {} })
    const flow = find(f.card(), 'loginflow')
    assert.doesNotMatch(text(flow), /steps|documentation/)
    if (kind === 'paste-code') {
      assert.equal(find(flow, 'flat').childNodes[1].getAttribute('aria-label'), 'Paste the code you were given')
      find(flow, 'flat').childNodes[1].value = 'fixture-only-wrong-code'
      f.setState('failed')
      flow.fire('submit', { preventDefault() {} })
    } else {
      assert.equal(find(flow, 'flat'), null)
      assert.equal(text(find(flow, 'devcode')), 'ABCD-EFGH')
      f.setState('failed')
      click(find(flow, 'primary'))
    }
    await until(() => text(f.card()).includes('That code was not accepted.'))
    assert.equal(text(find(f.card(), 'primary')), 'Try again')
    f.setState('pending')
    click(find(f.card(), 'primary'))
    await until(() => find(f.card(), 'loginflow') && find(f.card(), 'loginlink'))
    assert.equal(f.calls.filter((c) => c.method === 'POST' && c.path.endsWith('/login')).length, 2)
    f.setState('done')
    await f.controller.poll()
    assert.equal(find(f.card(), 'loginflow'), null)
    assert.equal(text(find(f.card(), 'signline')), id === 'claude-code' ? 'Signed in' : 'Signed in as person@example.invalid')
    const actions = all(f.card(), 'quietlink').map(text)
    assert.deepEqual(actions, id === 'antigravity' ? ['Sign in again', 'Sign out'] : ['Sign in again'])
    if (id === 'antigravity') {
      click(all(f.card(), 'quietlink')[1])
      await until(() => text(find(f.card(), 'signline')) === 'Not signed in')
      assert.deepEqual(f.calls.at(-1), { method: 'POST', path: '/providers/antigravity/logout', body: {} })
    }
  })
}

test('a provider with no descriptor offers no sign-in; optional descriptor words need no provider code', () => {
  const f = setup({ ...providerFixture(), sign_in: null })
  assert.equal(f.card(), null)
  const provider = providerFixture('future')
  provider.sign_in.label = 'Sign in with Google'
  assert.equal(text(find(setup(provider).card(), 'primary')), 'Sign in with Google')
})

test('the shared signed-in card retains the host’s expiry warning and renewal', () => {
  const provider = providerFixture('claude-code')
  provider.connected = true
  provider.login = { source: 'credentials-file', days_left: 1, expires_at: '2026-11-13T09:00:00Z' }
  const card = setup(provider).card()
  assert.equal(text(find(card, 'signline')), 'Signed in')
  assert.match(text(all(card, 'signline')[1]), /Signed in · expires/)
  assert.equal(all(card, 'signline')[1].getAttribute('class'), 'note signline warn')
  assert.equal(text(find(card, 'quietlink')), 'Sign in again')
})

test('a blocked popup retains a new-tab link; a pasted landing URL is sent whole', async () => {
  const f = setup(providerFixture(), { openTab: () => null })
  click(find(f.card(), 'primary'))
  await until(() => find(f.card(), 'loginlink'))
  const link = find(f.card(), 'loginlink')
  assert.equal(link.getAttribute('target'), '_blank')
  assert.equal(link.getAttribute('rel'), 'noopener noreferrer')
  const form = find(f.card(), 'loginflow'), field = find(form, 'flat').childNodes[1]
  field.value = 'https://landing.example.invalid/?code=fixture-code&state=fixture-state'
  f.setState('done')
  form.fire('submit', { preventDefault() {} })
  await until(() => !find(f.card(), 'loginflow'))
  assert.deepEqual(f.calls.at(-1).body, { code: 'https://landing.example.invalid/?code=fixture-code&state=fixture-state' })
  assert.equal(field.value, '')
})

test('leaving cancels the pending flow and a delayed start cannot reopen it', async () => {
  let answer
  const f = setup(providerFixture(), { api: (method) => method === 'POST' ? new Promise((resolve) => { answer = resolve }) : Promise.resolve({ state: 'idle' }) })
  click(find(f.card(), 'primary'))
  f.controller.cancel()
  answer(flowFixture(providerFixture()))
  await new Promise((resolve) => setImmediate(resolve))
  assert.equal(find(f.card(), 'loginflow'), null)
  assert.equal(f.tabs[0].closed, true)
  assert.equal(f.tabs[0].url, undefined)
})

test('a stale poll cannot replace success after a submitted code', async () => {
  let pollAnswer
  const row = providerFixture()
  const f = setup(row, { api: async (method, path) => method === 'GET' ? new Promise((resolve) => { pollAnswer = resolve }) : flowFixture(row, path.endsWith('/code') ? 'done' : 'pending') })
  click(find(f.card(), 'primary'))
  await until(() => find(f.card(), 'loginlink'))
  const poll = f.controller.poll()
  const form = find(f.card(), 'loginflow')
  find(form, 'flat').childNodes[1].value = 'fixture-code'
  form.fire('submit', { preventDefault() {} })
  await until(() => !find(f.card(), 'loginflow'))
  pollAnswer(flowFixture(row))
  await poll
  assert.equal(find(f.card(), 'loginflow'), null)
  assert.equal(text(find(f.card(), 'signline')), 'Signed in as person@example.invalid')
})

test('a code timeout offers a new flow; a network failure retains the field for retry', async () => {
  const row = providerFixture()
  let status = 503
  const f = setup(row, { api: async (method, path) => {
    if (!path.endsWith('/code')) return flowFixture(row)
    throw Object.assign(new Error(status === 409 ? 'This sign-in has expired. Try again.' : 'Could not reach the provider. Try again.'), { status })
  } })
  click(find(f.card(), 'primary'))
  await until(() => find(f.card(), 'loginlink'))
  const form = find(f.card(), 'loginflow'), field = find(form, 'flat').childNodes[1]
  field.value = 'fixture-code'
  form.fire('submit', { preventDefault() {} })
  await until(() => text(f.card()).includes('Could not reach the provider.'))
  assert.equal(field.value, 'fixture-code')
  assert.equal(find(f.card(), 'flat').childNodes[1], field)
  status = 409
  find(f.card(), 'loginflow').fire('submit', { preventDefault() {} })
  await until(() => text(f.card()).includes('This sign-in has expired.'))
  assert.equal(find(f.card(), 'loginflow'), null)
  assert.equal(text(find(f.card(), 'primary')), 'Try again')
})

test('only accepts_code allows submission and an empty code never posts', async () => {
  const row = providerFixture()
  let accepts = false
  const f = setup(row, { api: async () => ({ ...flowFixture(row), accepts_code: accepts }) })
  click(find(f.card(), 'primary'))
  await until(() => find(f.card(), 'loginlink'))
  assert.equal(find(f.card(), 'flat'), null)
  assert.equal(find(find(f.card(), 'loginflow'), 'primary').hasAttribute('disabled'), true)
  accepts = true
  await f.controller.poll()
  const form = find(f.card(), 'loginflow'), field = find(form, 'flat').childNodes[1]
  field.value = '   '
  form.fire('submit', { preventDefault() {} })
  assert.match(text(f.card()), /Paste the code you were given\./)
  assert.equal(f.calls.some((c) => c.path.endsWith('/code')), false)
})

test('a flow hint renders during pending device-code sign-in and alongside a failure', async () => {
  const row = providerFixture('codex', 'device-code')
  const hint = 'OpenAI’s page calls this Codex (what Loam uses for ChatGPT). Enable device code sign-in at the bottom of Settings › Security.'
  let state = 'pending'
  const f = setup(row, {
    api: async () => ({ ...flowFixture(row, state), hint }),
  })
  click(find(f.card(), 'primary'))
  await until(() => find(f.card(), 'sign-in-hint'))
  assert.equal(text(find(f.card(), 'sign-in-hint')), hint)
  state = 'failed'
  click(find(find(f.card(), 'loginflow'), 'primary'))
  await until(() => find(f.card(), 'reason'))
  assert.equal(text(find(f.card(), 'sign-in-hint')), hint)
})

function opencodeFixture(connected = false) {
  return {
    id: 'opencode',
    name: 'OpenCode',
    connected,
    sign_in: null,
    login: connected ? { source: 'fireworks', account: 'Fireworks', plan: 'Fireworks' } : { source: 'none', account: null, plan: null },
    backends: [
      {
        id: 'fireworks',
        name: 'Fireworks AI',
        kind: 'shared-key',
        key_provider: 'fireworks',
        key_field: 'FIREWORKS_API_KEY',
        where: 'https://app.fireworks.ai/settings/users/api-keys',
        description: 'Pay-per-token open models using your shared Fireworks API key.',
        connected,
      },
      {
        id: 'opencode-go',
        name: 'OpenCode Go',
        kind: 'api-key',
        where: 'https://opencode.ai/console',
        description: 'OpenCode’s $10/month plan for open coding models.',
        connected: false,
      },
    ],
  }
}

test('OpenCode onboarding card connects via Fireworks AI or OpenCode Go key, and stays hidden in Settings card()', async () => {
  let row = opencodeFixture(false)
  const calls = []
  let refreshes = 0
  let failNext = false
  const root = document.createElement('div')
  const controller = createProviderSignIn({
    api: async (method, path, body) => {
      calls.push({ method, path, body })
      if (failNext) {
        failNext = false
        throw Object.assign(new Error('Invalid API key'), { status: 422, body: { error: 'Key refused by provider.' } })
      }
      if (path === '/keys/fireworks') {
        row = opencodeFixture(true)
        return { id: 'fireworks', set: true }
      }
      if (path === '/providers/opencode/backends/opencode-go') {
        row = { ...opencodeFixture(true), login: { source: 'opencode-go', account: 'OpenCode Go', plan: 'OpenCode Go' } }
        return { ok: true, provider: row }
      }
      return {}
    },
    changed: () => {},
    update: (id, login, done) => { row = { ...row, login, connected: login.connected ?? done } },
    refresh: async () => { refreshes++ },
    copy: async () => true,
  })
  // Non-onboarding Settings call stays null so Settings does not duplicate backendCards.
  assert.equal(controller.card(row, { heading: false, onboarding: false }), null)
  const draw = () => {
    const node = controller.card(row, { onboarding: true })
    morph(root, node ? [node] : [])
    return root.firstChild
  }
  assert.equal(text(find(draw(), 'signline')), 'Fireworks AI or OpenCode Go key')
  assert.equal(text(find(draw(), 'primary')), 'Connect')
  click(find(draw(), 'primary'))
  const form = find(draw(), 'welcome-keyflow')
  assert.ok(form, 'key form should open on Connect')
  const tabs = all(form, 'welcome-backend-tab')
  assert.deepEqual(tabs.map(text), ['Fireworks AI', 'OpenCode Go'])
  assert.equal(tabs[0].getAttribute('aria-pressed'), 'true')
  // Empty submission never posts
  form.fire('submit', { preventDefault() {} })
  assert.match(text(draw()), /Paste your API key first\./)
  assert.equal(calls.length, 0)
  // Refused Fireworks key shows honest error and clears input
  failNext = true
  const input = find(form, 'flat').childNodes[1]
  input.value = 'fw_bad_test_key'
  form.fire('submit', { preventDefault() {} })
  assert.equal(input.value, '')
  await until(() => text(draw()).includes('Key refused by provider.'))
  assert.deepEqual(calls[0], { method: 'PUT', path: '/keys/fireworks', body: { values: { FIREWORKS_API_KEY: 'fw_bad_test_key' } } })
  // Switch to OpenCode Go and succeed
  click(all(draw(), 'welcome-backend-tab')[1])
  assert.equal(all(draw(), 'welcome-backend-tab')[1].getAttribute('aria-pressed'), 'true')
  const goForm = find(draw(), 'welcome-keyflow')
  const goInput = find(goForm, 'flat').childNodes[1]
  goInput.value = 'oc_valid_test_key'
  goForm.fire('submit', { preventDefault() {} })
  assert.equal(goInput.value, '')
  await until(() => find(draw(), 'welcome-keyflow') === null)
  assert.deepEqual(calls[1], { method: 'PUT', path: '/providers/opencode/backends/opencode-go', body: { key: 'oc_valid_test_key' } })
  assert.equal(refreshes, 1)
  assert.equal(text(find(draw(), 'welcome-connected')), '✓ Connected')
  assert.match(text(find(draw(), 'signline')), /Connected · OpenCode Go/)
})

test('welcomeScreen lists all four providers with owner-facing names and enables continue when only OpenCode is connected', () => {
  const providers = [
    { ...providerFixture('claude-code', 'paste-code'), name: 'Claude', connected: false },
    { ...providerFixture('codex', 'device-code'), name: 'ChatGPT', connected: false },
    { ...providerFixture('antigravity', 'paste-code'), name: 'Gemini', connected: false },
    opencodeFixture(false),
  ]
  const signIn = createProviderSignIn({ api: async () => ({}), changed: () => {}, update: () => {}, refresh: () => {}, copy: async () => true })
  const root = document.createElement('div')
  const render = (list) => {
    morph(root, [welcomeScreen({ providers: list, signIn, continueWith: () => {}, retry: () => {} })])
    return root.firstChild
  }
  const disconnected = render(providers)
  const titles = all(disconnected, 'setrow-title').map(text)
  assert.deepEqual(titles, ['Claude', 'ChatGPT', 'Gemini', 'OpenCode'])
  const whole = text(disconnected)
  assert.match(whole, /Claude, ChatGPT, Gemini or OpenCode/)
  assert.doesNotMatch(whole, /Claude Code|Codex|Antigravity/)
  const continueBtn = find(find(disconnected, 'welcome-continue'), 'primary')
  assert.equal(continueBtn.hasAttribute('disabled'), true)
  const withOpenCode = render([...providers.slice(0, 3), opencodeFixture(true)])
  const enabledBtn = find(find(withOpenCode, 'welcome-continue'), 'primary')
  assert.equal(enabledBtn.hasAttribute('disabled'), false)
  assert.match(text(find(withOpenCode, 'welcome-continue')), /You’re connected/)
})
