import test from 'node:test'
import assert from 'node:assert/strict'
import { mount, accountDomain } from '../public/page/settings.js'
import { createCoreRegistry } from '../public/core-registrations.js'
import { createPluginSettings } from '../public/plugin-settings.js'
import { h } from '../public/ui.js'
import { installDom } from './fakedom.js'
import { all, find, text } from './browser.js'
import { MAKERS_SITE, MAKERS_EMAIL, makersSiteName } from '../public/makers.js'

function tags(node, name) {
  const out = []
  const want = name.toUpperCase()
  const walk = n => {
    if (!n) return
    if (n.tagName === want || n.tag === name.toLowerCase()) out.push(n)
    for (const child of n.childNodes ?? []) walk(child)
  }
  walk(node)
  return out
}

function fixture({ account = { name: 'Maya', username: null, email: null }, domain = 'maya.example.org', passkeys = null } = {}) {
  installDom()
  globalThis.location = { href: `https://${domain || 'localhost:8080'}/` }
  globalThis.LOAM_INSTALLATION = domain ? { appsDomain: domain } : {}
  globalThis.fetch = async (url) => {
    if (String(url) === '/_loam/passkeys') {
      return passkeys === null
        ? new Response('not found\n', { status: 404 })
        : Response.json({ passkeys })
    }
    return new Response('{}', { status: 200, headers: { 'content-type': 'application/json' } })
  }
  const failures = []
  const registry = createCoreRegistry({ failed: (owner, err) => failures.push({ owner, message: err.message }) })
  const host = {
    registry,
    state: { wide: true, sheet: { kind: 'settings', page: 'account' }, agents: { list: [] }, providers: [], github: {} },
    theme: { value: { mode: 'light', size: 100 } },
    activity: { st: { now: null } },
    running: { rows: () => [] },
    marketDoor: () => null,
    api: async (method, path) => {
      if (method === 'GET' && path === '/account') return account
      return {}
    },
    schedule() {},
    providerSignIn: { cancel() {} },
  }
  const settings = mount(host)
  return { host, registry, settings, failures }
}

const flush = () => new Promise(resolve => setImmediate(resolve))

test('accountDomain returns configured domain and omits the placeholder default', () => {
  assert.equal(accountDomain({ appsDomain: 'loam.example.net' }), 'loam.example.net')
  assert.equal(accountDomain({ appsDomain: 'Loam.Example.ORG ' }), 'loam.example.org')
  assert.equal(accountDomain({ appsDomain: 'example.com' }), null)
  assert.equal(accountDomain({ appsDomain: '' }), null)
  assert.equal(accountDomain({}), null)
})

test('own-server Account page renders banner with domain, This Loam, Signing in group, and From the makers with no pricing or invented GitHub row', async () => {
  const { settings } = fixture({ account: { name: 'Maya', username: null, email: null }, domain: 'maya.example.org', passkeys: [] })
  settings.settingsAccount({ back: false })
  await flush()
  const root = h('div', {}, ...settings.settingsAccount({ back: false }))
  const words = text(root)

  // Signed-in banner
  assert.equal(text(find(root, 'account-name')), 'Maya')
  assert.equal(text(find(root, 'account-username')), 'Signed in to this Loam · maya.example.org')

  // This Loam card (own server)
  const summary = find(root, 'account-summary')
  assert.ok(summary)
  assert.match(text(summary), /This Loam/)
  assert.match(text(summary), /Runs on your own server/)
  assert.match(text(summary), /You look after the server it runs on, and nothing is billed here\./)

  // Signing in group: one card with Password, A quicker way in, Sign out
  const signingCard = find(root, 'passkey-card')
  assert.ok(signingCard)
  const rows = all(signingCard, 'account-row')
  assert.equal(rows.length, 3)
  assert.match(text(rows[0]), /Password.*Change the password you sign in with\..*Change password/)
  assert.match(text(rows[1]), /A quicker way in.*Add a passkey/)
  assert.match(text(rows[2]), /Sign out.*Sign out of Loam in this browser\. Your agents keep working\..*Sign out/)
  const links = tags(signingCard, 'a')
  assert.equal(links.find(a => text(a) === 'Change password')?.getAttribute('href'), 'https://auth.maya.example.org/settings')
  assert.equal(links.find(a => text(a) === 'Add a passkey')?.getAttribute('href'), 'https://auth.maya.example.org/settings')
  assert.equal(links.find(a => text(a) === 'Sign out')?.getAttribute('href'), 'https://auth.maya.example.org/logout')

  // From the makers: Hosted Loam (no pricing) + Get in touch (agent route + the makers' address), no invented GitHub row
  const hosted = find(root, 'account-hosted-promo')
  assert.ok(hosted)
  assert.match(text(hosted), /Hosted Loam/)
  assert.match(text(hosted), /By invitation for now\./)
  assert.doesNotMatch(words, /\$\d+|\bper month\b|\ba month\b/i, 'no pricing anywhere on the own-server page')
  const siteLink = tags(hosted, 'a')[0]
  assert.equal(text(siteLink), `See ${makersSiteName()}`)
  assert.equal(siteLink.getAttribute('href'), MAKERS_SITE)

  const contact = find(root, 'account-contact')
  assert.ok(contact)
  assert.match(text(contact), /Get in touch/)
  assert.match(text(contact), /Ask your agent to tell the makers/)
  const mailto = tags(contact, 'a').find(a => a.getAttribute('href') === `mailto:${MAKERS_EMAIL}`)
  assert.ok(mailto, 'Get in touch links the makers\' address')
  assert.equal(text(mailto), MAKERS_EMAIL)
  assert.doesNotMatch(words, /Loam on GitHub/, 'no invented GitHub link while About Loam links nowhere')
  assert.doesNotMatch(words, /\bAccounts\b/, 'never says Accounts')
})

