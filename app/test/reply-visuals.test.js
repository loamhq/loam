// Inline visuals in agent replies:
// - fence parsing & ordinary ```html / ```svg code blocks untouched
// - unfinished visual block while streaming shows a calm placeholder, never raw markup
// - fallback on non-drawing surfaces: classic Markdown view in Files, strip()
//   (Activity & thread search), quoteLine(), Sharing standalone Markdown, Read aloud
// - /visual-frame.html HTTP sandbox + CSP nonce headers
// - Save to Files standalone HTML generation and vault path collision handling
import test from 'node:test'
import assert from 'node:assert/strict'
import { installDom } from './fakedom.js'
import { createApp } from '../src/server.js'

installDom()
globalThis.Node ??= Object.getPrototypeOf(document.createElement('div').constructor)
const { markdown, strip } = await import('../public/markdown.js')
const { replyVisuals, saveVisualToFiles, broadcastVisualTheme } = await import('../public/reply-visuals.js')
const { quoteLine } = await import('../public/thread-replies.js')
import {
  isVisualLang,
  visualTitle,
  visualFallbackLine,
  stripVisualBlocks,
  holdPartialVisualFence,
  buildStandaloneVisualHtml,
  parseSvgViewBoxWidth,
  VISUAL_BASE_CSS,
  VISUAL_TOKENS,
} from '../public/visual-doc.js'
const { renderMarkdown: renderSharedMarkdown } = await import('../../plugins/sharing/page/markdown.js')
const { speakable, speakableBlocks } = await import('../../plugins/_listed/read-aloud/page/speakable.js')

const real = (node) => node?.__keep ?? node
const deep = (nodes) => {
  const out = []
  const walk = (n) => {
    n = real(n)
    if (!n) return
    out.push(n)
    for (const c of n.childNodes ?? []) walk(c)
  }
  ;[].concat(nodes).forEach(walk)
  return out
}

const SAMPLE_TABLE = [
  '```visual Espresso grinders',
  '<table><thead><tr><th>Model</th><th>Price</th></tr></thead>',
  '<tbody><tr><td>Ode Gen 2</td><td>$345</td></tr></tbody></table>',
  '```',
].join('\n')

const SAMPLE_SVG = [
  '```visual',
  '<figure><svg viewBox="0 0 240 80"><rect x="10" y="10" width="120" height="20"><title>July: $72</title></rect></svg><figcaption>Monthly spend</figcaption></figure>',
  '```',
].join('\n')

