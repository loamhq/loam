import test from 'node:test'
import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import { mkdtemp, rm } from 'node:fs/promises'
import http from 'node:http'
import os from 'node:os'
import path from 'node:path'
import { StringDecoder } from 'node:string_decoder'
import vm from 'node:vm'
import {
  detectInstallContext,
  parseInstallIntent,
  renderLoamInstallCSS,
  renderLoamInstallJS,
  scopeRootToHost,
  shouldSuppressInstall,
} from '../src/install-card.js'
import { fakeBroker, appAgainst, closing } from './harness.js'

function rawRequest(port, path, headers = {}) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, path, method: 'GET', headers }, (res) => {
      const chunks = []
      res.on('data', (c) => chunks.push(c))
      res.on('end', () => resolve({
        status: res.statusCode,
        headers: res.headers,
        body: Buffer.concat(chunks).toString('utf8'),
      }))
    })
    req.on('error', reject)
    req.end()
  })
}

test('scopeRootToHost rewrites :root and :root[attr] selectors to valid Shadow DOM :host selectors', () => {
  const input = `:root { --paper-page: #eee; }
:root[data-theme="dark"] { --paper-page: #111; }
:root[data-look="latte"][data-theme="light"] { --paper-raised: #FAF8F4; }
:root[data-theme="dark"] .theme-preview[data-look="latte"] { --paper-raised: #302E2A; }`
  const out = scopeRootToHost(input)
  assert.match(out, /^:host \{ --paper-page: #eee; \}/m)
  assert.match(out, /^:host\(\[data-theme="dark"\]\) \{ --paper-page: #111; \}/m)
  assert.match(out, /^:host\(\[data-look="latte"\]\[data-theme="light"\]\) \{ --paper-raised: #FAF8F4; \}/m)
  assert.match(out, /^:host\(\[data-theme="dark"\]\) \.theme-preview\[data-look="latte"\] \{/m)
  assert.doesNotMatch(out, /:root\b/)
})

test('parseInstallIntent detects query and hash markers and strips only loam-install', () => {
  assert.equal(parseInstallIntent('https://app-garden.example.test/x/garden/'), null)
  assert.equal(parseInstallIntent('https://app-garden.example.test/x/garden/?foo=bar'), null)

  assert.deepEqual(
    parseInstallIntent('https://app-garden.example.test/x/garden/?loam-install=1'),
    { mode: 'default', cleanUrl: '/x/garden/' },
  )
  assert.deepEqual(
    parseInstallIntent('https://app-garden.example.test/x/garden/?view=island&loam-install=overlay#tree'),
    { mode: 'overlay', cleanUrl: '/x/garden/?view=island#tree' },
  )
  assert.deepEqual(
    parseInstallIntent('https://app-garden.example.test/x/garden/#loam-install=1'),
    { mode: 'default', cleanUrl: '/x/garden/' },
  )
  assert.deepEqual(
    parseInstallIntent('https://app-garden.example.test/x/garden/#section=2&loam-install=overlay'),
    { mode: 'overlay', cleanUrl: '/x/garden/#section=2' },
  )
})

test('shouldSuppressInstall hides when framed or already standalone, except Android WebAPK overlay', () => {
  assert.equal(shouldSuppressInstall({ mode: 'default', standalone: false, android: false, framed: true }), true)
  assert.equal(shouldSuppressInstall({ mode: 'overlay', standalone: false, android: true, framed: true }), true)
  assert.equal(shouldSuppressInstall({ mode: 'default', standalone: true, android: false, framed: false }), true)
  assert.equal(shouldSuppressInstall({ mode: 'default', standalone: true, android: true, framed: false }), true)
  assert.equal(shouldSuppressInstall({ mode: 'overlay', standalone: true, android: false, framed: false }), true)
  // Out-of-scope overlay opened from installed Android Loam reports standalone from Loam's WebAPK.
  assert.equal(shouldSuppressInstall({ mode: 'overlay', standalone: true, android: true, framed: false }), false)
  assert.equal(shouldSuppressInstall({ mode: 'default', standalone: false, android: true, framed: false }), false)
})

test('detectInstallContext selects the right fallback context per browser and OS', () => {
  assert.deepEqual(
    detectInstallContext({ userAgent: 'Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 Chrome/158.0.0.0 Mobile Safari/537.36' }),
    { id: 'android-chrome', expectsPrompt: true, touch: true },
  )
  assert.deepEqual(
    detectInstallContext({ userAgent: 'Mozilla/5.0 (Android 15; Mobile; rv:134.0) Gecko/134.0 Firefox/134.0' }),
    { id: 'android-firefox', expectsPrompt: false, touch: true },
  )
  assert.deepEqual(
    detectInstallContext({ userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 Version/18.1 Mobile/15E148 Safari/604.1' }),
    { id: 'ios-safari', expectsPrompt: false, touch: true },
  )
  assert.deepEqual(
    detectInstallContext({ userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 FxiOS/134.0 Mobile/15E148 Safari/605.1.15' }),
    { id: 'ios-firefox', expectsPrompt: false, touch: true },
  )
  assert.deepEqual(
    detectInstallContext({ userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/18.1 Safari/605.1.15', maxTouchPoints: 5, platform: 'MacIntel' }),
    { id: 'ios-safari', expectsPrompt: false, touch: true },
  )
  assert.deepEqual(
    detectInstallContext({ userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 14_7) AppleWebKit/605.1.15 Version/18.1 Safari/605.1.15', maxTouchPoints: 0, platform: 'MacIntel' }),
    { id: 'desktop-safari', expectsPrompt: false, touch: false },
  )
  assert.deepEqual(
    detectInstallContext({ userAgent: 'Mozilla/5.0 (X11; Linux x86_64; rv:134.0) Gecko/20100101 Firefox/134.0' }),
    { id: 'desktop-firefox', expectsPrompt: false, touch: false },
  )
  assert.deepEqual(
    detectInstallContext({ userAgent: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/158.0.0.0 Safari/537.36 Edg/158.0.0.0' }),
    { id: 'desktop-edge', expectsPrompt: true, touch: false },
  )
})

test('renderLoamInstallJS compiles cleanly as JavaScript and renderLoamInstallCSS carries theme tokens', () => {
  const js = renderLoamInstallJS()
  assert.doesNotThrow(() => new vm.Script(js, { filename: 'loam-install.js' }))
  const css = renderLoamInstallCSS({
    tokensCss: ':root { --paper-raised: #f6f6f6; }',
    themesCss: ':root[data-look="latte"][data-theme="dark"] { --paper-raised: #302E2A; }',
  })
  assert.match(css, /:host \{ --paper-raised: #f6f6f6; \}/)
  assert.match(css, /:host\(\[data-look="latte"\]\[data-theme="dark"\]\)/)
  assert.match(css, /\.card\.ready/)
})

test('/loam-install.js and /loam-install.css are served on main and alias hosts with ETag revalidation and blocked for unknown alias hosts', async (t) => {
  const plugins = [
    { id: 'garden', name: 'Garden', description: 'Island', kind: ['app'], effective: true, on: true, broken: false },
  ]
  const broker = await fakeBroker({
    'GET /v1/plugins': (_req, res) => res.end(JSON.stringify({ plugins })),
  })
  const app = await appAgainst(broker, {
    APPS_DOMAIN: 'example.test',
    APP_ALIASES: '1',
    APP_MAIN_ORIGIN: 'https://example.test',
  })
  t.after(closing(app, broker))
  const port = new URL(app.url).port

  for (const path of ['/loam-install.js', '/loam-install.css']) {
    const mainRes = await rawRequest(port, path, { Host: 'example.test' })
    assert.equal(mainRes.status, 200, `main ${path}`)
    assert.ok(mainRes.headers.etag, `etag on ${path}`)

    const reval = await rawRequest(port, path, { Host: 'example.test', 'If-None-Match': mainRes.headers.etag })
    assert.equal(reval.status, 304, `304 on ${path}`)

    const aliasRes = await rawRequest(port, path, { Host: 'app-garden.example.test' })
    assert.equal(aliasRes.status, 200, `alias ${path}`)

    const badAlias = await rawRequest(port, path, { Host: 'app-missing.example.test' })
    assert.equal(badAlias.status, 404, `unknown alias ${path}`)
  }
})

const HAS_CHROME = spawnSync('which', ['chromium-headless-shell']).status === 0

async function withChromePage(fn) {
  const profile = await mkdtemp(path.join(os.tmpdir(), 'loam-ic-'))
  const child = spawn('chromium-headless-shell', [
    '--headless', '--no-sandbox', '--disable-dev-shm-usage', '--hide-scrollbars', '--mute-audio',
    '--disable-background-networking', '--disable-component-update', '--disable-sync', '--disable-extensions',
    '--no-first-run', '--no-default-browser-check', `--user-data-dir=${profile}`,
    '--remote-debugging-pipe', 'about:blank',
  ], { detached: true, stdio: ['ignore', 'ignore', 'ignore', 'pipe', 'pipe'] })
  let next = 0
  let buffered = ''
  const pending = new Map()
  const decoder = new StringDecoder('utf8')
  const failAll = (err) => {
    for (const p of pending.values()) p.reject(err)
    pending.clear()
  }
  child.on('error', () => failAll(new Error('chrome error')))
  child.on('exit', () => failAll(new Error('chrome exited')))
  child.stdio[4].on('data', (chunk) => {
    buffered += decoder.write(chunk)
    let end
    while ((end = buffered.indexOf('\0')) >= 0) {
      const raw = buffered.slice(0, end)
      buffered = buffered.slice(end + 1)
      let msg
      try { msg = JSON.parse(raw) } catch { continue }
      if (msg.id && pending.has(msg.id)) {
        const p = pending.get(msg.id)
        pending.delete(msg.id)
        if (msg.error) p.reject(new Error(msg.error.message || 'CDP error'))
        else p.resolve(msg.result)
      }
    }
  })
  const cmd = (method, params = {}, sessionId) => new Promise((resolve, reject) => {
    const id = ++next
    pending.set(id, { resolve, reject })
    child.stdio[3].write(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }) + '\0')
  })
  try {
    await cmd('Browser.getVersion')
    return await fn(cmd)
  } finally {
    failAll(new Error('done'))
    if (child.pid) { try { process.kill(-child.pid, 'SIGKILL') } catch {} }
    await rm(profile, { recursive: true, force: true }).catch(() => {})
  }
}

test('install card in headless Chromium: dormant on normal/iframe visits, strips URL, handles prompt+appinstalled, fallback, overlay, and dismiss', { skip: !HAS_CHROME, timeout: 30000 }, async (t) => {
  const plugins = [
    { id: 'garden', name: 'Garden', description: 'Island', kind: ['app'], effective: true, on: true, broken: false },
  ]
  const broker = await fakeBroker({
    'GET /v1/plugins': (_req, res) => res.end(JSON.stringify({ plugins })),
    'GET /v1/settings/appearance': (_req, res) => res.end(JSON.stringify({
      desktop: { mode: 'system', theme: 'latte' },
      phone: { mode: 'system', theme: 'latte' },
    })),
  })
  const app = await appAgainst(broker)
  t.after(closing(app, broker))

  // Tiny test front server simulating plugin-gateway + app server on one origin.
  const front = http.createServer(async (req, res) => {
    const u = new URL(req.url, 'http://127.0.0.1')
    if (u.pathname === '/x/garden/') {
      res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' })
      return res.end(`<!doctype html><html><head><title>Garden</title>
        <link rel="manifest" href="/app-manifests/garden/manifest.webmanifest" crossorigin="use-credentials" data-loam-manifest>
        <script defer src="/loam-install.js" data-loam-install></script>
      </head><body><h1>Garden</h1></body></html>`)
    }
    if (u.pathname === '/frame-host') {
      res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' })
      return res.end('<!doctype html><html><body><iframe id="f" src="/x/garden/?loam-install=1"></iframe></body></html>')
    }
    const upstream = await fetch(`${app.url}${u.pathname}${u.search}`)
    const buf = Buffer.from(await upstream.arrayBuffer())
    res.writeHead(upstream.status, { 'content-type': upstream.headers.get('content-type') || 'application/octet-stream' })
    res.end(buf)
  })
  await new Promise((r) => front.listen(0, '127.0.0.1', r))
  t.after(() => new Promise((r) => front.close(r)))
  const base = `http://127.0.0.1:${front.address().port}`

  await withChromePage(async (cmd) => {
    const openTab = async (url, { ua, injectJs } = {}) => {
      const { targetId } = await cmd('Target.createTarget', { url: 'about:blank' })
      const { sessionId } = await cmd('Target.attachToTarget', { targetId, flatten: true })
      const send = (m, p) => cmd(m, p, sessionId)
      await send('Page.enable')
      await send('Runtime.enable')
      if (ua) await send('Emulation.setUserAgentOverride', { userAgent: ua })
      if (injectJs) await send('Page.addScriptToEvaluateOnNewDocument', { source: injectJs })
      await send('Page.navigate', { url })
      await send('Runtime.evaluate', {
        expression: 'new Promise(r => document.readyState === "complete" ? setTimeout(r, 150) : window.addEventListener("load", () => setTimeout(r, 150), { once: true }))',
        awaitPromise: true,
      })
      return {
        evalJs: async (expr) => (await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true })).result.value,
        close: () => cmd('Target.closeTarget', { targetId }),
      }
    }

    // 1. Normal visit: no card appears.
    const t1 = await openTab(`${base}/x/garden/`)
    assert.equal(await t1.evalJs('Boolean(document.querySelector("[data-loam-install-card]"))'), false)
    await t1.close()

    // 2. Framed inside iframe even with ?loam-install=1: no card appears.
    const t2 = await openTab(`${base}/frame-host`)
    assert.equal(await t2.evalJs('Boolean(document.getElementById("f").contentDocument.querySelector("[data-loam-install-card]"))'), false)
    await t2.close()

    // 3. Prompt available (Android Chrome): strips URL, shows Install Garden + Install button, calls prompt(), transitions on appinstalled, Done dismisses.
    const androidUA = 'Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 Chrome/158.0.0.0 Mobile Safari/537.36'
    const t3 = await openTab(`${base}/x/garden/?loam-install=1&keep=yes`, { ua: androidUA })
    assert.equal(await t3.evalJs('location.pathname + location.search'), '/x/garden/?keep=yes')
    const promptState = await t3.evalJs(`(async () => {
      window.__promptCalled = 0
      const ev = new Event('beforeinstallprompt', { cancelable: true })
      ev.prompt = () => { window.__promptCalled++; return Promise.resolve() }
      ev.userChoice = Promise.resolve({ outcome: 'accepted' })
      window.dispatchEvent(ev)
      await new Promise(r => setTimeout(r, 50))
      const host = document.querySelector('[data-loam-install-card]')
      const sr = host && host.shadowRoot
      const title = sr && sr.querySelector('.title')?.textContent
      const btn = sr && sr.querySelector('.btn.primary')
      const btnText = btn && btn.textContent
      btn.click()
      await new Promise(r => setTimeout(r, 40))
      window.dispatchEvent(new Event('appinstalled'))
      await new Promise(r => setTimeout(r, 40))
      const installedTitle = sr.querySelector('.title')?.textContent
      const installedSub = sr.querySelector('.sub')?.textContent
      sr.querySelector('.btn.quiet').click()
      await new Promise(r => setTimeout(r, 20))
      return {
        promptCalled: window.__promptCalled,
        title,
        btnText,
        installedTitle,
        installedSub,
        dismissed: !document.querySelector('[data-loam-install-card]'),
      }
    })()`)
    assert.deepEqual(promptState, {
      promptCalled: 1,
      title: 'Install Garden',
      btnText: 'Install',
      installedTitle: 'Garden installed',
      installedSub: 'Find it on your home screen.',
      dismissed: true,
    })
    await t3.close()

    // 4. Android WebAPK overlay (?loam-install=overlay) where matchMedia(display-mode: standalone) is TRUE:
    //    card STILL appears in fallback mode with ⋮ › Install app, and Escape dismisses it.
    const t4 = await openTab(`${base}/x/garden/?loam-install=overlay`, {
      ua: androidUA,
      injectJs: `(() => {
        const orig = window.matchMedia.bind(window)
        window.matchMedia = (q) => q.includes('display-mode: standalone')
          ? { matches: true, media: q, addEventListener() {}, removeEventListener() {} }
          : orig(q)
      })()`,
    })
    const overlayRes = await t4.evalJs(`(async () => {
      await new Promise(r => setTimeout(r, 420))
      const host = document.querySelector('[data-loam-install-card]')
      const sr = host && host.shadowRoot
      const state = sr && sr.querySelector('.card')?.getAttribute('data-state')
      const guide = sr && sr.querySelector('.guide')?.textContent
      const hasDotsSvg = Boolean(sr && sr.querySelector('.keycap svg circle'))
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
      await new Promise(r => setTimeout(r, 20))
      return { state, guide, hasDotsSvg, dismissed: !document.querySelector('[data-loam-install-card]') }
    })()`)
    assert.equal(overlayRes.state, 'fallback')
    assert.match(overlayRes.guide, /Tap.*Install app/)
    assert.equal(overlayRes.hasDotsSvg, true)
    assert.equal(overlayRes.dismissed, true)
    await t4.close()

    // 5. Already installed standalone (?loam-install=1, NOT overlay): card stays suppressed.
    const t5 = await openTab(`${base}/x/garden/?loam-install=1`, {
      ua: androidUA,
      injectJs: `(() => {
        const orig = window.matchMedia.bind(window)
        window.matchMedia = (q) => q.includes('display-mode: standalone')
          ? { matches: true, media: q, addEventListener() {}, removeEventListener() {} }
          : orig(q)
      })()`,
    })
    await t5.evalJs('new Promise(r => setTimeout(r, 400))')
    assert.equal(await t5.evalJs('Boolean(document.querySelector("[data-loam-install-card]"))'), false)
    await t5.close()
  })
})
