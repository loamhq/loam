// End-to-end slow-key message tests through Dictation's real page module
// (`page/main.js`) and real server (`server/app.js` + `server/transcribe.js`):
// - OpenAI provider path (names OpenAI, opens OpenAI key settings, Live switch,
//   dismissal, key-change return)
// - Page reload and multi-device dismissal persistence via `LOAM_PLUGIN_PRIVATE`
// - Close (✕) control, Keep going as is, Use a different key, Switch to Live
// - Live choice hidden when browser speech recognition is unavailable

import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

import { createRegistry } from '../public/plugin-registry.js'
import { pluginSettings } from '../public/plugin-loader.js'
import { extensionContext } from '../public/plugin-context.js'
import { activate } from '../../plugins/_listed/dictation/page/main.js'
import { createTranscriber } from '../../plugins/_listed/dictation/server/transcribe.js'
import { dictationConfig } from './key-fixture.js'
import { dictationApp } from './audio-servers.mjs'
import { shut, until } from './harness.js'
import { h, icon } from '../public/ui.js'
import { browser, find, all, text, storage } from './browser.js'

const realFetch = globalThis.fetch
const dom = browser('http://example.invalid')
test.after(() => dom.stop())

function mountPage({ serverUrl, store = storage(), liveSupported = true }) {
  const registry = createRegistry()
  const scope = registry.scope({ id: 'dictation' })
  const settingsCalls = []
  let redraws = 0
  const draft = { value: '', isConnected: true, focus() {} }
  const root = h('div', { class: 'root' })
  const baseHost = {
    panelId: 'main',
    state: { sheet: null },
    root,
    draft,
    editorDraft: { value: '', isConnected: false, focus() {} },
    fileField: { value: '', isConnected: false, focus() {} },
    schedule() { redraws += 1 },
    activeThread: () => null,
    growDraft() {},
    saveDraft() {},
    audioSessionType() {},
    readField: (f) => ({ md: f.value, caret: f.value.length }),
    caretPoint: () => null,
    setMarkdown: (f, md) => { f.value = md },
    h,
    icon,
    longAgo: () => 'just now',
    goSettings: (page, provider = null) => settingsCalls.push([page, provider]),
    api: async () => ({ values: {} }),
    fetch: (url, init) => {
      const rest = String(url).replace(/^\/x\/dictation\//, '')
      return realFetch(`${serverUrl}/${rest}`, init)
    },
    provide: () => ({ remove() {} }),
  }
  const loam = {
    ...scope,
    api: 0,
    settings: pluginSettings('dictation', store),
    ui: {
      h,
      icon,
      host: baseHost,
      segmentedControl: () => h('div'),
      menuSurface: (body) => body,
      extension: (options) => extensionContext(baseHost, options),
      styles: { add: () => ({ remove() {} }) },
    },
  }
  const prevRec = globalThis.SpeechRecognition
  const prevWebkit = globalThis.webkitSpeechRecognition
  if (liveSupported) {
    globalThis.SpeechRecognition = class FakeSpeechRecognition { addEventListener() {} start() {} stop() {} }
    globalThis.webkitSpeechRecognition = undefined
  } else {
    globalThis.SpeechRecognition = undefined
    globalThis.webkitSpeechRecognition = undefined
  }
  const cleanup = activate(loam)

  const advice = () => {
    const nodes = registry.draw('composer.tool', { host: baseHost, slot: 'advice', target: 'draft' })
    return nodes.find((n) => n?.getAttribute?.('class')?.includes('dictation-slow')) ?? null
  }
  const notice = () => registry.draw('composer.tool', { host: baseHost, slot: 'notice', target: 'draft' }).at(-1) ?? null
  const mic = () => registry.draw('composer.tool', { host: baseHost, slot: 'microphone', target: 'draft' }).at(-1) ?? null
  const take = () => registry.draw('composer.tool', { host: baseHost, slot: 'take', target: 'draft' }).at(-1) ?? null

  return {
    loam,
    registry,
    baseHost,
    draft,
    store,
    settingsCalls,
    get redraws() { return redraws },
    advice,
    notice,
    mic,
    take,
    dispose() {
      cleanup()
      scope.dispose()
      globalThis.SpeechRecognition = prevRec
      globalThis.webkitSpeechRecognition = prevWebkit
    },
  }
}

function installRecorder() {
  const prevMR = globalThis.MediaRecorder
  const prevNav = Object.getOwnPropertyDescriptor(globalThis, 'navigator')
  class MiniRecorder {
    constructor(stream, opts) {
      this.stream = stream
      this.mimeType = opts.mimeType || 'audio/webm'
      this.state = 'inactive'
      this.listeners = new Map()
      MiniRecorder.last = this
    }
    static isTypeSupported(t) { return t === 'audio/webm;codecs=opus' }
    addEventListener(type, fn) {
      if (!this.listeners.has(type)) this.listeners.set(type, [])
      this.listeners.get(type).push(fn)
    }
    start() { this.state = 'recording' }
    stop() {
      this.state = 'inactive'
      setTimeout(() => {
        for (const fn of this.listeners.get('dataavailable') ?? []) {
          fn({ data: new Blob([Uint8Array.from([1, 2, 3, 4])], { type: this.mimeType }) })
        }
        for (const fn of this.listeners.get('stop') ?? []) fn()
      }, 0)
    }
  }
  globalThis.MediaRecorder = MiniRecorder
  Object.defineProperty(globalThis, 'navigator', {
    value: {
      language: 'en-US',
      mediaDevices: { getUserMedia: async () => ({ getTracks: () => [{ stop() {} }] }) },
    },
    configurable: true,
  })
  return {
    MiniRecorder,
    restore() {
      globalThis.MediaRecorder = prevMR
      if (prevNav) Object.defineProperty(globalThis, 'navigator', prevNav)
    },
  }
}

async function runTake(mounted, MiniRecorder) {
  mounted.draft.value = ''
  mounted.mic().fire('click')
  await until(() => MiniRecorder.last?.state === 'recording' && mounted.take())
  find(mounted.take(), 'keep').fire('click')
  await until(() => !mounted.take() && mounted.draft.value !== '')
  return mounted.draft.value
}

test('OpenAI path + page reload + server restart + key change: full slow-key lifecycle', async (t) => {
  const privateDir = fs.mkdtempSync(path.join(os.tmpdir(), 'dictation-slow-reload-'))
  t.after(() => fs.rmSync(privateDir, { recursive: true, force: true }))
  const rec = installRecorder()
  t.after(() => rec.restore())

  let openaiKey = 'openai-slow-key-1'
  let cleanupStatus = 503
  const fakeOpenAIFetch = async (url) => {
    if (String(url).endsWith('/audio/transcriptions')) {
      return Response.json({ text: 'words as spoken' })
    }
    if (cleanupStatus === 200) {
      return Response.json({ status: 'completed', output: [{ content: [{ type: 'output_text', text: 'Words, cleaned.' }] }] })
    }
    return new Response(JSON.stringify({ error: { message: 'Busy' } }), { status: cleanupStatus, headers: { 'content-type': 'application/json' } })
  }

  const termsFile = path.join(privateDir, 'terms.md')
  fs.writeFileSync(termsFile, 'Ada\nLoam\n')
  const startServer = async () => {
    const cfg = dictationConfig({ LOAM_PLUGIN_PRIVATE: privateDir, DICTATION_FLASH_COOLDOWN_MS: '60000', DICTATION_TERMS: termsFile })
    const transcriber = createTranscriber(cfg, {
      fetchImpl: fakeOpenAIFetch,
      getKey: async () => '',
      getOpenAIKey: async () => openaiKey,
    })
    return await dictationApp({ DICTATION_TERMS: termsFile }, { transcriber })
  }

  let server = await startServer()
  t.after(async () => { if (server) await shut(server.server) })

  const deviceA = storage()
  let page1 = mountPage({ serverUrl: server.url, store: deviceA, liveSupported: true })
  await until(() => page1.redraws >= 1)

  // Miss 1: quiet (no slow-key message, no per-take line).
  assert.equal(await runTake(page1, rec.MiniRecorder), 'words as spoken')
  assert.equal(page1.notice(), null)
  assert.equal(page1.advice(), null)

  // Miss 2: enters cooldown and shows the OpenAI slow-key message.
  assert.equal(await runTake(page1, rec.MiniRecorder), 'words as spoken')
  const card = page1.advice()
  assert.ok(card, 'slow-key message appears after repeated OpenAI cleanup misses')
  const copy = text(card)
  assert.match(copy, /Dictation is slow to clean up your words\./)
  assert.match(copy, /Your OpenAI key is taking a long time to answer, which can come from the plan it’s on\./)
  assert.doesNotMatch(copy, /flash|gpt|tier|\$|price|on-device/i)
  const actions = all(card, 'dictation-slow-action')
  assert.deepEqual(actions.map(text), ['Keep going as is', 'Use a different key', 'Switch to Live'])

  // "Use a different key" opens Settings › Connections › API keys › OpenAI.
  actions[1].fire('click')
  assert.deepEqual(page1.settingsCalls, [['api-key', 'openai']])

  // Close (✕) closes the message and persists dismissal on the server.
  find(card, 'dictation-slow-close').fire('click')
  assert.equal(page1.advice(), null)
  await until(() => {
    try { return JSON.parse(fs.readFileSync(path.join(privateDir, 'flash-health.json'), 'utf8')).dismissed === true } catch { return false }
  })

  // Simulate a full page reload AND a plugin server idle restart on another device (fresh storage).
  page1.dispose()
  await shut(server.server)
  server = await startServer()

  const deviceB = storage()
  const page2 = mountPage({ serverUrl: server.url, store: deviceB, liveSupported: false })
  await until(() => page2.redraws >= 1)
  assert.equal(page2.advice(), null, 'stays closed right after reload on another device')
  assert.equal(await runTake(page2, rec.MiniRecorder), 'words as spoken')
  assert.equal(page2.advice(), null, 'stays closed across takes after reload and server restart')

  // Replace the OpenAI key: dismissal resets; 1 miss quiet, 2nd miss brings message back
  // (with Live hidden because deviceB has no SpeechRecognition).
  openaiKey = 'openai-slow-key-2'
  assert.equal(await runTake(page2, rec.MiniRecorder), 'words as spoken')
  assert.equal(page2.advice(), null, 'one miss on the new OpenAI key stays quiet')
  assert.equal(await runTake(page2, rec.MiniRecorder), 'words as spoken')
  const returned = page2.advice()
  assert.ok(returned, 'message returns after a key change and repeated misses')
  assert.deepEqual(all(returned, 'dictation-slow-action').map(text), ['Keep going as is', 'Use a different key'])
  assert.equal(find(returned, 'dictation-slow-note'), null)
  page2.dispose()
})
