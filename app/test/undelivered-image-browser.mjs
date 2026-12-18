// Real Chromium journey for undelivered image thumbnails on owner messages:
//   1. Two photos sent (shore.png + bird.png): live SSE `attachment.undelivered`
//      marks only bird.png ("Didn't reach Sprout" / "Damaged file") while the
//      agent replies normally with zero failure mark; good photo still opens
//      full-size lightbox, marked photo does not; mark survives full reload.
//   2. Multi-agent thread with an undecodable 300-byte stub (browser <img>
//      onerror -> clean framed no-preview box without overlapping "Image no
//      longer available") and a text-only model refusal ("This model reads text
//      only"), naming only the agent that missed the picture.
//   3. Verified at phone (390x844) and desktop (1440x900), light and dark.
//
// Run (from app/):
//   LOAM_CHROME=/path/to/chrome-headless-shell node test/undelivered-image-browser.mjs
// Optional:
//   UNDELIVERED_EVIDENCE=<dir>   save PNG screenshots (phone 390 & desktop 1440, light & dark)
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { deflateSync } from 'node:zlib'
import { oneProductFixture } from './one-product-fixture.mjs'

const CHROME = process.env.LOAM_CHROME || process.env.APP_PREVIEW_CHROME || '/usr/bin/chromium-headless-shell'
const OUT = process.env.UNDELIVERED_EVIDENCE || ''
if (OUT) mkdirSync(OUT, { recursive: true })

// Minimal valid RGB PNG generator (zero external dependencies) for crisp synthetic photos.
const CRC_TABLE = (() => {
  const t = new Uint32Array(256)
  for (let i = 0; i < 256; i++) {
    let c = i
    for (let k = 0; k < 8; k++) c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1)
    t[i] = c >>> 0
  }
  return t
})()
function crc32(buf) {
  let c = 0xffffffff
  for (let i = 0; i < buf.length; i++) c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8)
  return (c ^ 0xffffffff) >>> 0
}
function pngChunk(type, data) {
  const len = Buffer.alloc(4)
  len.writeUInt32BE(data.length, 0)
  const head = Buffer.concat([Buffer.from(type, 'ascii'), data])
  const crc = Buffer.alloc(4)
  crc.writeUInt32BE(crc32(head), 0)
  return Buffer.concat([len, head, crc])
}
function makePng(w, h, pixelFn) {
  const raw = Buffer.alloc((w * 3 + 1) * h)
  for (let y = 0; y < h; y++) {
    const row = y * (w * 3 + 1)
    raw[row] = 0
    for (let x = 0; x < w; x++) {
      const [r, g, b] = pixelFn(x, y, w, h)
      const o = row + 1 + x * 3
      raw[o] = r; raw[o + 1] = g; raw[o + 2] = b
    }
  }
  const ihdr = Buffer.alloc(13)
  ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4)
  ihdr[8] = 8; ihdr[9] = 2 // 8-bit RGB
  return Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
    pngChunk('IHDR', ihdr),
    pngChunk('IDAT', deflateSync(raw)),
    pngChunk('IEND', Buffer.alloc(0)),
  ])
}

// Synthetic 4:3 cove scene (sky, sun, water, sand) and hillside scene.
const SHORE_PNG = makePng(240, 180, (x, y, w, h) => {
  const dx = x - w * 0.78, dy = y - h * 0.24
  if (dx * dx + dy * dy < 18 * 18) return [241, 213, 138]
  const wave = Math.sin(x * 0.04) * 6
  if (y > h * 0.78 + wave * 0.5) return [230, 220, 195]
  if (y > h * 0.60 + wave) return [77, 133, 119]
  return [201, 219, 230]
})
const BIRD_PNG = makePng(240, 180, (x, y, w, h) => {
  const ridge = h * 0.56 - Math.abs(x - w * 0.35) * 0.35 + Math.sin(x * 0.05) * 8
  if (y > ridge) return [125, 143, 90]
  return [217, 226, 210]
})
const STUB_BYTES = Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), Buffer.alloc(292)])

const json = (res, body, status = 200) => {
  res.writeHead(status, { 'content-type': 'application/json', 'cache-control': 'no-store' })
  res.end(JSON.stringify(body))
}

