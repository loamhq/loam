import test from 'node:test'
import assert from 'node:assert/strict'
import { installDom } from './fakedom.js'
import { all, find, text } from './browser.js'
import { h } from '../public/ui.js'
import { createApiKeys, providerLine, providerWarn } from '../public/api-keys.js'

const openai = (over = {}) => ({ id: 'openai', name: 'OpenAI', where: 'https://platform.openai.com/api-keys', checks: true,
  fields: [{ name: 'OPENAI_API_KEY', label: 'API key', secret: true }], set: false, source: null, shown: {}, checked: null, refused: null,
  plugins: [{ id: 'images', name: 'Images', on: true, why: 'Makes images', optional: true, uses: 'shared', has_key: false, checked: null }], ...over })

test('a provider line says whether a key is there and who uses it', () => {
  assert.equal(providerLine(openai()), 'No key · for Images')
  assert.equal(providerLine(openai({ plugins: [{ ...openai().plugins[0], optional: false }] })), 'No key · Images needs one')
  assert.equal(providerLine(openai({ set: true, source: 'saved' })), 'Key saved · Images')
  assert.equal(providerLine(openai({ set: true, source: 'box', plugins: [] })), 'Set on this server')
  assert.equal(providerLine(openai({ set: true, source: 'saved', checked: { ok: false } })), 'Key refused when last checked · Images')
  assert.equal(providerWarn(openai()), false, 'an optional key missing is no alarm')
  assert.equal(providerWarn(openai({ plugins: [{ ...openai().plugins[0], optional: false }] })), true)
})

test('Accounts lists providers, and a saved key is sent once and never kept in the page', async () => {
  installDom()
  const calls = []
  let list = [openai(), { ...openai({ id: 'google', name: 'Google Gemini', plugins: [] }) }]
  const api = async (method, path, body) => {
    calls.push([method, path, body])
    if (method === 'GET') return { providers: list }
    if (method === 'PUT') { list = [openai({ set: true, source: 'saved', shown: { OPENAI_API_KEY: '…1234' }, checked: { ok: true, why: 'OpenAI accepted the key.' } }), list[1]]; return list[0] }
    return list[0]
  }
  const keys = createApiKeys({ api })
  await keys.load()
  const root = h('div', {}, keys.view({ open: () => {} }))
  assert.deepEqual(all(root, 'setrow-title').map(text), ['OpenAI', 'Google Gemini'])
  const page = h('div', {}, keys.view({ provider: 'openai', back: null }))
  assert.equal(text(find(page, 'sheet-title')), 'OpenAI')
  assert.ok(text(page).includes('Used by'))
  const form = find(page, 'keys-form'), input = find(form, 'keys-input')
  assert.equal(input.getAttribute('type'), 'password')
  input.value = 'sk-synthetic-000001234'
  form.__on.submit({ preventDefault() {}, currentTarget: form })
  await new Promise(r => setTimeout(r, 0))
  assert.deepEqual(calls.at(-1), ['PUT', '/keys/openai', { values: { OPENAI_API_KEY: 'sk-synthetic-000001234' } }])
  assert.equal(input.value, '', 'the field is cleared before the request goes')
  assert.ok(!JSON.stringify(keys.st).includes('sk-synthetic'), 'no value is kept in the page state')
  assert.equal(keys.st.message, 'OpenAI accepted the key.')
  const after = h('div', {}, keys.view({ provider: 'openai', back: null }))
  assert.ok(text(after).includes('…1234'))
  assert.deepEqual(all(after, 'pillbtn').map(text).slice(0, 2), ['Replace key', 'Forget'])
  assert.equal(text(find(after, 'keys-recheck')), 'Check again')
  assert.equal(keys.summary(), '1 key')
})

test('a server without shared keys says so plainly', async () => {
  installDom()
  const keys = createApiKeys({ api: async () => { const e = new Error('nope'); e.status = 404; throw e } })
  await keys.load()
  const said = text(h('div', {}, keys.view({})))
  assert.match(said, /does not hold shared keys yet/)
  assert.doesNotMatch(said, /Reading keys/)
})

