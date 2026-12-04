// Real Chromium check of Settings › Account: own-server layout, plugin slots
// (after-banner + after-signing-in), passkey flow, sign-out/sign-in, contrast,
// 44px targets, and zero overflow at 390 and 1440 in light and dark.
import assert from 'node:assert/strict'
import { readFile, mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { oneProductFixture } from './one-product-fixture.mjs'
import { auditControls, assertControls } from './control-style-guard.mjs'
import { MAKERS_SITE, MAKERS_EMAIL, makersSiteName } from '../public/makers.js'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const out = process.env.ACCOUNT_EVIDENCE || path.join(process.env.TMPDIR || '/tmp', 'account-browser')
await mkdir(out, { recursive: true })
const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})
const source = await readFile('public/app.js', 'utf8')
const json = (res, body, status = 200) => {
  res.writeHead(status, { 'content-type': 'application/json' })
  res.end(JSON.stringify(body))
}

const DEMO_PLUGIN_JS = `
export function activate(loam) {
  const { h } = loam.ui
  loam.places.settings.section.add({
    id: 'plan',
    group: 'account',
    slot: 'after-banner',
    order: 10,
    render: ({ account }) => [
      h('section', { class: 'card account-summary', 'data-demo': 'plan' },
        h('p', { class: 'kicker', text: 'Your plan' }),
        h('div', { class: 'display account-headline', text: 'Hosted demo' }),
        h('p', { class: 'account-copy', text: account.domain ? 'Managed at ' + account.domain + '.' : 'Managed by a host plugin.' })),
    ],
  })
  loam.places.settings.section.add({
    id: 'leaving',
    group: 'account',
    slot: 'after-signing-in',
    title: 'Privacy and leaving',
    order: 10,
    render: () => [
      h('section', { class: 'card account-rows', 'data-demo': 'leaving' },
        h('div', { class: 'account-row' },
          h('div', { class: 'account-row-main' },
            h('div', { class: 'account-row-who' },
              h('div', { class: 'account-row-title', text: 'Download everything' }),
              h('p', { class: 'account-row-sub', text: 'All your files and your agents’ files, as ordinary files, at once.' })),
            h('button', { class: 'pillbtn account-action', type: 'button', text: 'Download' })))),
    ],
  })
}
`

const DEMO_PLUGIN_ROW = {
  id: 'hosted-demo',
  layer: 'yours',
  broken: null,
  warnings: [],
  name: 'Hosted demo',
  version: '0.1.0',
  author: 'Fixture',
  api: 0,
  kind: ['extension'],
  places: ['settings.section'],
  overrides: [],
  settings: null,
  format: 'PLUGIN.md',
  has: { page: true, page_main: true, server: false, assets: false, theme: false },
  touches: { network: [], record: 'none', memory: 'none', server: false },
  contributes: {},
  edited: false,
  effective: true,
  on: true,
  switch: 'plugin',
  files: '/v1/plugins/hosted-demo/files/',
}

async function auditAccountSurface(page) {
  return page.evaluate(() => {
    const visible = (node) => {
      const r = node.getBoundingClientRect(), css = getComputedStyle(node)
      if (!r.width || !r.height || css.visibility !== 'visible' || +css.opacity === 0 || node.closest('[inert]')) return false
      return true
    }
    const rgba = (s) => (s.match(/[\d.]+/g) || []).map(Number)
    const over = (a, b) => {
      const alpha = a[3] ?? 1
      return a.slice(0, 3).map((n, i) => n * alpha + b[i] * (1 - alpha))
    }
    const background = (node) => {
      const chain = []
      for (let p = node; p; p = p.parentElement) chain.unshift(p)
      return chain.reduce((bg, p) => over(rgba(getComputedStyle(p).backgroundColor), bg), [255, 255, 255])
    }
    const lum = (rgb) => rgb.map((n) => {
      n /= 255
      return n <= 0.04045 ? n / 12.92 : ((n + 0.055) / 1.055) ** 2.4
    }).reduce((a, v, i) => a + v * [0.2126, 0.7152, 0.0722][i], 0)
    const scope = document.querySelector('.account-page')
    const contrasts = []
    for (const node of scope.querySelectorAll('*')) {
      if (!visible(node) || ![...node.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim())) continue
      const css = getComputedStyle(node), bg = background(node), fg = rgba(css.color)
      const ink = over(fg, bg), l = [lum(ink), lum(bg)].sort((a, b) => b - a)
      const ratio = (l[0] + 0.05) / (l[1] + 0.05)
      if (ratio < 4.49) contrasts.push({ text: node.textContent.trim().slice(0, 60), cls: node.className, ratio: +ratio.toFixed(2) })
    }
    const scale = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--ui-scale')) || 1
    const targets = [...scope.querySelectorAll('button, .pillbtn[href]')].filter(visible).map((n) => {
      const r = n.getBoundingClientRect()
      return { text: n.textContent.trim(), width: +(r.width / scale).toFixed(1), height: +(r.height / scale).toFixed(1) }
    }).filter((r) => r.width < 43.9 || r.height < 43.9)
    const overflow = document.documentElement.scrollWidth > innerWidth
      || [...document.querySelectorAll('.sheet.settings, .setmain, .app-modal-body, .account-page')].some((n) => n.scrollWidth > n.clientWidth + 1)
    return { overflow, targets, contrasts }
  })
}