async function launchCdp({ width, height, theme }) {
  const dir = mkdtempSync(path.join(tmpdir(), 'loam-unsent-cdp-'))
  const proc = spawn(
    CHROME,
    [
      '--headless', '--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage',
      '--hide-scrollbars', '--remote-debugging-port=0',
      `--user-data-dir=${path.join(dir, 'profile')}`,
      `--window-size=${width},${height}`, 'about:blank',
    ],
    { stdio: 'ignore', detached: true },
  )
  const exited = new Promise((resolve) => proc.once('exit', resolve))
  const port = await new Promise((resolve, reject) => {
    const start = Date.now()
    const poll = () => {
      const f = path.join(dir, 'profile', 'DevToolsActivePort')
      if (existsSync(f)) {
        const p = Number(readFileSync(f, 'utf8').split(/\r?\n/)[0])
        if (p) return resolve(p)
      }
      if (Date.now() - start > 10000) return reject(new Error('Chromium DevTools port timeout'))
      setTimeout(poll, 30)
    }
    poll()
  })
  const targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json()
  const pageTarget = targets.find((t) => t.type === 'page')
  const ws = new WebSocket(pageTarget.webSocketDebuggerUrl)
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej })
  let seq = 0
  const pending = new Map()
  const errors = []
  ws.onmessage = ({ data }) => {
    const payload = JSON.parse(data)
    if (payload.method === 'Runtime.exceptionThrown') {
      errors.push(payload.params?.exceptionDetails?.exception?.description || payload.params?.exceptionDetails?.text || 'pageerror')
    }
    if (payload.id && pending.has(payload.id)) {
      const { resolve, reject } = pending.get(payload.id)
      pending.delete(payload.id)
      if (payload.error) reject(new Error(payload.error.message))
      else resolve(payload.result)
    }
  }
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq
    pending.set(id, { resolve, reject })
    ws.send(JSON.stringify({ id, method, params }))
  })
  await send('Page.enable')
  await send('Runtime.enable')
  await send('Emulation.setDeviceMetricsOverride', {
    width, height, deviceScaleFactor: 2, mobile: width <= 480,
  })
  await send('Emulation.setEmulatedMedia', {
    features: [
      { name: 'prefers-color-scheme', value: theme },
      { name: 'prefers-reduced-motion', value: 'reduce' },
    ],
  })
  const evalJs = async (expression) => {
    const r = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text)
    return r.result?.value
  }
  const waitFor = async (expression, ms = 10000) => {
    const start = Date.now()
    while (Date.now() - start < ms) {
      if (await evalJs(expression)) return
      await new Promise((r) => setTimeout(r, 40))
    }
    throw new Error(`Timeout waiting for: ${expression}`)
  }
  const settle = () => evalJs(`new Promise(r => document.fonts.ready.then(() => requestAnimationFrame(() => requestAnimationFrame(r))))`)
  const shot = async (name) => {
    await settle()
    const overflow = await evalJs(`document.documentElement.scrollWidth > innerWidth`)
    assert.equal(overflow, false, `${name} (${width}px ${theme}): no horizontal overflow`)
    if (OUT) {
      const { data } = await send('Page.captureScreenshot', { format: 'png' })
      writeFileSync(path.join(OUT, `${name}-${width}-${theme}.png`), Buffer.from(data, 'base64'))
    }
  }
  const close = async () => {
    try {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ id: ++seq, method: 'Browser.close', params: {} }))
      }
    } catch {}
    try { ws.close() } catch {}
    const killGroup = (sig) => {
      try { process.kill(-proc.pid, sig) } catch { try { proc.kill(sig) } catch {} }
    }
    killGroup('SIGTERM')
    await Promise.race([exited, new Promise((r) => setTimeout(r, 1500))])
    killGroup('SIGKILL')
    rmSync(dir, { recursive: true, force: true })
  }
  return { send, evalJs, waitFor, settle, shot, errors, close }
}

const SHORE_REL = '98_ATTACHMENTS/loam-ui/2026-12-17/shore.png'
const BIRD_REL = '98_ATTACHMENTS/loam-ui/2026-12-17/bird.png'
const STUB_REL = '98_ATTACHMENTS/loam-ui/2026-12-17/stub.png'
const CHART_REL = '98_ATTACHMENTS/loam-ui/2026-12-17/chart.png'
const SHORE_ABS = `/vault/${SHORE_REL}`
const BIRD_ABS = `/vault/${BIRD_REL}`
const STUB_ABS = `/vault/${STUB_REL}`
const CHART_ABS = `/vault/${CHART_REL}`

