import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import http from 'node:http'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { installDom } from './fakedom.js'
import {
  isCardLang,
  normalizeHost,
  parseCardInfo,
  isInsideHost,
  outsideHostsOf,
  classifyCardUrl,
  cardTitle,
  cardFallbackLine,
  stripCardBlocks,
  holdPartialCardFence,
  countClosedCards,
  receiptLabel,
  hasAgentMovedOn,
  CARD_BASE_CSS,
} from '../public/card-doc.js'
import {
  cardFrameNonce,
  cardHostHeaders,
  cardFrameHeaders,
  renderCardHost,
  renderCardFrame,
} from '../src/card-frame.js'
import { createApp } from '../src/server.js'
import { markdown, strip } from '../public/markdown.js'
import { applyThreadEvent } from '../public/thread-record.js'
import { pluginData } from '../public/plugin-loader.js'

test('card fence recognition and send= host parsing', () => {
  assert.equal(isCardLang('card'), true)
  assert.equal(isCardLang('CARD Pick one'), true)
  assert.equal(isCardLang('cardboard'), false)
  assert.equal(isCardLang('visual'), false)
  assert.equal(isCardLang('html'), false)

  assert.equal(normalizeHost('Accounts.Google.COM'), 'accounts.google.com')
  assert.equal(normalizeHost('https://api.example.com:443/v1/hook'), 'api.example.com')
  assert.equal(normalizeHost('http://127.0.0.1:45678/hook'), '127.0.0.1:45678')
  assert.equal(normalizeHost('http://example.com:80/'), 'example.com')
  assert.equal(normalizeHost('*.example.com'), '')
  assert.equal(normalizeHost('user:pass@example.com'), '')
  assert.equal(normalizeHost('javascript:alert(1)'), '')

  const info = parseCardInfo('card Send status send=hooks.slack.com,https://api.example.com/a send="127.0.0.1:9999"')
  assert.equal(info.title, 'Send status')
  assert.deepEqual(info.hosts, ['hooks.slack.com', 'api.example.com', '127.0.0.1:9999'])
  assert.equal(info.report, '')
  assert.equal(info.topic, '')

  const rep = parseCardInfo('card report=A1B2C3D4E5F67890 topic=report:lost-message')
  assert.equal(rep.report, 'a1b2c3d4e5f67890')
  assert.equal(rep.topic, 'report:lost-message')
  assert.equal(rep.title, '')
  assert.equal(cardTitle('card report=a1b2c3d4e5f67890'), 'Report to Loam’s makers')
  assert.equal(stripCardBlocks('Hi\n\n```card report=a1b2c3d4e5f67890 topic=report:lost\n```\n'), 'Hi\n\nCard: Report to Loam’s makers\n')
  assert.equal(parseCardInfo('card report=not-hex').report, '')
})

test('inside-Loam vs outside-Loam classification ("Leaves Loam")', () => {
  const ctx = { appOrigin: 'https://sam.loam.example', appHost: 'sam.loam.example', appsDomain: 'sam.loam.example' }
  assert.equal(isInsideHost('sam.loam.example', ctx), true)
  assert.equal(isInsideHost('ada.sam.loam.example', ctx), true)
  assert.equal(isInsideHost('auth.sam.loam.example', ctx), false)
  assert.equal(isInsideHost('accounts.google.com', ctx), false)

  assert.deepEqual(
    outsideHostsOf(['ada.sam.loam.example', 'accounts.google.com', 'hooks.slack.com'], ctx),
    ['accounts.google.com', 'hooks.slack.com'],
  )

  assert.equal(classifyCardUrl('/x/people/api/order', ctx).kind, 'plugin')
  assert.equal(classifyCardUrl('https://ada.sam.loam.example/api/rank', ctx).kind, 'app')
  assert.equal(classifyCardUrl('https://accounts.google.com/o/oauth2', ctx).kind, 'outside')
  assert.equal(classifyCardUrl('/api/keys', ctx).kind, 'blocked')
  assert.equal(classifyCardUrl('https://sam.loam.example/api/threads', ctx).kind, 'blocked')
  assert.equal(classifyCardUrl('https://auth.sam.loam.example/', ctx).kind, 'blocked')
  assert.equal(classifyCardUrl('/x/../api/keys', ctx).kind, 'blocked')

  // Local test origin distinguishes different localhost ports as outside hosts.
  const local = { appOrigin: 'http://127.0.0.1:41000', appHost: '127.0.0.1:41000', appsDomain: '' }
  assert.deepEqual(outsideHostsOf(['127.0.0.1:41000', '127.0.0.1:45678'], local), ['127.0.0.1:45678'])
  assert.equal(classifyCardUrl('http://127.0.0.1:45678/hook', local).kind, 'outside')
})