test('signed-in banner preserves username when present and omits default placeholder domain', async () => {
  const withUser = fixture({ account: { name: 'Sam Rivera', username: 'sam', email: 'sam@example.org' }, domain: 'sam.example.org', passkeys: [] })
  withUser.settings.settingsAccount({ back: false })
  await flush()
  const rootA = h('div', {}, ...withUser.settings.settingsAccount({ back: false }))
  assert.equal(text(find(rootA, 'account-username')), 'Signs in as sam · sam.example.org')

  const noDomain = fixture({ account: { name: 'Sam Rivera', username: null, email: null }, domain: '', passkeys: [] })
  noDomain.settings.settingsAccount({ back: false })
  await flush()
  const rootB = h('div', {}, ...noDomain.settings.settingsAccount({ back: false }))
  assert.equal(text(find(rootB, 'account-username')), 'Signed in to this Loam')
})

test('a plugin can contribute cards after the banner and after Signing in, stepping aside own-server cards and restoring them on disable', async () => {
  const { registry, settings } = fixture({ account: { name: 'Maya', username: 'maya', email: null }, domain: 'maya.example.net', passkeys: [] })
  settings.settingsAccount({ back: false })
  await flush()

  const seenContexts = []
  const plugin = registry.scope({ id: 'hosted', layer: 'yours' })
  plugin.places.settings.section.add({
    id: 'plan',
    group: 'account',
    slot: 'after-banner',
    order: 10,
    render: (ctx) => {
      seenContexts.push(ctx)
      return [
        h('section', { class: 'card account-summary', 'data-test': 'plan-card' },
          h('p', { class: 'kicker', text: 'Your plan' }),
          h('div', { class: 'display account-headline', text: 'Medium' })),
      ]
    },
  })
  plugin.places.settings.section.add({
    id: 'leaving',
    group: 'account',
    slot: 'after-signing-in',
    title: 'Privacy and leaving',
    order: 10,
    render: (ctx) => {
      seenContexts.push(ctx)
      return [
        h('section', { class: 'card account-rows', 'data-test': 'leaving-card' },
          h('div', { class: 'account-row' },
            h('div', { class: 'account-row-main' },
              h('div', { class: 'account-row-who' },
                h('div', { class: 'account-row-title', text: 'Download everything' }))))),
      ]
    },
  })

  const root = h('div', {}, ...settings.settingsAccount({ back: false }))
  const page = find(root, 'account-page')
  const kids = page.childNodes
  const order = kids.map(n => n.className)
  // Order: banner -> after-banner plugin slot -> Signing in -> after-signing-in plugin group -> From the makers
  assert.equal(order[0], 'account-card')
  assert.equal(order[1], 'account-plugin-slot')
  assert.match(text(kids[1]), /Your plan.*Medium/)
  assert.match(text(kids[2]), /^Signing in/)
  assert.equal(order[3], 'account-group account-plugin-group')
  assert.match(text(kids[3]), /^Privacy and leaving.*Download everything/)
  assert.match(text(kids[4]), /^From the makers/)

  // Own-server cards stepped aside, Get in touch remained
  assert.equal(find(root, 'account-summary')?.getAttribute('data-test'), 'plan-card')
  assert.doesNotMatch(text(root), /Runs on your own server/)
  assert.equal(find(root, 'account-hosted-promo'), null)
  assert.doesNotMatch(text(root), /Hosted Loam/)
  assert.ok(find(root, 'account-contact'))
  assert.match(text(find(root, 'account-contact')), new RegExp(MAKERS_EMAIL.replaceAll('.', '\\.')))

  // Context supplied to both slots
  assert.equal(seenContexts.length, 2)
  assert.equal(seenContexts[0].slot, 'after-banner')
  assert.deepEqual(seenContexts[0].account, { name: 'Maya', username: 'maya', email: null, domain: 'maya.example.net' })
  assert.equal(seenContexts[1].slot, 'after-signing-in')

  // Account contributions do not appear in top-level Settings nav, top-level routing, Connections Services, or Plugin detail
  assert.deepEqual(settings.settingsItems().filter(i => ['plan', 'leaving'].includes(i.id)), [])
  assert.doesNotMatch(text(h('div', {}, ...settings.settingsBody({ kind: 'settings', page: 'plan' }, true))), /Your plan/)
  assert.doesNotMatch(text(h('div', {}, ...settings.settingsIntegrations())), /Your plan|Privacy and leaving/)
  const row = { id: 'hosted', key: 'yours:hosted', name: 'Hosted', layer: 'yours', on: true, effective: true, switch: 'plugin' }
  const pluginUI = createPluginSettings({
    loader: { st: { rows: [row], loaded: true, failures: new Map(), writing: new Set() } },
    theme: { value: {} },
    host: { registry, settingsHead: title => h('h2', { text: title }), api: async () => ({ plugin: row }) },
  })
  await pluginUI.open(row)
  assert.equal(all(h('div', {}, pluginUI.view()), 'plugin-preferences').length, 0)

  // Disabling the plugin restores own-server cards immediately
  plugin.dispose()
  const restored = h('div', {}, ...settings.settingsAccount({ back: false }))
  assert.match(text(restored), /Runs on your own server/)
  assert.ok(find(restored, 'account-hosted-promo'))
  assert.equal(all(restored, 'account-plugin-slot').length, 0)
  assert.equal(all(restored, 'account-plugin-group').length, 0)
})