const env = await oneProductFixture()
const at = (minute) => new Date(Date.UTC(2026, 11, 17, 19, minute)).toISOString()

let liveMarked = false
let replyPosted = false
const streams = new Map()

const t1 = {
  id: 't-img00001',
  title: 'Coast trail photos',
  default: 'sprout',
  members: [{ persona: 'sprout', engine: 'opencode', model: 'fireworks-ai/accounts/fireworks/models/vlm', busy: false }],
  last: { author: 'sprout', text: 'Only the shore photo came through on my side.', at: at(2) },
  unread: 0, pinned: false, archived: false, created: at(0),
}
const t2 = {
  id: 't-img00002',
  title: 'Stub and text-only checks',
  default: 'sprout',
  members: [
    { persona: 'sprout', engine: 'opencode', model: 'fireworks-ai/accounts/fireworks/models/text-only', busy: false },
    { persona: 'quill', engine: 'claude-code', model: null, busy: false },
  ],
  last: { author: 'quill', text: 'I can see the chart clearly.', at: at(5) },
  unread: 0, pinned: false, archived: false, created: at(3),
}
const t3 = {
  id: 't-img00003',
  title: 'Unsupported image check',
  default: 'sprout',
  members: [{ persona: 'sprout', engine: 'opencode', model: 'fireworks-ai/accounts/fireworks/models/vlm', busy: false }],
  last: { author: 'sprout', text: 'That image format can’t be sent to me yet. Could you share it as a PNG or JPEG?', at: at(7) },
  unread: 0, pinned: false, archived: false, created: at(6),
}

const t1Messages = () => {
  const msgs = [{
    id: 'm1',
    author: 'you',
    at: at(1),
    kind: 'message',
    text: 'What kind of bird is this, and where was I standing?',
    did: [],
    attachments: [
      { path: SHORE_ABS, name: 'shore.png', size: SHORE_PNG.length, type: 'image/png' },
      {
        path: BIRD_ABS, name: 'bird.png', size: BIRD_PNG.length, type: 'image/png',
        ...(liveMarked ? { undelivered: [{ persona: 'sprout', reason: 'damaged', at: at(2) }] } : {}),
      },
    ],
  }]
  if (replyPosted) {
    msgs.push({
      id: 'm2',
      author: 'sprout',
      at: at(2),
      kind: 'message',
      engine: 'opencode',
      text: 'Only the shore photo came through on my side. That one looks like the cove below Black Mountain. Could you send the bird again?',
      did: [],
    })
  }
  return msgs
}

const t2Messages = () => [
  {
    id: 'm1',
    author: 'you',
    at: at(4),
    kind: 'message',
    text: 'Here is a truncated stub.',
    did: [],
    attachments: [
      {
        path: STUB_ABS, name: 'stub.png', size: STUB_BYTES.length, type: 'image/png',
        undelivered: [{ persona: 'sprout', reason: 'damaged', at: at(4) }],
      },
    ],
  },
  {
    id: 'm2',
    author: 'you',
    at: at(5),
    kind: 'message',
    text: '@sprout @quill can you check this chart?',
    did: [],
    attachments: [
      {
        path: CHART_ABS, name: 'chart.png', size: SHORE_PNG.length, type: 'image/png',
        undelivered: [{ persona: 'sprout', reason: 'text_only', at: at(5) }],
      },
    ],
  },
  {
    id: 'm3',
    author: 'quill',
    at: at(5),
    kind: 'message',
    engine: 'claude-code',
    text: 'I can see the chart clearly.',
    did: [],
  },
]

const t3Messages = () => [
  {
    id: 'm1',
    author: 'you',
    at: at(6),
    kind: 'message',
    text: 'Can you read the label on this photo?',
    did: [],
    attachments: [
      {
        path: BIRD_ABS, name: 'ridge.heic', size: BIRD_PNG.length, type: 'image/heic',
        undelivered: [{ persona: 'sprout', reason: 'unsupported', at: at(6) }],
      },
    ],
  },
  {
    id: 'm2',
    author: 'sprout',
    at: at(7),
    kind: 'message',
    engine: 'opencode',
    text: 'That image format can’t be sent to me yet. Could you share it as a PNG or JPEG?',
    did: [],
  },
]