test('fallback labels, stripping, partial fence hold, counts, and receipt text', () => {
  assert.equal(cardTitle('card', '<div class="ask">Who first?</div>'), 'Who first?')
  assert.equal(cardFallbackLine('card Choose send=api.example.com', '<p>hi</p>'), 'Card: Choose')
  const md = 'Intro\n\n```card Sync key\n<input type="password">\n```\n\n```html\n<p>keep</p>\n```'
  const stripped = stripCardBlocks(md)
  assert.ok(stripped.includes('Card: Sync key'))
  assert.ok(!stripped.includes('type="password"'))
  assert.ok(stripped.includes('<p>keep</p>'))
  assert.equal(countClosedCards(md), 1)
  assert.equal(countClosedCards('```card Unclosed\n<p>x</p>'), 0)

  assert.equal(holdPartialCardFence('Hello\n```car'), 'Hello')
  assert.equal(holdPartialCardFence('Hello\n```card'), 'Hello')
  assert.equal(holdPartialCardFence('Hello\n```css'), 'Hello\n```css')
  assert.equal(receiptLabel('✓ Always allow reading mail'), 'Always allow reading mail')
})

test('hasAgentMovedOn keeps siblings open across card replies and owner messages until agent moves on', () => {
  const base = [
    { id: 'm1', author: 'ada', kind: 'message', text: 'Three cards' },
    { id: 'm2', author: 'owner', kind: 'message', text: '✓ First', card_receipt: { card_id: 'm1:0', kind: 'reply' } },
    { id: 'm3', author: 'ada', kind: 'message', text: 'Got First.', card_reply_to: 'm1' },
    { id: 'm4', author: 'owner', kind: 'message', text: '✓ Second', card_receipt: { card_id: 'm1:1', kind: 'reply' } },
    { id: 'm5', author: 'ada', kind: 'message', text: 'Got Second.', card_reply_to: 'm1' },
    { id: 'm6', author: 'owner', kind: 'message', text: 'Typing my own note here' },
    { id: 'm7', author: 'lin', kind: 'message', text: 'Another agent chiming in' },
    { id: 'm8', author: 'ada', kind: 'system', text: 'System notice' },
    { id: 'm9', author: 'ada', kind: 'message', text: 'Still typing…', streaming: true },
  ]
  assert.equal(hasAgentMovedOn(base, 'm1', 'ada'), false)

  // A completed later message by ada without card_reply_to='m1' moves on.
  const moved = [...base, { id: 'm10', author: 'ada', kind: 'message', text: 'Moving on to the new topic.' }]
  assert.equal(hasAgentMovedOn(moved, 'm1', 'ada'), true)

  // A card_reply_to pointing at a different message also counts as moving on for m1.
  const otherCard = [...base, { id: 'm10', author: 'ada', kind: 'message', text: 'Answering m7 card', card_reply_to: 'm7' }]
  assert.equal(hasAgentMovedOn(otherCard, 'm1', 'ada'), true)
})

test('card-host and card-frame CSP headers enforce opaque sandbox and strict nonce without unsafe-inline/eval', () => {
  const n1 = cardFrameNonce()
  const n2 = cardFrameNonce()
  assert.notEqual(n1, n2)
  const hostCsp = cardHostHeaders(n1)['content-security-policy']
  assert.ok(hostCsp.includes("frame-src 'self'"))
  assert.ok(hostCsp.includes(`script-src 'nonce-${n1}'`))
  assert.ok(!hostCsp.includes("'unsafe-eval'"))

  const frameCsp = cardFrameHeaders(n2)['content-security-policy']
  assert.ok(frameCsp.includes('sandbox allow-scripts'))
  assert.ok(frameCsp.includes("connect-src 'none'"))
  assert.ok(frameCsp.includes("frame-src 'none'"))
  assert.ok(frameCsp.includes("child-src 'none'"))
  assert.ok(frameCsp.includes("worker-src 'none'"))
  assert.ok(frameCsp.includes("form-action 'none'"))
  assert.ok(frameCsp.includes(`script-src 'nonce-${n2}'`))
  assert.ok(!/script-src[^;]*'unsafe-inline'/.test(frameCsp))
  assert.ok(!frameCsp.includes("'unsafe-eval'"))
  assert.ok(renderCardHost(n1).includes(`/card-frame.html#c=`))
  assert.ok(renderCardFrame(n2).includes('RTCPeerConnection'))
})

