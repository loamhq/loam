// Tests for plugin-contributed Web Share Targets:
// 1. Manifest merging (extractShareTargets + mergeManifest + live /manifest.webmanifest)
// 2. /api/share-targets and /_share server routes
// 3. Actual app/public/sw.js fetch relay (single match, multi-file, duplicate,
//    error, multi-target IndexedDB chooser handoff, no-target, auth redirect, pass-through)

import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import vm from 'node:vm'

import { extractShareTargets, mergeManifest } from '../src/share-targets.js'
import { fakeBroker, appAgainst, closing } from './harness.js'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const PUBLIC = path.join(ROOT, 'public')

const READING_PLUGIN = {
  id: 'reading',
  name: 'Reading',
  effective: true,
  on: true,
  broken: null,
  switch: 'plugin',
  has: { server: true, page: true },
  icon: 'assets/icon.svg',
  contributes: {
    'web.share_target': [
      {
        label: 'Reading',
        description: 'Add an EPUB or PDF to your library',
        endpoint: '/api/books/upload?source=share',
        field: 'file',
        accept: ['application/epub+zip', 'application/pdf', '.epub', '.pdf'],
        accepts_text: false,
        multiple: false,
        redirect: '/?added={book.id}',
        error_redirect: '/?share_error={error}',
      },
    ],
  },
}

const BOOK_IMPORT_PLUGIN = {
  id: 'book-import',
  name: 'Book Import',
  effective: true,
  on: true,
  broken: null,
  switch: 'plugin',
  has: { server: true, page: false },
  icon: 'assets/icon.svg',
  contributes: {
    'web.share_target': [
      {
        label: 'Book Import',
        description: 'Stage and validate an ebook or ACSM file',
        endpoint: '/api/import',
        field: 'upload',
        accept: ['.epub', '.pdf', '.acsm', 'application/vnd.adobe.adept+xml'],
        accepts_text: false,
        multiple: false,
        redirect: '/?imported={id}',
      },
    ],
  },
}

const CLIPPER_PLUGIN = {
  id: 'clipper',
  name: 'Web Clipper',
  effective: true,
  on: true,
  broken: null,
  switch: 'plugin',
  has: { server: true },
  contributes: {
    'web.share_target': [
      {
        label: 'Clipper',
        endpoint: '/api/clip',
        accept: [],
        accepts_text: true,
        redirect: '/?clipped={id}',
      },
    ],
  },
}

// ---------------------------------------------------------------------------
// 1. Unit tests: extractShareTargets + mergeManifest
// ---------------------------------------------------------------------------

test('extractShareTargets ignores off, shadowed, broken, and non-server plugins', () => {
  const targets = extractShareTargets([
    { ...READING_PLUGIN, on: false },
    { ...READING_PLUGIN, effective: false },
    { ...READING_PLUGIN, broken: 'bad manifest' },
    { ...READING_PLUGIN, has: { server: false } },
    { ...READING_PLUGIN, switch: 'listed' },
    {
      ...READING_PLUGIN,
      id: 'unsafe',
      contributes: {
        'web.share_target': [
          { endpoint: '//evil.example/up', accept: ['.epub'] },
          { endpoint: '/../escape', accept: ['.epub'] },
        ],
      },
    },
  ])
  assert.deepEqual(targets, [])
})

test('mergeManifest leaves the base manifest untouched when no plugin contributes', () => {
  const base = { name: 'Loam', start_url: '/', scope: '/', display: 'standalone' }
  const merged = mergeManifest(base, [])
  assert.deepEqual(merged, base)
  assert.equal('share_target' in merged, false)
})

test('mergeManifest merges a single file-only plugin without polluting text shares', () => {
  const base = { name: 'Loam', start_url: '/', scope: '/', display: 'standalone' }
  const targets = extractShareTargets([READING_PLUGIN])
  const merged = mergeManifest(base, targets)
  assert.deepEqual(merged.share_target, {
    action: '/_share',
    method: 'POST',
    enctype: 'multipart/form-data',
    params: {
      files: [
        {
          name: 'files',
          accept: ['application/epub+zip', 'application/pdf', '.epub', '.pdf'],
        },
      ],
    },
  })
})