const origThreadsList = env.routes['GET /v1/threads']
env.routes['GET /v1/threads'] = async (req, res, url) => {
  const orig = await env.f.api('GET', '/threads' + url.search)
  json(res, { threads: [t1, t2, t3, ...orig.threads], agents: orig.agents })
}
env.routes['GET /v1/threads/t-img00001'] = (req, res) => json(res, {
  thread: t1, messages: t1Messages(), has_more: false, turn: null, turns: [], marks: [], pending_permissions: [],
})
env.routes['PATCH /v1/threads/t-img00001'] = (req, res) => json(res, t1)
env.routes['GET /v1/threads/t-img00002'] = (req, res) => json(res, {
  thread: t2, messages: t2Messages(), has_more: false, turn: null, turns: [], marks: [], pending_permissions: [],
})
env.routes['PATCH /v1/threads/t-img00002'] = (req, res) => json(res, t2)
env.routes['GET /v1/threads/t-img00003'] = (req, res) => json(res, {
  thread: t3, messages: t3Messages(), has_more: false, turn: null, turns: [], marks: [], pending_permissions: [],
})
env.routes['PATCH /v1/threads/t-img00003'] = (req, res) => json(res, t3)
for (const tid of ['t-img00001', 't-img00002', 't-img00003']) {
  env.routes[`GET /v1/threads/${tid}/events`] = (req, res) => {
    res.writeHead(200, { 'content-type': 'text/event-stream' })
    const threadObj = tid === 't-img00001' ? t1 : tid === 't-img00002' ? t2 : t3
    const snap = {
      type: 'thread.snapshot',
      thread: tid,
      turn: null,
      turns: [],
      marks: [],
      pending: [],
      members: threadObj.members,
      undelivered: tid === 't-img00001'
        ? (liveMarked ? { m1: { [BIRD_ABS]: [{ persona: 'sprout', reason: 'damaged', at: at(2) }] } } : {})
        : tid === 't-img00002'
          ? {
              m1: { [STUB_ABS]: [{ persona: 'sprout', reason: 'damaged', at: at(4) }] },
              m2: { [CHART_ABS]: [{ persona: 'sprout', reason: 'text_only', at: at(5) }] },
            }
          : {
              m1: { [BIRD_ABS]: [{ persona: 'sprout', reason: 'unsupported', at: at(6) }] },
            },
    }
    res.write(`: open ping=15000\n\ndata: ${JSON.stringify(snap)}\n\n`)
    if (!streams.has(tid)) streams.set(tid, new Set())
    streams.get(tid).add(res)
    res.on('close', () => streams.get(tid)?.delete(res))
  }
}
env.routes['GET /v1/files/download'] = (req, res, url) => {
  const p = url.searchParams.get('path') || ''
  if (p === SHORE_REL || p === CHART_REL) {
    res.writeHead(200, { 'content-type': 'image/png', 'content-length': SHORE_PNG.length })
    return res.end(SHORE_PNG)
  }
  if (p === BIRD_REL) {
    res.writeHead(200, { 'content-type': 'image/png', 'content-length': BIRD_PNG.length })
    return res.end(BIRD_PNG)
  }
  if (p === STUB_REL) {
    res.writeHead(200, { 'content-type': 'image/png', 'content-length': STUB_BYTES.length })
    return res.end(STUB_BYTES)
  }
  res.writeHead(404); res.end('not found')
}

const pushSse = (tid, event) => {
  for (const s of streams.get(tid) ?? []) s.write(`data: ${JSON.stringify(event)}\n\n`)
}
const waitStream = async (tid, ms = 8000) => {
  const start = Date.now()
  while (Date.now() - start < ms) {
    if ((streams.get(tid)?.size ?? 0) > 0) return
    await new Promise((r) => setTimeout(r, 30))
  }
  throw new Error(`Timeout waiting for SSE stream on ${tid}`)
}