const reports = []
try {
  for (const width of [390, 1440]) {
    for (const mode of ['light', 'dark']) {
      const app = await oneProductFixture({ APPS_DOMAIN: 'maya.example.org' })
      let pluginOn = false
      let passkeyList = []
      app.routes['GET /v1/settings/appearance'] = (req, res) =>
        json(res, { phone: { theme: 'latte', mode, size: 100, options: {} }, desktop: { theme: 'latte', mode, size: 100, options: {} } })
      app.routes['GET /v1/plugins'] = (req, res) =>
        json(res, { api: 0, layers: { shipped: [], yours: '' }, plugins: pluginOn ? [{ ...DEMO_PLUGIN_ROW, on: true }] : [] })
      app.routes['GET /v1/plugins/hosted-demo/files/page/main.js'] = (req, res) => {
        res.writeHead(200, { 'content-type': 'text/javascript; charset=utf-8' })
        res.end(DEMO_PLUGIN_JS)
      }
      const context = await browser.newContext({
        viewport: { width, height: width === 390 ? 844 : 960 },
        colorScheme: mode,
        isMobile: width === 390,
        hasTouch: width === 390,
        reducedMotion: 'reduce',
        extraHTTPHeaders: { 'Remote-User': 'maya', 'Remote-Name': 'Maya' },
      })
      const errors = []
      await context.route('**/app.js', (route) => route.fulfill({
        contentType: 'text/javascript',
        body: source + '\nglobalThis.__acct={goSettings,openSheet,pluginLoader,schedule,state:page.state};',
      }))
      await context.route('**/_loam/passkeys', (route) => route.fulfill({ json: { passkeys: passkeyList } }))
      await context.route('**/_loam/login-code', (route) => route.fulfill({
        json: { code: 'K7QP2MXA', at: new Date().toISOString(), age_seconds: 5 },
      }))
      const page = await context.newPage()
      page.setDefaultTimeout(12000)
      page.on('pageerror', (e) => errors.push(e.message))
      page.on('response', (res) => {
        const p = new URL(res.url()).pathname
        if ((p === '/api/account' || p === '/api/plugins' || p.startsWith('/api/plugins/hosted-demo')) && res.status() >= 400) {
          errors.push(`HTTP ${res.status()} ${p}`)
        }
      })

      const settle = async () => {
        await page.evaluate(async () => {
          document.activeElement?.blur()
          await document.fonts.ready
          await new Promise(requestAnimationFrame)
          await new Promise(requestAnimationFrame)
        })
        await page.waitForTimeout(150)
      }
      // The page is taller than the viewport: a second shot of its end shows
      // From the makers (and Get in touch) as well.
      const shootBottom = async (name) => {
        await page.evaluate(() => {
          for (const el of document.querySelectorAll('.sheet.settings, .app-modal-body, .setmain')) el.scrollTop = el.scrollHeight
        })
        await settle()
        await page.screenshot({ path: path.join(out, name), animations: 'disabled' })
        await page.evaluate(() => {
          for (const el of document.querySelectorAll('.sheet.settings, .app-modal-body, .setmain')) el.scrollTop = 0
        })
      }
      try {
        await page.goto(app.url)
        await page.locator('.tt-row').first().waitFor()
        await page.evaluate(() => __acct.goSettings('account'))
        await page.locator('.account-summary').waitFor()
        await page.waitForFunction(() => document.querySelector('.account-username')?.textContent.includes('maya.example.org'))
        await settle()

        const ownText = await page.locator('.account-page').innerText()
        assert.match(ownText, /Signs in as maya · maya\.example\.org/)
        assert.match(ownText, /Runs on your own server/)
        assert.match(ownText, /By invitation for now\./)
        assert.ok(ownText.includes(MAKERS_EMAIL))
        assert.doesNotMatch(ownText, /\$\d+/)
        assert.doesNotMatch(ownText, /Loam on GitHub/)
        assert.doesNotMatch(ownText, /\bAccounts\b/)

        const ownAudit = await auditAccountSurface(page)
        assert.equal(ownAudit.overflow, false, `own ${width} ${mode}: overflow`)
        assert.deepEqual(ownAudit.targets, [], `own ${width} ${mode}: small targets ${JSON.stringify(ownAudit.targets)}`)
        assert.deepEqual(ownAudit.contrasts, [], `own ${width} ${mode}: low contrast ${JSON.stringify(ownAudit.contrasts)}`)
        const ownControls = await auditControls(page, '.account-page button, .account-page a.pillbtn')
        assertControls(ownControls.map((r) => ({ ...r, height: r.height / 0.9 })))

        // Verify exact links (loopback URL resolves portal pathname; real domain maps to auth.<domain>)
        const portalCheck = await page.evaluate(async () => {
          const { authSettingsURL, authLogoutURL } = await import('/passkey.js')
          return {
            settings: authSettingsURL('https://maya.example.org/'),
            logout: authLogoutURL('https://maya.example.org/'),
          }
        })
        assert.equal(portalCheck.settings, 'https://auth.maya.example.org/settings')
        assert.equal(portalCheck.logout, 'https://auth.maya.example.org/logout')
        assert.match(await page.getByRole('link', { name: 'Change password', exact: true }).getAttribute('href'), /\/settings$/)
        assert.match(await page.getByRole('link', { name: 'Add a passkey', exact: true }).getAttribute('href'), /\/settings$/)
        assert.match(await page.getByRole('link', { name: 'Sign out', exact: true }).getAttribute('href'), /\/logout$/)
        assert.equal(await page.getByRole('link', { name: `See ${makersSiteName()}`, exact: true }).getAttribute('href'), MAKERS_SITE)
        assert.equal(await page.getByRole('link', { name: MAKERS_EMAIL, exact: true }).getAttribute('href'), `mailto:${MAKERS_EMAIL}`)

        // Verify quiet action buttons have 1px hairline border and transparent fill
        const btnStyle = await page.getByRole('link', { name: 'Change password', exact: true }).evaluate((el) => {
          const s = getComputedStyle(el)
          return { bg: s.backgroundColor, borderW: s.borderTopWidth, borderS: s.borderTopStyle }
        })
        assert.equal(btnStyle.bg, 'rgba(0, 0, 0, 0)')
        assert.ok(parseFloat(btnStyle.borderW) >= 1 && parseFloat(btnStyle.borderW) <= 1.5, btnStyle.borderW)
        assert.equal(btnStyle.borderS, 'solid')

        await page.screenshot({ path: path.join(out, `account-own-${width}-${mode}.png`), animations: 'disabled' })
        await shootBottom(`account-own-${width}-${mode}-end.png`)

        // Copy button beside Email the makers copies the address and shows Copied.
        await page.evaluate(() => {
          window.__copied = []
          Object.defineProperty(navigator, 'clipboard', {
            configurable: true,
            value: { writeText: async (v) => { window.__copied.push(v) } },
          })
        })
        const copyEmailBtn = page.getByRole('button', { name: `Copy ${MAKERS_EMAIL}`, exact: true })
        await copyEmailBtn.scrollIntoViewIfNeeded()
        await copyEmailBtn.click()
        await page.getByRole('button', { name: `Copied ${MAKERS_EMAIL}`, exact: true }).waitFor()
        assert.deepEqual(await page.evaluate(() => window.__copied), [MAKERS_EMAIL])
        await shootBottom(`account-own-${width}-${mode}-copied.png`)

        // Interactive passkey code flow (prevent popup navigation so we stay on page)
        await page.evaluate(() => {
          const a = [...document.querySelectorAll('.account-page a')].find(el => el.textContent.trim() === 'Add a passkey')
          a.addEventListener('click', (e) => e.preventDefault(), { once: true })
        })
        await page.getByRole('link', { name: 'Add a passkey', exact: true }).click()
        await page.getByText('K7QP2MXA', { exact: true }).waitFor()
        await page.getByRole('button', { name: 'Done', exact: true }).click()
        await page.waitForFunction(() => !document.querySelector('.passkey-flow'))

        // Relayed passkeys list renders inside the Signing in card with Remove links
        passkeyList = [
          { id: 1, description: 'iPhone', created_at: '2026-11-16T18:02:00Z', last_used_at: '2026-11-17T08:10:00Z' },
          { id: 2, description: 'Mac', created_at: '2026-11-17T09:00:00Z', last_used_at: '0001-01-01T00:00:00Z' },
        ]
        await page.evaluate(() => __acct.goSettings('account'))
        await page.getByText('Your passkeys', { exact: true }).waitFor()
        assert.equal(await page.locator('.passkey-item').count(), 2)
        assert.equal(await page.getByRole('link', { name: 'Add another passkey', exact: true }).count(), 1)
        passkeyList = []
        await page.evaluate(() => __acct.goSettings('account'))
        await page.getByText('A quicker way in', { exact: true }).waitFor()

        // Enable throwaway demo plugin and verify slots + stepping aside
        pluginOn = true
        await page.evaluate(() => __acct.pluginLoader.refresh())
        await page.locator('[data-demo="plan"]').waitFor()
        await page.locator('[data-demo="leaving"]').waitFor()
        await page.evaluate(() => {
          for (const el of document.querySelectorAll('.sheet.settings, .app-modal-body, .setmain')) el.scrollTop = 0
        })
        await settle()

        const pluginText = await page.locator('.account-page').innerText()
        assert.match(pluginText, /Hosted demo/)
        assert.match(pluginText, /Privacy and leaving/i)
        assert.match(pluginText, /Download everything/)
        assert.ok(pluginText.includes(MAKERS_EMAIL))
        assert.doesNotMatch(pluginText, /Runs on your own server/)
        assert.doesNotMatch(pluginText, /Hosted Loam/)

        const pluginAudit = await auditAccountSurface(page)
        assert.equal(pluginAudit.overflow, false, `plugin ${width} ${mode}: overflow`)
        assert.deepEqual(pluginAudit.targets, [], `plugin ${width} ${mode}: small targets`)
        assert.deepEqual(pluginAudit.contrasts, [], `plugin ${width} ${mode}: low contrast ${JSON.stringify(pluginAudit.contrasts)}`)
        const pluginControls = await auditControls(page, '.account-page button, .account-page a.pillbtn')
        assertControls(pluginControls.map((r) => ({ ...r, height: r.height / 0.9 })))
        await page.screenshot({ path: path.join(out, `account-plugin-${width}-${mode}.png`), animations: 'disabled' })
        await shootBottom(`account-plugin-${width}-${mode}-end.png`)

        // Disable plugin and confirm own-server cards return
        pluginOn = false
        await page.evaluate(() => __acct.pluginLoader.refresh())
        await page.locator('.account-summary').waitFor()
        await page.locator('.account-hosted-promo').waitFor()

        assert.deepEqual(errors, [], `page errors at ${width} ${mode}`)
        reports.push({ width, mode, ownAudit, pluginAudit, errors })
        console.log(`PASS account ${width} ${mode}`)
      } finally {
        await context.close()
        await app.close()
      }
    }
  }
  await writeFile(path.join(out, 'results.json'), JSON.stringify(reports, null, 2))
} finally {
  await browser.close()
}