test('mergeManifest deduplicates accept tokens across multiple plugins and includes text params when declared', () => {
  const base = { name: 'Loam', start_url: '/', scope: '/', display: 'standalone' }
  const targets = extractShareTargets([READING_PLUGIN, BOOK_IMPORT_PLUGIN, CLIPPER_PLUGIN])
  // Sorted by pluginId: book-import, clipper, reading
  assert.deepEqual(targets.map(t => t.pluginId), ['book-import', 'clipper', 'reading'])
  const merged = mergeManifest(base, targets)
  assert.equal(merged.share_target.action, '/_share')
  assert.equal(merged.share_target.params.title, 'title')
  assert.equal(merged.share_target.params.text, 'text')
  assert.equal(merged.share_target.params.url, 'url')
  assert.deepEqual(merged.share_target.params.files, [
    {
      name: 'files',
      accept: [
        '.epub',
        '.pdf',
        '.acsm',
        'application/vnd.adobe.adept+xml',
        'application/epub+zip',
        'application/pdf',
      ],
    },
  ])
})

// ---------------------------------------------------------------------------
// 2. HTTP integration tests: /manifest.webmanifest, /api/share-targets, /_share
// ---------------------------------------------------------------------------

test('GET /manifest.webmanifest omits share_target and preserves static manifest fields when no plugin contributes', async (t) => {
  const staticManifest = JSON.parse(await readFile(path.join(PUBLIC, 'manifest.webmanifest'), 'utf8'))
  const broker = await fakeBroker({
    'GET /v1/plugins': (req, res) => {
      res.writeHead(200, { 'content-type': 'application/json' })
      res.end(JSON.stringify({ plugins: [] }))
    },
  })
  const app = await appAgainst(broker)
  t.after(closing(broker, app))

  const res = await fetch(`${app.url}/manifest.webmanifest`)
  assert.equal(res.status, 200)
  assert.equal(res.headers.get('content-type'), 'application/manifest+json; charset=utf-8')
  assert.equal(res.headers.get('cache-control'), 'no-cache')
  const manifest = await res.json()
  assert.equal(manifest.share_target, undefined)
  const { shortcuts, ...rest } = manifest
  assert.deepEqual(rest, staticManifest)
  assert.equal(shortcuts.length, 1)
  assert.equal(shortcuts[0].url, '/?shortcut=loam.new-thread')
})

test('GET /manifest.webmanifest merges enabled plugin share targets dynamically', async (t) => {
  const broker = await fakeBroker({
    'GET /v1/plugins': (req, res) => {
      res.writeHead(200, { 'content-type': 'application/json' })
      res.end(JSON.stringify({ plugins: [READING_PLUGIN] }))
    },
  })
  const app = await appAgainst(broker)
  t.after(closing(broker, app))

  const res = await fetch(`${app.url}/manifest.webmanifest`)
  assert.equal(res.status, 200)
  assert.equal(res.headers.get('content-type'), 'application/manifest+json; charset=utf-8')
  const manifest = await res.json()
  assert.equal(manifest.name, 'Loam')
  assert.deepEqual(manifest.share_target, {
    action: '/_share',
    method: 'POST',
    enctype: 'multipart/form-data',
    params: {
      files: [
        {
          name: 'files',
          accept: ['application/epub+zip', 'application/pdf', '.epub', '.pdf'],
        },
      ],
    },
  })

  const targetsRes = await fetch(`${app.url}/api/share-targets`)
  assert.equal(targetsRes.status, 200)
  assert.equal(targetsRes.headers.get('cache-control'), 'no-store')
  const targetsBody = await targetsRes.json()
  assert.equal(targetsBody.targets.length, 1)
  assert.equal(targetsBody.targets[0].endpoint, '/x/reading/api/books/upload?source=share')
  assert.equal(targetsBody.targets[0].redirect, '/x/reading/?added={book.id}')
  assert.equal(targetsBody.targets[0].errorRedirect, '/x/reading/?share_error={error}')

  // Cross-site request to /api/share-targets is rejected
  const cross = await fetch(`${app.url}/api/share-targets`, {
    headers: { 'sec-fetch-site': 'cross-site' },
  })
  assert.equal(cross.status, 403)
})

test('GET /_share serves share.html and raw POST /_share redirects to reload notice', async (t) => {
  const broker = await fakeBroker()
  const app = await appAgainst(broker)
  t.after(closing(broker, app))

  const getRes = await fetch(`${app.url}/_share`)
  assert.equal(getRes.status, 200)
  assert.match(getRes.headers.get('content-type'), /^text\/html/)
  assert.match(await getRes.text(), /Share to Loam/)

  const postRes = await fetch(`${app.url}/_share`, {
    method: 'POST',
    body: 'ignored',
    redirect: 'manual',
  })
  assert.equal(postRes.status, 303)
  assert.equal(postRes.headers.get('location'), '/_share?status=reload')
})

// ---------------------------------------------------------------------------
// 3. Service Worker relay tests (evaluating actual app/public/sw.js)
// ---------------------------------------------------------------------------