test('markdown renders card blocks via cards option and falls back calmly elsewhere', () => {
  installDom()
  const src = 'Before.\n\n```card Pick one\n<button data-reply="A">A</button>\n```\n\n```cardboard\nraw\n```'
  const seen = []
  const withCards = markdown(src, {
    cards: {
      draw(block, idx) {
        seen.push({ lang: block.lang, idx, closed: block.closed })
        const el = document.createElement('div')
        el.className = 'stub-card'
        return el
      },
    },
  })
  assert.equal(seen.length, 1)
  assert.equal(seen[0].lang, 'card Pick one')
  assert.equal(seen[0].idx, 0)
  assert.equal(seen[0].closed, true)
  assert.ok(withCards.some((n) => n.className === 'stub-card'))

  const fallback = markdown(src)
  assert.ok(fallback.some((n) => n.className?.includes('md-card-fallback')))
  assert.equal(strip(src).includes('Card: Pick one'), true)
  assert.equal(strip(src).includes('data-reply'), false)
})

test('thread-record applies thread.snapshot and card.updated events cleanly', () => {
  const open = { thread: { id: 't-1', members: [] }, messages: [], permissions: new Map(), typing: new Set() }
  applyThreadEvent(open, {
    type: 'thread.snapshot',
    turns: [],
    card_states: { 'm1:0': { status: 'closed' } },
    pending_cards: [{ id: 'pc-1', thread_id: 't-1', status: 'pending', title: 'Approve' }],
  })
  assert.equal(open.cardStates['m1:0'].status, 'closed')
  assert.equal(open.pendingCards.length, 1)

  applyThreadEvent(open, {
    type: 'card.updated',
    card: { id: 'pc-1', thread_id: 't-1', status: 'answered' },
  })
  assert.equal(open.pendingCards.length, 0)
})

test('pluginData exposes loam.data.cards methods', async () => {
  const calls = []
  const data = pluginData(async (method, path, body) => { calls.push({ method, path, body }); return { ok: true } })
  await data.cards.list({ thread_id: 't-1', plugin: 'google' })
  await data.cards.create({ plugin: 'google', html: '<p>x</p>' })
  await data.cards.resolve('pc-123', { status: 'answered', summary: 'Allowed' })
  await data.cards.remove('pc-123')
  assert.equal(calls[0].path, '/cards?thread_id=t-1&plugin=google')
  assert.equal(calls[1].method, 'POST')
  assert.equal(calls[2].path, '/cards/pc-123/resolve')
  assert.equal(calls[3].method, 'DELETE')
})

test('server serves /card-host.html, /card-frame.html and relays card API routes without double-encoding JSON', async () => {
  const brokerCalls = []
  const fakeBroker = {
    async json(method, path, body) {
      brokerCalls.push({ method, path, body })
      return { status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true, echo: body ?? null }) }
    },
    async file() { return { status: 404 } },
    async health() { return { configured: true, ok: true } },
  }
  const { server } = createApp({
    config: { port: 0, host: '127.0.0.1', logLevel: 'off', brokerUrl: 'http://127.0.0.1:9', brokerToken: 't', appMedia: { dir: '/tmp' } },
    broker: fakeBroker,
  })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  const { port } = server.address()
  const base = `http://127.0.0.1:${port}`
  try {
    const hRes = await fetch(`${base}/card-host.html`)
    assert.equal(hRes.status, 200)
    assert.ok(hRes.headers.get('content-security-policy').includes("frame-src 'self'"))

    const fRes = await fetch(`${base}/card-frame.html`)
    assert.equal(fRes.status, 200)
    assert.ok(fRes.headers.get('content-security-policy').includes("connect-src 'none'"))

    const rRes = await fetch(`${base}/api/threads/t-abc/cards/m1%3A0/respond`, {
      method: 'POST',
      headers: { 'content-type': 'application/json', origin: base, 'sec-fetch-site': 'same-origin' },
      body: JSON.stringify({ action: 'reply', text: 'Yes' }),
    })
    assert.equal(rRes.status, 200)
    assert.equal(rRes.headers.get('cache-control'), 'no-store')
    const rJson = await rRes.json()
    assert.equal(rJson.echo.action, 'reply')
    assert.equal(rJson.echo.text, 'Yes')
    assert.equal(rJson.echo._app_host, `127.0.0.1:${port}`)

    const listRes = await fetch(`${base}/api/cards?status=pending&include_inline=1`, {
      headers: { origin: base, 'sec-fetch-site': 'same-origin' },
    })
    assert.equal(listRes.status, 200)
    assert.ok(brokerCalls.at(-1).path.startsWith('/v1/cards?status=pending&include_inline=1&_app_host='))

    const repGet = await fetch(`${base}/api/threads/t-abc/cards/m1%3A0/report`, {
      headers: { origin: base, 'sec-fetch-site': 'same-origin' },
    })
    assert.equal(repGet.status, 200)
    assert.equal(brokerCalls.at(-1).method, 'GET')
    assert.equal(brokerCalls.at(-1).path, '/v1/threads/t-abc/cards/m1%3A0/report')

    const repPost = await fetch(`${base}/api/threads/t-abc/cards/m1%3A0/report`, {
      method: 'POST',
      headers: { 'content-type': 'application/json', origin: base, 'sec-fetch-site': 'same-origin' },
      body: JSON.stringify({ action: 'send' }),
    })
    assert.equal(repPost.status, 200)
    assert.equal(brokerCalls.at(-1).method, 'POST')
    assert.equal(brokerCalls.at(-1).path, '/v1/threads/t-abc/cards/m1%3A0/report')
    assert.equal((await repPost.json()).echo.action, 'send')
  } finally {
    await new Promise((resolve) => server.close(resolve))
  }
})