test('inline visual draws between paragraphs, several per reply, while ordinary html/svg fences stay code blocks', () => {
  const text = [
    'Before the comparison.',
    '',
    SAMPLE_TABLE,
    '',
    'And the chart:',
    '',
    SAMPLE_SVG,
    '',
    '```html',
    '<div class="example">ordinary code</div>',
    '```',
    '',
    '```svg',
    '<svg><circle r="5"/></svg>',
    '```',
  ].join('\n')

  const rv = replyVisuals({ id: 'm1' }, 't1:m1', { streaming: false })
  const nodes = markdown(text, { visuals: rv.visuals })
  const topTags = nodes.map((n) => `${real(n).tag}.${real(n).getAttribute('class') ?? ''}`)
  assert.deepEqual(topTags, [
    'p.',
    'div.reply-visual',
    'p.',
    'div.reply-visual',
    'pre.',
    'pre.',
  ])

  const frames = deep(nodes).filter((n) => n.tag === 'iframe')
  assert.equal(frames.length, 2)
  assert.equal(frames[0].getAttribute('sandbox'), 'allow-scripts')
  assert.equal(frames[0].getAttribute('referrerpolicy'), 'no-referrer')
  assert.match(frames[0].getAttribute('src'), /^\/visual-frame\.html#v=/)
  assert.equal(frames[0].getAttribute('title'), 'Espresso grinders')
  assert.equal(frames[1].getAttribute('title'), 'Monthly spend')

  // Ordinary html and svg code blocks still draw as <pre><code>.
  const codeBlocks = nodes.filter((n) => real(n).tag === 'pre')
  assert.equal(codeBlocks.length, 2)
  assert.match(codeBlocks[0].textContent, /<div class="example">ordinary code<\/div>/)
  assert.match(codeBlocks[1].textContent, /<svg><circle r="5"\/><\/svg>/)
})

test('unfinished visual block while streaming shows a calm placeholder and settles cleanly when closed', () => {
  const partialOpener = 'Here is a breakdown.\n\n```vis'
  const streamingRv = replyVisuals({ id: 'draft:iris', streaming: true }, 't1:reply:iris:1', { streaming: true })
  assert.equal(streamingRv.live(partialOpener), 'Here is a breakdown.\n')
  assert.equal(holdPartialVisualFence('Here is code.\n\n```html\n<b>hi</b>'), 'Here is code.\n\n```html\n<b>hi</b>')

  // Unfinished ```visual fence mid-stream: calm placeholder, zero raw HTML/SVG.
  const midStream = 'Opening paragraph.\n\n```visual Grinder comparison\n<table><tr><td>Ode Gen 2</td>'
  const streamingNodes = markdown(streamingRv.live(midStream), { visuals: streamingRv.visuals })
  assert.equal(streamingNodes.length, 2)
  assert.equal(real(streamingNodes[0]).tag, 'p')
  const placeholder = real(streamingNodes[1])
  assert.equal(placeholder.tag, 'div')
  assert.ok((placeholder.getAttribute('class') ?? '').includes('reply-visual-streaming'))
  assert.equal(placeholder.textContent, 'Drawing Grinder comparison…')
  assert.ok(!placeholder.textContent.includes('<table'), 'never leaks raw markup while streaming')
  assert.equal(deep(streamingNodes).filter((n) => n.tag === 'iframe').length, 0)

  // Once the closing fence arrives (still streaming later prose), the live visual mounts and stays kept.
  const closedStreaming = `${midStream}</tr></table>\n\`\`\`\n\nFollow-up sentence`
  const afterClose = markdown(streamingRv.live(closedStreaming), { visuals: streamingRv.visuals })
  const visualNodeStreaming = real(afterClose[1])
  assert.equal(visualNodeStreaming.tag, 'div')
  assert.ok(!(visualNodeStreaming.getAttribute('class') ?? '').includes('reply-visual-streaming'))
  assert.equal(deep(afterClose).filter((n) => n.tag === 'iframe').length, 1)

  // When message completes with the same viewKey, the exact same kept DOM node is reused.
  const settledRv = replyVisuals({ id: 'm9', streaming: false }, 't1:reply:iris:1', { streaming: false })
  const settled = markdown(`${closedStreaming} finished.`, { visuals: settledRv.visuals })
  assert.equal(real(settled[1]), visualNodeStreaming, 'settled reply reuses the live kept visual node without reload')
})

test('non-drawing surfaces fall back cleanly without raw HTML markup', () => {
  const reply = `Here is the comparison.\n\n${SAMPLE_TABLE}\n\nOde Gen 2 wins for filter coffee.`

  // 1. Classic Markdown view in Files (markdown() without visuals option): collapsed <details> fallback.
  const filesNodes = markdown(reply, { vault: true })
  const fallback = deep(filesNodes).find((n) => n.tag === 'details' && (n.getAttribute('class') ?? '').includes('md-visual-fallback'))
  assert.ok(fallback, 'Files classic Markdown view renders a collapsed visual fallback')
  assert.equal(fallback.hasAttribute('open'), false)
  const summary = deep(fallback).find((n) => n.tag === 'summary')
  assert.match(summary.textContent, /Visual · Espresso grinders/)
  assert.match(summary.textContent, /Shown inline in threads/)

  // 2. strip() (Activity previews and thread search): clean text, even when truncated at 200 chars.
  const stripped = strip(reply)
  assert.equal(stripped, 'Here is the comparison. Visual: Espresso grinders Ode Gen 2 wins for filter coffee.')
  assert.ok(!stripped.includes('<table') && !stripped.includes('<thead>'))

  const truncated = `${SAMPLE_TABLE.slice(0, 80)}`
  const strippedTruncated = strip(truncated)
  assert.equal(strippedTruncated, 'Visual: Espresso grinders')
  assert.ok(!strippedTruncated.includes('<table'))

  // 3. quoteLine() when a reply starts with a visual block.
  const visualOnlyQuote = quoteLine({ id: 'm2', author: 'iris', text: SAMPLE_TABLE })
  assert.equal(visualOnlyQuote, 'Visual: Espresso grinders')
  assert.ok(!visualOnlyQuote.includes('<table'))
  const untitledVisualQuote = quoteLine({ id: 'm3', author: 'iris', text: SAMPLE_SVG })
  assert.equal(untitledVisualQuote, 'Visual: Monthly spend')

  // 4. stripVisualBlocks leaves ordinary html/svg fences alone while stripping visual blocks.
  const mixed = `${SAMPLE_TABLE}\n\n\`\`\`html\n<p>keep me</p>\n\`\`\``
  const cleaned = stripVisualBlocks(mixed)
  assert.match(cleaned, /^Visual: Espresso grinders/)
  assert.match(cleaned, /```html\n<p>keep me<\/p>\n```/)

  // 5. Sharing standalone Markdown renderer.
  const sharedRoot = renderSharedMarkdown(reply)
  const sharedDetails = deep(sharedRoot).find((n) => n.tag === 'details' && (n.getAttribute('class') ?? '').includes('sh-md-visual'))
  assert.ok(sharedDetails, 'Sharing standalone Markdown renders a collapsed visual fallback')
  assert.equal(sharedDetails.hasAttribute('open'), false)
  assert.match(deep(sharedDetails).find((n) => n.tag === 'summary').textContent, /Visual · Espresso grinders/)

  // 6. Read aloud speakable().
  assert.equal(speakable(reply), 'Here is the comparison.\n\nA visual, Espresso grinders, skipped.\n\nOde Gen 2 wins for filter coffee.')
  assert.equal(speakable(SAMPLE_SVG), 'A visual, skipped.')
  const descBlock = speakableBlocks(reply).find((b) => b.description?.language === 'visual')
  assert.ok(descBlock, 'Read aloud exposes visual blocks as description candidates')
  assert.equal(descBlock.description.kind, 'diagram')
  assert.ok(!speakable(reply).includes('<table'))
})

test('fence detection and title extraction reject unrelated languages', () => {
  assert.equal(isVisualLang('visual'), true)
  assert.equal(isVisualLang('VISUAL Chart title'), true)
  assert.equal(isVisualLang('html'), false)
  assert.equal(isVisualLang('svg'), false)
  assert.equal(isVisualLang('visualbasic'), false)
  assert.equal(visualTitle('visual', '<h3>Quarterly numbers</h3><p>x</p>'), 'Quarterly numbers')
  assert.equal(visualFallbackLine('visual', '<svg aria-label="Revenue trend"></svg>'), 'Visual: Revenue trend')
  assert.equal(visualFallbackLine('visual', '<div>plain</div>'), 'Visual')
  assert.ok(VISUAL_TOKENS.includes('--paper-ink') && VISUAL_TOKENS.includes('--signal-crema') && VISUAL_TOKENS.includes('--persona-teal'))
})

test('/visual-frame.html serves opaque sandbox CSP with per-request script nonce and no unsafe-inline script', async (t) => {
  const app = createApp({ broker: { json: async () => ({ status: 503, body: '{}' }) } })
  await new Promise((resolve) => app.server.listen(0, '127.0.0.1', resolve))
  t.after(() => app.server.close())
  const base = `http://127.0.0.1:${app.server.address().port}`

  const res1 = await fetch(`${base}/visual-frame.html`)
  const body1 = await res1.text()
  const csp1 = res1.headers.get('content-security-policy') || ''
  assert.equal(res1.status, 200)
  assert.equal(res1.headers.get('referrer-policy'), 'no-referrer')
  assert.equal(res1.headers.get('x-content-type-options'), 'nosniff')
  assert.equal(res1.headers.get('cache-control'), 'no-store')
  assert.match(csp1, /^sandbox allow-scripts;/)
  assert.match(csp1, /default-src 'none'/)
  assert.match(csp1, /connect-src 'none'/)
  assert.match(csp1, /frame-src 'none'/)
  assert.match(csp1, /img-src data:/)
  assert.match(csp1, /font-src data:/)
  assert.match(csp1, /frame-ancestors 'self'/)
  assert.ok(!/script-src[^;]*unsafe-inline/.test(csp1), 'script-src must never allow unsafe-inline')
  const m1 = /script-src 'nonce-([^']+)'/.exec(csp1)
  assert.ok(m1 && m1[1].length >= 16)
  assert.ok(body1.includes(`<script nonce="${m1[1]}">`))

  const res2 = await fetch(`${base}/visual-frame.html`)
  const csp2 = res2.headers.get('content-security-policy') || ''
  const m2 = /script-src 'nonce-([^']+)'/.exec(csp2)
  assert.ok(m2 && m2[1] !== m1[1], 'every response mints a fresh cryptographic nonce')
})