function makeFakeIndexedDb() {
  const stores = new Map()
  return {
    stores,
    open(name) {
      const req = {}
      queueMicrotask(() => {
        if (!stores.has(name)) stores.set(name, new Map())
        const storeMap = stores.get(name)
        const db = {
          objectStoreNames: { contains: (s) => storeMap.has(s) },
          createObjectStore(s) {
            const map = new Map()
            storeMap.set(s, map)
            return map
          },
          transaction(s) {
            if (!storeMap.has(s)) storeMap.set(s, new Map())
            const map = storeMap.get(s)
            const tx = {
              objectStore() {
                return {
                  openCursor() {
                    const creq = {}
                    queueMicrotask(() => {
                      creq.result = null
                      creq.onsuccess?.()
                    })
                    return creq
                  },
                  put(val) {
                    map.set(val.id, val)
                    queueMicrotask(() => tx.oncomplete?.())
                  },
                }
              },
            }
            return tx
          },
          close() {},
        }
        req.result = db
        req.onupgradeneeded?.()
        req.onsuccess?.()
      })
      return req
    },
  }
}

async function loadServiceWorker({ fetchImpl, indexedDB }) {
  const code = await readFile(path.join(PUBLIC, 'sw.js'), 'utf8')
  const listeners = new Map()
  const selfObj = {
    location: new URL('https://loam.test/sw.js'),
    skipWaiting: () => {},
    clients: { claim: async () => {} },
    addEventListener(type, fn) {
      listeners.set(type, fn)
    },
  }
  const sandbox = {
    self: selfObj,
    fetch: fetchImpl,
    indexedDB,
    FormData,
    Response,
    Request,
    Headers,
    URL,
    URLSearchParams,
    crypto: globalThis.crypto,
    __LOAM_SW_TEST__: true,
  }
  sandbox.globalThis = sandbox
  vm.runInNewContext(code, sandbox, { filename: 'sw.js' })
  return {
    listeners,
    exports: sandbox.__LOAM_SW_EXPORTS__,
    dispatchFetch(request) {
      let responded = false
      let promise = null
      const event = {
        request,
        respondWith(p) {
          responded = true
          promise = Promise.resolve(p)
        },
      }
      listeners.get('fetch')(event)
      return { responded, promise }
    },
  }
}

test('sw.js leaves non-share requests untouched and bumps SW_VERSION', async () => {
  const sw = await loadServiceWorker({ fetchImpl: async () => { throw new Error('unexpected fetch') } })
  assert.notEqual(sw.exports.SW_VERSION, '')
  const getHome = sw.dispatchFetch(new Request('https://loam.test/', { method: 'GET' }))
  assert.equal(getHome.responded, false)
  const postApi = sw.dispatchFetch(new Request('https://loam.test/api/threads', { method: 'POST' }))
  assert.equal(postApi.responded, false)
})

test('sw.js intercepts POST /_share with multipart EPUB, relays same-origin to Reading, and redirects to /x/reading/?added=<id>', async () => {
  const calls = []
  const readingTargets = extractShareTargets([READING_PLUGIN])
  const sw = await loadServiceWorker({
    fetchImpl: async (input, init) => {
      const url = typeof input === 'string' ? input : input.url
      calls.push({ url, init })
      if (url === '/api/share-targets') {
        return new Response(JSON.stringify({ targets: readingTargets }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        })
      }
      if (url === '/x/reading/api/books/upload?source=share') {
        assert.equal(init.method, 'POST')
        assert.equal(init.credentials, 'same-origin')
        const uploaded = init.body.get('file')
        assert.equal(uploaded.name, 'Test Book.epub')
        assert.equal(await uploaded.text(), 'PK\x03\x04fake-epub-bytes')
        return new Response(JSON.stringify({
          book: { id: 'test-book-1234', title: 'Test Book', status: 'want_to_read' },
          duplicate: false,
        }), {
          status: 201,
          headers: { 'content-type': 'application/json' },
        })
      }
      throw new Error(`unexpected fetch: ${url}`)
    },
  })

  // Simulate Android sharing an .epub with generic application/octet-stream MIME type
  const incoming = new FormData()
  incoming.append('files', new File(['PK\x03\x04fake-epub-bytes'], 'Test Book.epub', { type: 'application/octet-stream' }))
  const req = new Request('https://loam.test/_share', { method: 'POST', body: incoming })

  const { responded, promise } = sw.dispatchFetch(req)
  assert.equal(responded, true)
  const res = await promise
  assert.equal(res.status, 303)
  assert.equal(res.headers.get('location'), 'https://loam.test/x/reading/?added=test-book-1234')
  assert.equal(calls.length, 2)
})