test('card surface keeps color-scheme in lockstep across all iframe layers and one calm surface', () => {
  const n = cardFrameNonce()
  const hostHtml = renderCardHost(n)
  const frameHtml = renderCardFrame(n)
  const cssPath = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../public/style.css')
  const styleCss = fs.readFileSync(cssPath, 'utf8')

  // Outer iframe in main document follows :root[data-theme], not OS prefers-color-scheme.
  assert.match(styleCss, /\.thread-card-frame\s*\{[^}]*color-scheme:\s*light/)
  assert.match(styleCss, /:root\[data-theme="dark"\]\s+\.thread-card-frame\s*\{[^}]*color-scheme:\s*dark/)
  // Shell owns the single rounded surface with edge-to-edge clipping; padding lives in #stage.
  assert.match(styleCss, /\.thread-card\s*\{[^}]*background:\s*var\(--paper-raised\)[^}]*padding:\s*0[^}]*overflow:\s*hidden/)
  assert.match(CARD_BASE_CSS, /#stage\s*\{\s*padding:\s*14px 14px 12px;/)
  assert.match(CARD_BASE_CSS, /html\[data-flush-top="1"\]\s+#stage\s*\{\s*padding-top:\s*4px;/)
  // Folded "open again" aside uses the same calm surface, border, and corner radius.
  assert.match(styleCss, /\.thread-card-aside\s*\{[^}]*background:\s*var\(--paper-raised\)[^}]*border:\s*1px solid var\(--paper-rule\)[^}]*border-radius:\s*16px/)

  // Both sandbox layers sync color-scheme on boot (via #m=) and on relayed theme/render updates.
  assert.ok(hostHtml.includes("params.get('m') === 'dark'"))
  assert.ok(hostHtml.includes('document.documentElement.style.colorScheme = m'))
  assert.ok(hostHtml.includes('child.style.colorScheme = m'))
  assert.ok(hostHtml.includes("'/card-frame.html#c=' + encodeURIComponent(id) + '&m=' + initMode"))
  assert.ok(hostHtml.includes("data.type === 'theme' || data.type === 'render'"))
  assert.ok(frameHtml.includes("const initMode = params.get('m') === 'dark' ? 'dark' : 'light'"))
  assert.ok(frameHtml.includes('document.documentElement.style.colorScheme = initMode'))
  assert.ok(frameHtml.includes("document.documentElement.dataset.flushTop = opts.flushTop ? '1' : '0'"))
})

test('createPendingCards clears resolved cards optimistically and queues reload while loading', async () => {
  const { createPendingCards } = await import('../public/reply-cards.js')
  let loadCalls = 0
  let resolveFirstLoad
  let currentList = [{ id: 'pc-1', source: 'plugin', plugin: 'google', status: 'pending', title: 'Approve' }]
  const pc = createPendingCards({
    api: async () => {
      loadCalls += 1
      if (loadCalls === 1) {
        return await new Promise((resolve) => { resolveFirstLoad = () => resolve({ cards: currentList }) })
      }
      return { cards: currentList }
    },
  })
  // Seed initial state and start an in-flight load
  pc.st.list = [...currentList]
  const first = pc.load({ quiet: true })
  assert.equal(pc.st.loading, true)
  // card.updated arrives while load() is in flight: removes optimistically AND queues a follow-up reload
  currentList = []
  pc.applyEvent({ type: 'card.updated', card: { id: 'pc-1', status: 'answered' } })
  assert.equal(pc.count(), 0)
  // Finish first load (which still had stale card from before resolve)
  resolveFirstLoad()
  await first
  // Wait for queued follow-up reload to clear the stale result
  await new Promise((r) => setTimeout(r, 150))
  assert.ok(loadCalls >= 2)
  assert.equal(pc.count(), 0)
})