test('omitted slot defaults to after-banner once, empty/false registrations keep own-server cards, and render errors are isolated', async () => {
  const { registry, settings, failures } = fixture({ domain: 'box.example.org', passkeys: [] })
  settings.settingsAccount({ back: false })
  await flush()

  // Omitted slot renders once in after-banner, never duplicated in after-signing-in
  const single = registry.scope({ id: 'single', layer: 'yours' })
  single.places.settings.section.add({ id: 'one', group: 'account', render: () => h('section', { class: 'card' }, 'Single card') })
  const oneRoot = h('div', {}, ...settings.settingsAccount({ back: false }))
  assert.equal(all(oneRoot, 'account-plugin-slot').length, 1)
  assert.equal(all(oneRoot, 'account-plugin-group').length, 0)
  assert.doesNotMatch(text(oneRoot), /Runs on your own server/)
  single.dispose()

  // Empty render or false when() does not displace own-server cards
  const quiet = registry.scope({ id: 'quiet', layer: 'yours' })
  quiet.places.settings.section.add({ id: 'off', group: 'account', slot: 'after-banner', when: () => false, render: () => h('div', {}, 'Hidden') })
  quiet.places.settings.section.add({ id: 'empty', group: 'account', slot: 'after-signing-in', title: 'Unused', render: () => [null, false] })
  const quietRoot = h('div', {}, ...settings.settingsAccount({ back: false }))
  assert.match(text(quietRoot), /Runs on your own server/)
  assert.ok(find(quietRoot, 'account-hosted-promo'))
  assert.equal(all(quietRoot, 'account-plugin-group').length, 0)
  quiet.dispose()

  // Throwing plugin is isolated and own-server cards remain
  const broken = registry.scope({ id: 'broken', layer: 'yours' })
  broken.places.settings.section.add({ id: 'boom', group: 'account', slot: 'after-banner', render: () => { throw new Error('account boom') } })
  const safeRoot = h('div', {}, ...settings.settingsAccount({ back: false }))
  assert.equal(failures.length, 1)
  assert.equal(failures[0].owner, 'broken')
  assert.match(text(safeRoot), /Runs on your own server/)
  assert.ok(find(safeRoot, 'account-hosted-promo'))
})

test('Email the makers offers a mailto link and a working Copy button with Copied feedback', async () => {
  const { settings } = fixture({ domain: 'maya.example.org', passkeys: [] })
  const copied = []
  const prevNav = Object.getOwnPropertyDescriptor(globalThis, 'navigator')
  Object.defineProperty(globalThis, 'navigator', {
    configurable: true,
    value: { clipboard: { writeText: async (v) => { copied.push(v) } } },
  })
  try {
    settings.settingsAccount({ back: false })
    await flush()
    const root = h('div', {}, ...settings.settingsAccount({ back: false }))
    const contact = find(root, 'account-contact')
    const mailto = tags(contact, 'a').find(a => a.getAttribute('href') === `mailto:${MAKERS_EMAIL}`)
    assert.ok(mailto)
    const copyBtn = find(contact, 'account-copy-btn')
    assert.ok(copyBtn, 'Email the makers has a Copy button')
    assert.equal(copyBtn.getAttribute('aria-label'), `Copy ${MAKERS_EMAIL}`)
    assert.equal(text(copyBtn), 'Copy')
    copyBtn.fire('click')
    await flush()
    assert.deepEqual(copied, [MAKERS_EMAIL])
    const after = h('div', {}, ...settings.settingsAccount({ back: false }))
    const afterBtn = find(after, 'account-copy-btn')
    assert.equal(text(afterBtn), 'Copied')
    assert.equal(afterBtn.getAttribute('aria-label'), `Copied ${MAKERS_EMAIL}`)
  } finally {
    if (prevNav) Object.defineProperty(globalThis, 'navigator', prevNav)
    else delete globalThis.navigator
  }
})