test('sw.js handles duplicate upload response cleanly and relays multi-file shares sequentially', async () => {
  const uploadedNames = []
  const readingTargets = extractShareTargets([READING_PLUGIN])
  const sw = await loadServiceWorker({
    fetchImpl: async (input, init) => {
      const url = typeof input === 'string' ? input : input.url
      if (url === '/api/share-targets') {
        return new Response(JSON.stringify({ targets: readingTargets }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        })
      }
      if (url === '/x/reading/api/books/upload?source=share') {
        const file = init.body.get('file')
        uploadedNames.push(file.name)
        return new Response(JSON.stringify({
          book: { id: `id-${uploadedNames.length}` },
          duplicate: uploadedNames.length === 1,
        }), {
          status: 201,
          headers: { 'content-type': 'application/json' },
        })
      }
      throw new Error(`unexpected fetch: ${url}`)
    },
  })

  const incoming = new FormData()
  incoming.append('files', new File(['a'], 'First.epub', { type: 'application/epub+zip' }))
  incoming.append('files', new File(['b'], 'Second.pdf', { type: 'application/pdf' }))
  const { promise } = sw.dispatchFetch(new Request('https://loam.test/_share', { method: 'POST', body: incoming }))
  const res = await promise
  assert.equal(res.status, 303)
  assert.deepEqual(uploadedNames, ['First.epub', 'Second.pdf'])
  assert.equal(res.headers.get('location'), 'https://loam.test/x/reading/?added=id-2')
})

test('sw.js stores pending share in IndexedDB and redirects to chooser when multiple plugins accept the same type', async () => {
  const fakeDb = makeFakeIndexedDb()
  const bothTargets = extractShareTargets([READING_PLUGIN, BOOK_IMPORT_PLUGIN])
  const sw = await loadServiceWorker({
    indexedDB: fakeDb,
    fetchImpl: async (input) => {
      const url = typeof input === 'string' ? input : input.url
      if (url === '/api/share-targets') {
        return new Response(JSON.stringify({ targets: bothTargets }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        })
      }
      throw new Error(`should not upload before user chooses: ${url}`)
    },
  })

  const incoming = new FormData()
  incoming.append('files', new File(['PK\x03\x04x'], 'Shared.epub', { type: 'application/epub+zip' }))
  const { promise } = sw.dispatchFetch(new Request('https://loam.test/_share', { method: 'POST', body: incoming }))
  const res = await promise
  assert.equal(res.status, 303)
  const loc = new URL(res.headers.get('location'))
  assert.equal(loc.pathname, '/_share')
  const id = loc.searchParams.get('id')
  assert.ok(id)
  const stored = fakeDb.stores.get('loam-share-v1').get('pending').get(id)
  assert.equal(stored.files.length, 1)
  assert.equal(stored.files[0].name, 'Shared.epub')
  assert.deepEqual(stored.targets.map(t => t.pluginId), ['book-import', 'reading'])
})

test('sw.js redirects to errorRedirect on upload failure and to no-target for unsupported files', async () => {
  const readingTargets = extractShareTargets([READING_PLUGIN])
  const sw = await loadServiceWorker({
    fetchImpl: async (input) => {
      const url = typeof input === 'string' ? input : input.url
      if (url === '/api/share-targets') {
        return new Response(JSON.stringify({ targets: readingTargets }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        })
      }
      return new Response(JSON.stringify({ error: 'Only EPUB and PDF files can be added.' }), {
        status: 400,
        headers: { 'content-type': 'application/json' },
      })
    },
  })

  const badUpload = new FormData()
  badUpload.append('files', new File(['not-a-book'], 'corrupt.epub', { type: 'application/epub+zip' }))
  const errRes = await sw.dispatchFetch(new Request('https://loam.test/_share', { method: 'POST', body: badUpload })).promise
  assert.equal(errRes.status, 303)
  assert.match(errRes.headers.get('location'), /^https:\/\/loam\.test\/x\/reading\/\?share_error=/)

  const unsupported = new FormData()
  unsupported.append('files', new File(['abc'], 'song.mp3', { type: 'audio/mpeg' }))
  const noTargetRes = await sw.dispatchFetch(new Request('https://loam.test/_share', { method: 'POST', body: unsupported })).promise
  assert.equal(noTargetRes.status, 303)
  const loc = new URL(noTargetRes.headers.get('location'))
  assert.equal(loc.pathname, '/_share')
  assert.equal(loc.searchParams.get('status'), 'no-target')
  assert.equal(loc.searchParams.get('names'), 'song.mp3')
})