test('Save to Files produces sanitized standalone themed HTML and handles name collisions', async () => {
  const html = '<style>@import url("https://evil.test/x.css"); .a { color: var(--paper-ink); background: url("https://evil.test/bg.png"); }</style><div class="a" onclick="alert(1)">Hello</div><script>fetch("https://evil.test")</script><img src="https://evil.test/p.png">'
  const standalone = buildStandaloneVisualHtml({
    html,
    title: 'Sample visual',
    tokens: { '--paper-ink': '#1c1b19', '--paper-pane': '#f6f3ee', '--signal-crema': '#b4733a' },
    mode: 'light',
  })
  assert.match(standalone, /<!doctype html>/)
  assert.match(standalone, /--paper-ink: #1c1b19;/)
  assert.ok(!standalone.includes('<script'), 'standalone HTML strips scripts')
  assert.ok(!standalone.includes('onclick'), 'standalone HTML strips inline handlers')
  assert.ok(!standalone.includes('evil.test'), 'standalone HTML strips external URLs')

  const calls = []
  const api = async (method, path, body) => {
    calls.push({ method, path, body })
    if (calls.length === 1) throw Object.assign(new Error('exists'), { status: 409 })
    return { root: 'vault', path: body.path }
  }
  const saved = await saveVisualToFiles({
    html: '<p>Saved card</p>',
    title: 'Grinder comparison',
    api,
    now: new Date('2026-11-27T12:00:00'),
  })
  assert.equal(calls.length, 2)
  assert.equal(calls[0].method, 'POST')
  assert.equal(calls[0].path, '/files/file')
  assert.ok(calls[0].body.path.endsWith('Grinder comparison.html'))
  assert.ok(saved.path.endsWith('Grinder comparison 2.html'))
  assert.match(calls[1].body.text, /Saved card/)
})

test('bare table base CSS matches Markdown reply tables and SVG viewBox defaults prevent desktop ballooning', () => {
  // Bare table defaults match `.md table` in style.css (15px body, 12.5px header, 700 bold, hairline row rules).
  assert.match(VISUAL_BASE_CSS, /:where\(table\)\s*\{[^}]*font-size:\s*var\(--type-body,\s*15px\)/)
  assert.match(VISUAL_BASE_CSS, /:where\(thead th\)\s*\{[^}]*font-size:\s*12\.5px/)
  assert.match(VISUAL_BASE_CSS, /:where\(strong,\s*b\)\s*\{\s*font-weight:\s*700;\s*\}/)
  assert.match(VISUAL_BASE_CSS, /:where\(tbody tr \+ tr td\)\s*\{\s*border-top:\s*1px solid var\(--paper-rule\);\s*\}/)
  // SVG defaults cap bare viewBox SVGs to natural viewBox width and apply text
  // defaults on root <svg> so ancestor <g> attributes/styles inherit cleanly.
  assert.match(VISUAL_BASE_CSS, /:where\(svg\[viewBox\]:not\(\[width\]\)\)\s*\{[^}]*width:\s*min\(100%,\s*var\(--loam-vb-w,\s*100%\)\)/)
  assert.match(VISUAL_BASE_CSS, /:where\(svg:not\(svg svg\):not\(\[font-size\]\)\)\s*\{\s*font-size:\s*14px;\s*\}/)
  assert.match(VISUAL_BASE_CSS, /:where\(svg:not\(svg svg\):not\(\[fill\]\)\)\s*\{/)
  assert.doesNotMatch(VISUAL_BASE_CSS, /:where\(svg text\b/, 'base CSS must not set font-size/fill/font-family directly on svg text (would clobber ancestor <g> attributes)')
  assert.match(VISUAL_BASE_CSS, /:where\(svg line\[data-loam-default-stroke\],\s*svg polyline\[data-loam-default-stroke\]\)\s*\{/)

  assert.equal(parseSvgViewBoxWidth('0 0 440 152'), 440)
  assert.equal(parseSvgViewBoxWidth('0,0,520,180'), 520)
  assert.equal(parseSvgViewBoxWidth('0 0 0 100'), 0)
  assert.equal(parseSvgViewBoxWidth('bad'), 0)

  // Standalone HTML annotates bare viewBox SVGs with --loam-vb-w while leaving explicit width="100%" untouched.
  const standalone = buildStandaloneVisualHtml({
    html: '<svg viewBox="0 0 440 152"><rect width="10" height="10"/></svg><svg viewBox="0 0 440 152" width="100%"><rect width="10" height="10"/></svg>',
    title: 'Charts',
  })
  assert.match(standalone, /<svg viewBox="0 0 440 152" style="--loam-vb-w:440px">/)
  assert.match(standalone, /<svg viewBox="0 0 440 152" width="100%">/)
})

test('preset message visuals omit Save to Files and hide the empty toolbar, while ordinary replies keep it', () => {
  const presetRv = replyVisuals({ id: 'm1', preset: true }, 't-hello:m1', { streaming: false })
  const presetNodes = markdown(SAMPLE_TABLE, { visuals: presetRv.visuals })
  const presetTools = deep(presetNodes).find((n) => (n.getAttribute?.('class') ?? '').includes('reply-visual-tools'))
  const presetButtons = deep(presetNodes).filter((n) => n.tag === 'button')
  assert.ok(presetTools, 'preset visual still mounts tools wrapper for optional Expand')
  assert.equal(presetTools.hasAttribute('hidden'), true, 'preset visual hides empty toolbar so no gap appears')
  assert.equal(presetButtons.some((b) => /Save to Files/.test(b.textContent)), false, 'preset visual omits Save to Files')

  const replyRv = replyVisuals({ id: 'm2' }, 't-hello:m2', { streaming: false })
  const replyNodes = markdown(SAMPLE_TABLE, { visuals: replyRv.visuals })
  const replyTools = deep(replyNodes).find((n) => (n.getAttribute?.('class') ?? '').includes('reply-visual-tools'))
  const replyButtons = deep(replyNodes).filter((n) => n.tag === 'button')
  assert.ok(replyTools)
  assert.equal(replyTools.hasAttribute('hidden'), false, 'ordinary reply keeps tools visible/hoverable')
  assert.equal(replyButtons.some((b) => /Save to Files/.test(b.textContent)), true, 'ordinary reply keeps Save to Files')
})

// Shared lightweight window/documentElement bridge for frame-lifecycle tests.
let lifecycleHarness = null
function ensureLifecycleHarness() {
  if (lifecycleHarness) return lifecycleHarness
  const listeners = new Map()
  const observers = []
  const docRoot = document.createElement('html')
  docRoot.__document = true
  docRoot.dataset = { theme: 'light', look: 'latte' }
  document.documentElement = docRoot

  const fakeWindow = {
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, [])
      listeners.get(type).push(fn)
    },
    dispatch(type, event = {}) {
      for (const fn of listeners.get(type) ?? []) fn({ type, ...event })
    },
  }
  globalThis.window = fakeWindow
  globalThis.MutationObserver = class FakeMutationObserver {
    constructor(cb) { this.cb = cb; this.target = null }
    observe(target) { this.target = target; observers.push(this) }
    disconnect() {}
  }
  globalThis.getComputedStyle = () => {
    const dark = docRoot.dataset.theme === 'dark'
    const map = {
      '--paper-ink': dark ? '#eeeeee' : '#111111',
      '--reading-ground': dark ? '#181715' : '#f6f3ee',
    }
    return {
      length: 0,
      getPropertyValue: (name) => map[name] ?? '',
    }
  }

  function attachMutableClassList(el) {
    const read = () => new Set((el.getAttribute('class') ?? '').split(/\s+/).filter(Boolean))
    const write = (set) => el.setAttribute('class', [...set].join(' '))
    Object.defineProperty(el, 'classList', {
      configurable: true,
      get() {
        return {
          contains: (name) => read().has(name),
          add: (...names) => { const s = read(); for (const n of names) s.add(n); write(s) },
          remove: (...names) => { const s = read(); for (const n of names) s.delete(n); write(s) },
        }
      },
    })
    return el
  }

  function frameIdOf(iframe) {
    const src = iframe.getAttribute('src') || ''
    const m = /#v=([^&]+)/.exec(src)
    return m ? decodeURIComponent(m[1]) : ''
  }

  function attachFakeWindow(iframe) {
    const posted = []
    const cw = { postMessage(msg) { posted.push(msg) } }
    iframe.contentWindow = cw
    return { cw, posted }
  }

  async function flushBroadcast() {
    await Promise.resolve()
    await Promise.resolve()
    await new Promise((r) => setTimeout(r, 0))
  }

  lifecycleHarness = {
    docRoot,
    window: fakeWindow,
    mutateRootAttr(key, value) {
      docRoot.dataset[key] = value
      for (const obs of observers) if (obs.target === docRoot) obs.cb([{ type: 'attributes', target: docRoot }])
    },
    attachMutableClassList,
    frameIdOf,
    attachFakeWindow,
    flushBroadcast,
  }
  return lifecycleHarness
}

test('cached visual survives detach + broadcastVisualTheme (attr/theme & resize), re-renders on re-attach, and recovers from failure', async () => {
  const h = ensureLifecycleHarness()
  h.docRoot.dataset.theme = 'light'
  h.docRoot.dataset.look = 'latte'

  // 1. Mount cached visual and attach to connected root.
  const rv1 = replyVisuals({ id: 'm1' }, 't-revisit:m1', { streaming: false })
  const nodes1 = markdown(SAMPLE_TABLE, { visuals: rv1.visuals })
  const container = real(nodes1[0])
  h.attachMutableClassList(container)
  const iframe = deep(container).find((n) => n.tag === 'iframe')
  h.attachMutableClassList(iframe)
  const id = h.frameIdOf(iframe)
  assert.ok(id)

  h.docRoot.appendChild(container)
  assert.equal(container.isConnected, true)
  const win1 = h.attachFakeWindow(iframe)

  // Initial ready -> parent replies with render (light), size removes loading.
  h.window.dispatch('message', { source: win1.cw, data: { loamVisual: true, id, type: 'ready' } })
  const render1 = win1.posted.find((m) => m.type === 'render')
  assert.ok(render1, 'parent replies with render on initial ready')
  assert.equal(render1.mode, 'light')
  assert.equal(render1.tokens['--paper-ink'], '#111111')

  h.window.dispatch('message', { source: win1.cw, data: { loamVisual: true, id, type: 'size', height: 180, canExpand: false, naturalWidth: 0 } })
  assert.equal(iframe.style.height, '180px')
  assert.equal(iframe.classList.contains('loading'), false)

  // 2. Detach container (leaving Thread A), mutate theme/attributes + resize + broadcastVisualTheme.
  h.docRoot.removeChild(container)
  assert.equal(container.isConnected, false)
  const countBeforeDetach = win1.posted.length

  h.mutateRootAttr('theme', 'dark')
  h.window.dispatch('resize')
  broadcastVisualTheme()
  await h.flushBroadcast()
  assert.equal(win1.posted.length, countBeforeDetach, 'broadcastVisualTheme must not post theme updates to disconnected iframes')

  // 3. Re-enter via drawClosed() cache hit while disconnected -> prepares reconnect (re-adds loading).
  const rv2 = replyVisuals({ id: 'm1' }, 't-revisit:m1', { streaming: false })
  const nodes2 = markdown(SAMPLE_TABLE, { visuals: rv2.visuals })
  assert.equal(real(nodes2[0]), container, 'cached container is reused')
  assert.equal(iframe.classList.contains('loading'), true, 'loading class restored before re-attach')

  // 4. Re-attach container; browser reloads iframe (fresh contentWindow) and posts ready.
  h.docRoot.appendChild(container)
  const win2 = h.attachFakeWindow(iframe)
  h.window.dispatch('message', { source: win2.cw, data: { loamVisual: true, id, type: 'ready' } })
  const render2 = win2.posted.find((m) => m.type === 'render')
  assert.ok(render2, 'parent replies with render when reloaded cached iframe posts ready')
  assert.equal(render2.mode, 'dark', 're-rendered visual picks up updated dark mode')
  assert.equal(render2.tokens['--paper-ink'], '#eeeeee')

  h.window.dispatch('message', { source: win2.cw, data: { loamVisual: true, id, type: 'size', height: 224, canExpand: true, naturalWidth: 640 } })
  assert.equal(iframe.style.height, '224px')
  assert.equal(iframe.classList.contains('loading'), false, 'loading class removed once reloaded iframe reports size')

  // 5. Second round-trip simulating progressiveProse cache hit (replyVisuals() runs WITHOUT drawClosed()).
  h.docRoot.removeChild(container)
  h.mutateRootAttr('theme', 'light')
  h.window.dispatch('resize')
  await h.flushBroadcast()

  replyVisuals({ id: 'm1' }, 't-revisit:m1', { streaming: false })
  assert.equal(iframe.classList.contains('loading'), true, 'progressiveProse revisit prepares disconnected cached visual for reconnect')
  h.docRoot.appendChild(container)
  const win3 = h.attachFakeWindow(iframe)
  h.window.dispatch('message', { source: win3.cw, data: { loamVisual: true, id, type: 'ready' } })
  const render3 = win3.posted.find((m) => m.type === 'render')
  assert.ok(render3, 're-renders after progressiveProse revisit without drawClosed')
  assert.equal(render3.mode, 'light')
  h.window.dispatch('message', { source: win3.cw, data: { loamVisual: true, id, type: 'size', height: 190, canExpand: false, naturalWidth: 0 } })
  assert.equal(iframe.classList.contains('loading'), false)

  h.docRoot.removeChild(container)

  // 6. Previously failed cached visual remounts cleanly when returning to the thread.
  const failRv = replyVisuals({ id: 'm-fail' }, 't-fail:m1', { streaming: false })
  const failContainer = real(markdown(SAMPLE_TABLE, { visuals: failRv.visuals })[0])
  h.attachMutableClassList(failContainer)
  const firstFailFrame = deep(failContainer).find((n) => n.tag === 'iframe')
  h.docRoot.appendChild(failContainer)
  firstFailFrame.fire('error')
  assert.equal(failContainer.classList.contains('failed'), true)
  assert.equal(deep(failContainer).filter((n) => n.tag === 'iframe').length, 0, 'failed visual swaps to fallback')

  h.docRoot.removeChild(failContainer)
  const retryRv = replyVisuals({ id: 'm-fail' }, 't-fail:m1', { streaming: false })
  markdown(SAMPLE_TABLE, { visuals: retryRv.visuals })
  assert.equal(failContainer.classList.contains('failed'), false, 'failed class cleared on reconnect')
  const remountedFrame = deep(failContainer).find((n) => n.tag === 'iframe')
  assert.ok(remountedFrame && remountedFrame !== firstFailFrame, 'remounts a fresh iframe after previous failure')
  h.attachMutableClassList(remountedFrame)
  h.docRoot.appendChild(failContainer)
  const win4 = h.attachFakeWindow(remountedFrame)
  const newId = h.frameIdOf(remountedFrame)
  h.window.dispatch('message', { source: win4.cw, data: { loamVisual: true, id: newId, type: 'ready' } })
  assert.ok(win4.posted.some((m) => m.type === 'render'), 'remounted visual receives render')
  h.window.dispatch('message', { source: win4.cw, data: { loamVisual: true, id: newId, type: 'size', height: 150, canExpand: false, naturalWidth: 0 } })
  assert.equal(remountedFrame.classList.contains('loading'), false)
  h.docRoot.removeChild(failContainer)
})

test('visualViews eviction destroys the evicted frame from liveFrames without leaking', async () => {
  const h = ensureLifecycleHarness()
  h.docRoot.dataset.theme = 'light'

  const rv0 = replyVisuals({ id: 'ev0' }, 'evict:0', { streaming: false })
  const container0 = real(markdown('```visual Evict 0\n<p>v0</p>\n```', { visuals: rv0.visuals })[0])
  const iframe0 = deep(container0).find((n) => n.tag === 'iframe')
  const id0 = h.frameIdOf(iframe0)
  h.docRoot.appendChild(container0)
  const win0 = h.attachFakeWindow(iframe0)
  h.window.dispatch('message', { source: win0.cw, data: { loamVisual: true, id: id0, type: 'ready' } })
  assert.equal(win0.posted.filter((m) => m.type === 'render').length, 1)

  // Fill beyond VISUALS_MAX (200) so evict:0 is evicted and destroyed.
  let lastContainer = null
  let lastFrame = null
  for (let i = 1; i <= 205; i += 1) {
    const rvi = replyVisuals({ id: `ev${i}` }, `evict:${i}`, { streaming: false })
    const node = real(markdown(`\`\`\`visual Evict ${i}\n<p>v${i}</p>\n\`\`\``, { visuals: rvi.visuals })[0])
    if (i === 205) {
      lastContainer = node
      lastFrame = deep(node).find((n) => n.tag === 'iframe')
    }
  }

  // Evicted frame must no longer be in liveFrames: ready and theme broadcasts are ignored.
  const beforeEvictedPosts = win0.posted.length
  h.window.dispatch('message', { source: win0.cw, data: { loamVisual: true, id: id0, type: 'ready' } })
  assert.equal(win0.posted.length, beforeEvictedPosts, 'evicted frame is removed from liveFrames')

  // Most recent frame is still alive and receives theme broadcasts when connected.
  h.docRoot.appendChild(lastContainer)
  const winLast = h.attachFakeWindow(lastFrame)
  const idLast = h.frameIdOf(lastFrame)
  h.window.dispatch('message', { source: winLast.cw, data: { loamVisual: true, id: idLast, type: 'ready' } })
  assert.equal(winLast.posted.filter((m) => m.type === 'render').length, 1)

  h.mutateRootAttr('theme', 'dark')
  broadcastVisualTheme()
  await h.flushBroadcast()
  assert.equal(win0.posted.length, beforeEvictedPosts, 'evicted frame receives no theme broadcasts')
  assert.ok(winLast.posted.some((m) => m.type === 'theme' && m.mode === 'dark'), 'live retained frame still receives theme broadcasts')

  h.docRoot.removeChild(container0)
  h.docRoot.removeChild(lastContainer)
})

test('uncached (key === null) disconnected frames are still pruned on broadcastVisualTheme', async () => {
  const h = ensureLifecycleHarness()
  h.docRoot.dataset.theme = 'light'

  const rv = replyVisuals({ id: 'uncached' }, null, { streaming: false })
  const container = real(markdown(SAMPLE_TABLE, { visuals: rv.visuals })[0])
  const iframe = deep(container).find((n) => n.tag === 'iframe')
  const id = h.frameIdOf(iframe)

  h.docRoot.appendChild(container)
  const win1 = h.attachFakeWindow(iframe)
  h.window.dispatch('message', { source: win1.cw, data: { loamVisual: true, id, type: 'ready' } })
  assert.equal(win1.posted.filter((m) => m.type === 'render').length, 1)

  // Detach and trigger broadcastVisualTheme -> uncached mounted frame gets pruned.
  h.docRoot.removeChild(container)
  broadcastVisualTheme()
  await h.flushBroadcast()

  h.docRoot.appendChild(container)
  const win2 = h.attachFakeWindow(iframe)
  h.window.dispatch('message', { source: win2.cw, data: { loamVisual: true, id, type: 'ready' } })
  assert.equal(win2.posted.length, 0, 'uncached disconnected frame was pruned from liveFrames')
  h.docRoot.removeChild(container)
})