test('provider note, checked subject, and validated https action link render cleanly', async () => {
  installDom()
  const bot = {
    id: 'discord', name: 'Discord (bot token)', where: 'https://discord.com/developers/applications',
    note: 'Turn on Message Content Intent and Server Members Intent in the Developer Portal.',
    checks: true, fields: [{ name: 'DISCORD_BOT_TOKEN', label: 'Bot token', secret: true }],
    set: true, source: 'saved', shown: { DISCORD_BOT_TOKEN: '…7890' },
    checked: {
      ok: true, why: 'Discord accepted the bot token (Loam Bot).', subject: 'Loam Bot',
      link: { label: 'Add the bot to your server', href: 'https://discord.com/oauth2/authorize?client_id=123&permissions=1116960058390&scope=bot' },
    },
    refused: null,
    plugins: [{ id: 'discord', name: 'Discord', on: false, why: 'Connects to Discord', optional: false, uses: 'shared', has_key: true, checked: null }],
  }
  assert.equal(providerLine(bot), 'Key saved · Loam Bot · Discord')
  const keys = createApiKeys({ api: async () => ({ providers: [bot] }) })
  await keys.load()
  const page = h('div', {}, keys.view({ provider: 'discord', back: null }))
  assert.ok(text(page).includes('Saved · Loam Bot · …7890'))
  assert.ok(text(page).includes('Message Content Intent'))
  const link = find(page, 'keys-link')
  assert.ok(link)
  assert.equal(link.getAttribute('href'), 'https://discord.com/oauth2/authorize?client_id=123&permissions=1116960058390&scope=bot')
  assert.equal(link.getAttribute('target'), '_blank')
  assert.ok(text(link).includes('Add the bot to your server'))

  // Non-https link is never rendered.
  const unsafe = { ...bot, checked: { ...bot.checked, link: { label: 'Bad', href: 'javascript:alert(1)' } } }
  const keys2 = createApiKeys({ api: async () => ({ providers: [unsafe] }) })
  await keys2.load()
  const page2 = h('div', {}, keys2.view({ provider: 'discord', back: null }))
  assert.equal(find(page2, 'keys-link'), null)
})

test('json key field renders a textarea and .json file upload, clears after submit, never stores content in state', async () => {
  installDom()
  const calls = []
  const sampleJson = '{\n  "web": {\n    "client_id": "123.apps.googleusercontent.com",\n    "client_secret": "GOCSPX-fake"\n  }\n}\n'
  const base = (over = {}) => ({
    id: 'google-loam-app', name: "Google (Loam's app)",
    where: 'https://console.cloud.google.com/auth/clients',
    note: 'Paste or upload the downloaded Web OAuth client JSON.',
    checks: true,
    fields: [{ name: 'GOOGLE_LOAM_CLIENT_JSON', label: 'OAuth client JSON', secret: true, format: 'json' }],
    set: false, source: null, shown: {}, checked: null, refused: null,
    plugins: [{ id: 'fleet-health', name: 'Fleet health', on: true, why: 'Runs the sign-in relay', optional: true, uses: 'shared', has_key: false, checked: null }],
    ...over,
  })
  let list = [base()]
  const api = async (method, path, body) => {
    calls.push([method, path, body])
    if (method === 'GET') return { providers: list }
    if (method === 'PUT') {
      list = [base({
        set: true, source: 'saved', shown: { GOOGLE_LOAM_CLIENT_JSON: 'set' },
        checked: { ok: true, why: 'Valid Google Web OAuth client JSON (loam · 123).', subject: 'loam · 123' },
      })]
      return list[0]
    }
    return list[0]
  }
  const keys = createApiKeys({ api })
  await keys.load()
  const page = h('div', {}, keys.view({ provider: 'google-loam-app', back: null }))
  const form = find(page, 'keys-form')
  const area = find(form, 'keys-json-input')
  const fileInput = find(form, 'keys-file-input')
  const uploadBtn = find(form, 'keys-upload-btn')
  assert.ok(area && area.nodeName === 'TEXTAREA')
  assert.ok(fileInput && fileInput.getAttribute('accept') === '.json,application/json')
  assert.ok(uploadBtn && text(uploadBtn) === 'Choose .json file')

  // Reject oversized file before reading.
  await fileInput.__on.change({ currentTarget: Object.assign(fileInput, { files: [{ name: 'huge.json', size: 65536, text: async () => '' }] }) })
  assert.match(keys.st.failure, /too large/)

  // Pick a .json file: populates the textarea and records only the filename.
  await fileInput.__on.change({ currentTarget: Object.assign(fileInput, { files: [{ name: 'client_secret_123.json', size: sampleJson.length, text: async () => sampleJson }] }) })
  assert.equal(area.value, sampleJson)
  assert.equal(fileInput.value, '')
  assert.ok(!JSON.stringify(keys.st).includes('GOCSPX-fake'), 'file contents are never stored in page state')
  const loadedPage = h('div', {}, keys.view({ provider: 'google-loam-app', back: null }))
  assert.ok(text(loadedPage).includes('Loaded client_secret_123.json'))

  // Submit sends the JSON, clears the textarea, and renders saved status without secret tail.
  form.__on.submit({ preventDefault() {}, currentTarget: form })
  await new Promise(r => setTimeout(r, 0))
  assert.deepEqual(calls.at(-1), ['PUT', '/keys/google-loam-app', { values: { GOOGLE_LOAM_CLIENT_JSON: sampleJson } }])
  assert.equal(area.value, '')
  assert.deepEqual(keys.st.loadedFiles, {})
  const after = h('div', {}, keys.view({ provider: 'google-loam-app', back: null }))
  assert.ok(text(after).includes('Saved · loam · 123'))
  assert.ok(!text(after).includes('GOCSPX-fake'))
})