try {
  // 1. Live SSE update + lightbox behavior + reload persistence (desktop light).
  {
    const cdp = await launchCdp({ width: 1440, height: 900, theme: 'light' })
    try {
      await cdp.send('Page.navigate', { url: `${env.url}/threads/t-img00001` })
      await cdp.waitFor(`document.querySelectorAll('.message-image').length === 2`)
      await cdp.waitFor(`[...document.querySelectorAll('.message-image img')].every(i => i.complete && i.naturalWidth > 0)`)
      await waitStream('t-img00001')
      assert.equal(await cdp.evalJs(`document.querySelectorAll('.message-image.tt-unsent').length`), 0,
        'before omission event, neither photo is marked')

      // Broker emits live attachment.undelivered + normal reply.
      liveMarked = true
      replyPosted = true
      pushSse('t-img00001', {
        type: 'attachment.undelivered',
        thread: 't-img00001',
        message_id: 'm1',
        path: BIRD_ABS,
        persona: 'sprout',
        reason: 'damaged',
        at: at(2),
      })
      pushSse('t-img00001', {
        type: 'message.done',
        thread: 't-img00001',
        message: t1Messages()[1],
      })

      await cdp.waitFor(`document.querySelectorAll('.message-image.tt-unsent').length === 1`)
      await cdp.waitFor(`document.body.innerText.includes('Only the shore photo came through')`)
      await cdp.settle()

      const liveCheck = await cdp.evalJs(`(() => {
        const tiles = [...document.querySelectorAll('.message-image')]
        const good = tiles[0], bad = tiles[1]
        const badImg = bad.querySelector('img')
        const mark = bad.querySelector('.tt-unsent-mark')
        const cap = bad.querySelector('.message-image-name')
        const gr = good.getBoundingClientRect(), br = bad.getBoundingClientRect(), mr = mark.getBoundingClientRect()
        return {
          count: tiles.length,
          goodHasHref: good.hasAttribute('href'),
          goodUnsent: good.classList.contains('tt-unsent'),
          goodCaption: good.querySelector('.message-image-name')?.textContent,
          badHasHref: bad.hasAttribute('href'),
          badUnsent: bad.classList.contains('tt-unsent'),
          badCursor: getComputedStyle(bad).cursor,
          badImgFilter: getComputedStyle(badImg).filter,
          badImgOpacity: getComputedStyle(badImg).opacity,
          markText: mark?.textContent,
          captionText: cap?.textContent,
          hasMissingOverlay: Boolean(bad.querySelector('.reply-image-missing')),
          failureMarks: document.querySelectorAll('.tt-system-failed, .tt-end').length,
          goodSize: [Math.round(gr.width), Math.round(gr.height)],
          badSize: [Math.round(br.width), Math.round(br.height)],
          markInsideBad: mr.left >= br.left - 1 && mr.right <= br.right + 1 && mr.top >= br.top - 1 && mr.bottom <= br.bottom + 1,
        }
      })()`)
      assert.equal(liveCheck.count, 2)
      assert.equal(liveCheck.goodHasHref, true)
      assert.equal(liveCheck.goodUnsent, false)
      assert.equal(liveCheck.goodCaption, 'shore.png')
      assert.equal(liveCheck.badHasHref, false)
      assert.equal(liveCheck.badUnsent, true)
      assert.equal(liveCheck.badCursor, 'default')
      assert.match(liveCheck.badImgFilter, /grayscale/)
      assert.equal(Number(liveCheck.badImgOpacity).toFixed(1), '0.3')
      assert.equal(liveCheck.markText, 'Didn’t reach Sprout')
      assert.equal(liveCheck.captionText, 'Damaged file')
      assert.equal(liveCheck.hasMissingOverlay, false)
      assert.equal(liveCheck.failureMarks, 0, 'normal reply carries no failure mark')
      assert.ok(liveCheck.goodSize[0] > 80 && liveCheck.goodSize[1] > 60)
      assert.ok(liveCheck.badSize[0] > 80 && liveCheck.badSize[1] > 60)
      assert.equal(liveCheck.markInsideBad, true, 'overlay stays inside thumbnail bounds')

      // Clicking the bad tile does NOT open the lightbox; clicking the good tile DOES.
      await cdp.evalJs(`document.querySelectorAll('.message-image')[1].click()`)
      await cdp.settle()
      assert.equal(await cdp.evalJs(`document.querySelectorAll('.image-view').length`), 0,
        'tapping unsent thumbnail does not open lightbox')
      await cdp.evalJs(`document.querySelectorAll('.message-image')[0].click()`)
      await cdp.waitFor(`document.querySelectorAll('.image-view').length === 1`)
      await cdp.evalJs(`document.querySelector('.image-view-close')?.click() || window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))`)
      await cdp.waitFor(`document.querySelectorAll('.image-view').length === 0`)

      // Full page reload: undelivered mark survives from GET /v1/threads/t-img00001!
      await cdp.evalJs(`window.__beforeReload = 1`)
      await cdp.send('Page.reload', { ignoreCache: true })
      await cdp.waitFor(`window.__beforeReload === undefined && document.querySelectorAll('.message-image.tt-unsent').length === 1`)
      await cdp.waitFor(`[...document.querySelectorAll('.message-image img')].every(i => i.complete && i.naturalWidth > 0)`)
      await cdp.settle()
      const afterReload = await cdp.evalJs(`({
        mark: document.querySelector('.message-image.tt-unsent .tt-unsent-mark')?.textContent,
        caption: document.querySelector('.message-image.tt-unsent .message-image-name')?.textContent,
        good: document.querySelector('.message-image:not(.tt-unsent) .message-image-name')?.textContent,
      })`)
      assert.deepEqual(afterReload, { mark: 'Didn’t reach Sprout', caption: 'Damaged file', good: 'shore.png' })
      await cdp.shot('two-images-one-marked')
      assert.deepEqual(cdp.errors, [], 'desktop light: zero page errors')
    } finally {
      await cdp.close()
    }
  }

  // 2. Remaining 3 viewport/theme matrices for screenshots + layout checks:
  //    desktop 1440 dark, phone 390 light, phone 390 dark.
  for (const cfg of [
    { width: 1440, height: 900, theme: 'dark' },
    { width: 390, height: 844, theme: 'light' },
    { width: 390, height: 844, theme: 'dark' },
  ]) {
    const cdp = await launchCdp(cfg)
    try {
      await cdp.send('Page.navigate', { url: `${env.url}/threads/t-img00001` })
      await cdp.waitFor(`document.querySelectorAll('.message-image.tt-unsent').length === 1`)
      await cdp.waitFor(`[...document.querySelectorAll('.message-image img')].every(i => i.complete && i.naturalWidth > 0)`)
      await cdp.settle()
      const checkRect = await cdp.evalJs(`(() => {
        const bad = document.querySelector('.message-image.tt-unsent')
        const br = bad.getBoundingClientRect()
        const mr = bad.querySelector('.tt-unsent-mark').getBoundingClientRect()
        return {
          theme: document.documentElement.dataset.theme,
          mark: bad.querySelector('.tt-unsent-mark')?.textContent,
          caption: bad.querySelector('.message-image-name')?.textContent,
          badW: Math.round(br.width),
          badH: Math.round(br.height),
          inside: mr.left >= br.left - 1 && mr.right <= br.right + 1 && mr.top >= br.top - 1 && mr.bottom <= br.bottom + 1,
        }
      })()`)
      assert.equal(checkRect.theme, cfg.theme)
      assert.equal(checkRect.mark, 'Didn’t reach Sprout')
      assert.equal(checkRect.caption, 'Damaged file')
      assert.ok(checkRect.badW > 80 && checkRect.badH > 60)
      assert.equal(checkRect.inside, true)
      await cdp.shot('two-images-one-marked')
      assert.deepEqual(cdp.errors, [], `${cfg.width} ${cfg.theme}: zero page errors`)
    } finally {
      await cdp.close()
    }
  }

  // 3. Undecodable 300-byte stub (onerror -> no-preview) + text-only multi-agent check on phone 390.
  {
    const cdp = await launchCdp({ width: 390, height: 844, theme: 'light' })
    try {
      await cdp.send('Page.navigate', { url: `${env.url}/threads/t-img00002` })
      await cdp.waitFor(`document.querySelectorAll('.message-image.tt-unsent').length === 2`)
      await cdp.waitFor(`document.querySelector('.message-image.tt-unsent.no-preview') !== null`)
      await cdp.settle()
      const multiCheck = await cdp.evalJs(`(() => {
        const tiles = [...document.querySelectorAll('.message-image.tt-unsent')]
        const stub = tiles[0], chart = tiles[1]
        const sr = stub.querySelector('.tt-unsent-mark').getBoundingClientRect()
        const cap = chart.querySelector('.message-image-name')
        const ci = chart.querySelector('img').getBoundingClientRect()
        const cm = chart.querySelector('.tt-unsent-mark').getBoundingClientRect()
        return {
          stubNoPreview: stub.classList.contains('no-preview'),
          stubMissingOverlays: stub.querySelectorAll('.reply-image-missing').length,
          stubMark: stub.querySelector('.tt-unsent-mark')?.textContent,
          stubCaption: stub.querySelector('.message-image-name')?.textContent,
          stubBoxH: Math.round(sr.height),
          chartMark: chart.querySelector('.tt-unsent-mark')?.textContent,
          chartCaption: cap?.textContent,
          chartCaptionWraps: getComputedStyle(cap).whiteSpace === 'normal',
          chartCaptionOverflow: cap.scrollWidth > cap.clientWidth + 1,
          chartCenterDelta: Math.abs((ci.left + ci.width / 2) - (cm.left + cm.width / 2)),
        }
      })()`)
      assert.equal(multiCheck.stubNoPreview, true, 'undecodable 300B stub switches cleanly to no-preview')
      assert.equal(multiCheck.stubMissingOverlays, 0, 'no overlapping Image no longer available overlay')
      assert.equal(multiCheck.stubMark, 'Didn’t reach Sprout')
      assert.equal(multiCheck.stubCaption, 'Damaged file')
      assert.ok(multiCheck.stubBoxH >= 78, `stub frame keeps readable height (got ${multiCheck.stubBoxH}px)`)
      assert.equal(multiCheck.chartMark, 'Didn’t reach Sprout', 'multi-agent chat names only Sprout')
      assert.equal(multiCheck.chartCaption, 'This model reads text only')
      assert.equal(multiCheck.chartCaptionWraps, true)
      assert.equal(multiCheck.chartCaptionOverflow, false, 'text-only caption does not clip on 390px phone')
      assert.ok(multiCheck.chartCenterDelta <= 2, `single unsent overlay centers over image (delta=${multiCheck.chartCenterDelta})`)
      await cdp.shot('stub-and-text-only')
      assert.deepEqual(cdp.errors, [], 'stub/text-only phone: zero page errors')
    } finally {
      await cdp.close()
    }
  }

  // 4. Unsupported image caption on a real thumbnail (phone 390 light).
  {
    const cdp = await launchCdp({ width: 390, height: 844, theme: 'light' })
    try {
      await cdp.send('Page.navigate', { url: `${env.url}/threads/t-img00003` })
      await cdp.waitFor(`document.querySelectorAll('.message-image.tt-unsent').length === 1`)
      await cdp.waitFor(`[...document.querySelectorAll('.message-image img')].every(i => i.complete && i.naturalWidth > 0)`)
      await cdp.settle()
      const unsupCheck = await cdp.evalJs(`(() => {
        const tile = document.querySelector('.message-image.tt-unsent')
        const img = tile.querySelector('img')
        const mark = tile.querySelector('.tt-unsent-mark')
        const cap = tile.querySelector('.message-image-name')
        const tr = tile.getBoundingClientRect()
        const ir = img.getBoundingClientRect()
        const mr = mark.getBoundingClientRect()
        return {
          markText: mark?.textContent,
          captionText: cap?.textContent,
          imgFilter: getComputedStyle(img).filter,
          imgOpacity: getComputedStyle(img).opacity,
          captionWraps: getComputedStyle(cap).whiteSpace === 'normal',
          captionOverflow: cap.scrollWidth > cap.clientWidth + 1,
          inside: mr.left >= tr.left - 1 && mr.right <= tr.right + 1 && mr.top >= tr.top - 1 && mr.bottom <= tr.bottom + 1,
          centerDelta: Math.abs((ir.left + ir.width / 2) - (mr.left + mr.width / 2)),
          failureMarks: document.querySelectorAll('.tt-system-failed, .tt-end').length,
        }
      })()`)
      assert.equal(unsupCheck.markText, 'Didn’t reach Sprout')
      assert.equal(unsupCheck.captionText, 'This kind of image can’t be sent yet')
      assert.match(unsupCheck.imgFilter, /grayscale/)
      assert.equal(Number(unsupCheck.imgOpacity).toFixed(1), '0.3')
      assert.equal(unsupCheck.captionWraps, true)
      assert.equal(unsupCheck.captionOverflow, false, 'unsupported caption wraps cleanly on 390px phone')
      assert.equal(unsupCheck.inside, true)
      assert.ok(unsupCheck.centerDelta <= 2, `overlay centers over thumbnail (delta=${unsupCheck.centerDelta})`)
      assert.equal(unsupCheck.failureMarks, 0)
      await cdp.shot('unsupported-image')
      assert.deepEqual(cdp.errors, [], 'unsupported image phone light: zero page errors')
    } finally {
      await cdp.close()
    }
  }

  console.log('undelivered-image-browser: all checks passed')
} finally {
  await env.close()
}
process.exit(0)
