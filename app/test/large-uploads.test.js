import test from 'node:test'
import assert from 'node:assert/strict'
import crypto from 'node:crypto'

import { fakeBroker, appAgainst, closing } from './harness.js'
import {
  startResumableUpload,
  reconcileUploads,
  loadSavedUploads,
  saveUploadRecord,
  formatBytes,
  formatRate,
  formatEta,
  UPLOADS_STORAGE_KEY,
} from '../public/uploads.js'
import { tooBig, bytes, attachmentFileRef } from '../public/attach.js'
import { uploadRefusal, rootsOf } from '../public/files.js'
import { messageFiles } from '../public/chat-ui.js'
import { h, morph } from '../public/ui.js'
import { installDom } from './fakedom.js'
import { all } from './browser.js'

function memStorage() {
  const map = new Map()
  return {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
    removeItem: (k) => map.delete(k),
  }
}

function fakeFile(buf, name = 'export.zip', lastModified = 1700000000000) {
  return {
    name,
    size: buf.length,
    lastModified,
    slice(start, end) {
      return buf.subarray(start, end)
    },
  }
}

test('Node relay gates /api/uploads and /api/attachments/from-file on owner sign-in and streams chunks', async () => {
  const id = 'a'.repeat(32)
  const received = []
  const broker = await fakeBroker({
    'POST /v1/uploads': (req, res, url, body) => {
      const parsed = JSON.parse(body)
      res.writeHead(201, { 'content-type': 'application/json' })
      res.end(JSON.stringify({
        id, status: 'uploading', target: parsed.target, filename: parsed.filename,
        size: parsed.size, offset: 0, chunk_bytes: 16, dest_root: 'large', dest_folder: 'Chats/2026-12-02',
      }))
    },
    [`PATCH /v1/uploads/${id}`]: (req, res, url, body) => {
      received.push({ offset: Number(req.headers['upload-offset']), bytes: body })
      const next = Number(req.headers['upload-offset']) + Buffer.byteLength(body)
      const done = next >= 20
      res.writeHead(200, { 'content-type': 'application/json' })
      res.end(JSON.stringify({
        id, status: done ? 'completed' : 'uploading', offset: next, size: 20,
        ...(done ? { result: { path: '/home/u/large-files/Chats/2026-12-02/export.zip', name: 'export.zip', root: 'large', rel_path: 'Chats/2026-12-02/export.zip', size: 20, type: 'application/zip' } } : {}),
      }))
    },
    [`DELETE /v1/uploads/${id}`]: (req, res) => {
      res.writeHead(200, { 'content-type': 'application/json' })
      res.end(JSON.stringify({ ok: true, id }))
    },
    'POST /v1/attachments/from-file': (req, res, url, body) => {
      const parsed = JSON.parse(body)
      res.writeHead(201, { 'content-type': 'application/json' })
      res.end(JSON.stringify({ attachments: [{ path: `/home/u/large-files/${parsed.path}`, name: 'export.zip', root: parsed.root, rel_path: parsed.path, size: 100, type: 'application/zip' }] }))
    },
    'POST /v1/files/delete': (req, res) => {
      res.writeHead(200, { 'content-type': 'application/json' })
      res.end(JSON.stringify({ ok: true, restore_id: 'b'.repeat(32) }))
    },
    'POST /v1/files/restore': (req, res) => {
      res.writeHead(200, { 'content-type': 'application/json' })
      res.end(JSON.stringify({ ok: true, root: 'large', path: 'export.zip', name: 'export.zip', kind: 'file' }))
    },
  })
  const app = await appAgainst(broker)
  try {
    // 1. Unauthenticated requests refused with 403
    const noAuthPost = await fetch(`${app.url}/api/uploads`, {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ target: 'attachment', filename: 'x.zip', size: 20 }),
    })
    assert.equal(noAuthPost.status, 403)

    const noAuthPatch = await fetch(`${app.url}/api/uploads/${id}`, {
      method: 'PATCH', headers: { 'upload-offset': '0', 'content-type': 'application/octet-stream' },
      body: Buffer.from('0123456789'),
    })
    assert.equal(noAuthPatch.status, 403)

    const noAuthFrom = await fetch(`${app.url}/api/attachments/from-file`, {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ root: 'large', path: 'export.zip' }),
    })
    assert.equal(noAuthFrom.status, 403)

    // 2. Cross-origin refused with 403 even with Remote-User
    const crossOrigin = await fetch(`${app.url}/api/uploads`, {
      method: 'POST',
      headers: { 'Remote-User': 'sam', 'sec-fetch-site': 'cross-site', 'content-type': 'application/json' },
      body: JSON.stringify({ target: 'attachment', filename: 'x.zip', size: 20 }),
    })
    assert.equal(crossOrigin.status, 403)

    // 3. Signed-in owner creates session & streams chunks to completion
    const owner = { 'Remote-User': 'sam' }
    const created = await fetch(`${app.url}/api/uploads`, {
      method: 'POST', headers: { ...owner, 'content-type': 'application/json' },
      body: JSON.stringify({ target: 'attachment', filename: 'export.zip', size: 20 }),
    })
    assert.equal(created.status, 201)

    const c1 = await fetch(`${app.url}/api/uploads/${id}`, {
      method: 'PATCH', headers: { ...owner, 'upload-offset': '0', 'content-type': 'application/octet-stream' },
      body: Buffer.from('0123456789abcdef'),
    })
    assert.equal(c1.status, 200)
    assert.equal((await c1.json()).offset, 16)

    const c2 = await fetch(`${app.url}/api/uploads/${id}`, {
      method: 'PATCH', headers: { ...owner, 'upload-offset': '16', 'content-type': 'application/octet-stream' },
      body: Buffer.from('ghij'),
    })
    assert.equal(c2.status, 200)
    const done = await c2.json()
    assert.equal(done.status, 'completed')
    assert.equal(done.result.root, 'large')
    assert.deepEqual(received, [
      { offset: 0, bytes: '0123456789abcdef' },
      { offset: 16, bytes: 'ghij' },
    ])

    // 4. DELETE and attach-from-file and large delete/restore work
    assert.equal((await fetch(`${app.url}/api/uploads/${id}`, { method: 'DELETE', headers: owner })).status, 200)
    const fromRes = await fetch(`${app.url}/api/attachments/from-file`, {
      method: 'POST', headers: { ...owner, 'content-type': 'application/json' },
      body: JSON.stringify({ root: 'large', path: 'export.zip' }),
    })
    assert.equal(fromRes.status, 201)
    assert.equal((await fromRes.json()).attachments[0].root, 'large')

    assert.equal((await fetch(`${app.url}/api/files/delete`, {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ root: 'large', path: 'export.zip' }),
    })).status, 200)
    assert.equal((await fetch(`${app.url}/api/files/restore`, {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ root: 'large', restore_id: 'b'.repeat(32) }),
    })).status, 200)
  } finally {
    await closing(app, broker)()
  }
})

test('startResumableUpload survives network drops, 409 offset mismatch, and reconciles after reload', async () => {
  const storage = memStorage()
  const payload = crypto.randomBytes(50_000)
  const wantSha = crypto.createHash('sha256').update(payload).digest('hex')
  const file = fakeFile(payload, 'chatgpt-export.zip')

  const sessionId = 'f'.repeat(32)
  let serverBuf = Buffer.alloc(0)
  let dropOnce = true
  let conflictOnce = true
  const statuses = []

  const fetchImpl = async (url, opts = {}) => {
    if (opts.method === 'POST' && url === '/api/uploads') {
      return {
        ok: true, status: 201,
        json: async () => ({
          id: sessionId, status: 'uploading', target: 'attachment', filename: file.name,
          size: payload.length, offset: serverBuf.length, chunk_bytes: 16_384,
          dest_root: 'large', dest_folder: 'Chats/2026-12-02', large: true,
        }),
      }
    }
    if (opts.method === 'GET' && url === `/api/uploads/${sessionId}`) {
      const done = serverBuf.length === payload.length
      return {
        ok: true, status: 200,
        json: async () => ({
          id: sessionId, status: done ? 'completed' : 'uploading',
          offset: serverBuf.length, size: payload.length,
          ...(done ? { result: { path: '/large/chatgpt-export.zip', name: 'chatgpt-export.zip', root: 'large', size: payload.length } } : {}),
        }),
      }
    }
    if (opts.method === 'DELETE' && url === `/api/uploads/${sessionId}`) {
      return { ok: true, status: 200, json: async () => ({ ok: true }) }
    }
    throw new Error(`unexpected fetch ${opts.method} ${url}`)
  }

  const sendChunk = async (url, blob, offset, onChunkProgress) => {
    if (offset > 0 && dropOnce) {
      dropOnce = false
      // Simulate chunk arriving on server right as the network dropped before client saw the answer!
      serverBuf = Buffer.concat([serverBuf, Buffer.from(blob)])
      throw Object.assign(new Error('Connection dropped'), { network: true })
    }
    if (offset > 16_384 && conflictOnce) {
      conflictOnce = false
      return { status: 409, parsed: { code: 'offset_mismatch', offset: serverBuf.length, size: payload.length } }
    }
    onChunkProgress(blob.length, blob.length)
    assert.equal(offset, serverBuf.length)
    serverBuf = Buffer.concat([serverBuf, Buffer.from(blob)])
    const done = serverBuf.length === payload.length
    return {
      status: 200,
      parsed: {
        id: sessionId, status: done ? 'completed' : 'uploading', offset: serverBuf.length, size: payload.length,
        ...(done ? { result: { path: '/large/chatgpt-export.zip', name: 'chatgpt-export.zip', root: 'large', size: payload.length } } : {}),
      },
    }
  }

  const handle = startResumableUpload({
    file,
    target: 'attachment',
    threadId: 't-42',
    chunkBytes: 16_384,
    fetchImpl,
    sendChunk,
    storage,
    wait: async () => {},
    onProgress: (p) => statuses.push(p.status),
  })

  const finished = await handle.promise
  assert.equal(finished.status, 'completed')
  assert.equal(crypto.createHash('sha256').update(serverBuf).digest('hex'), wantSha)
  assert.ok(statuses.includes('reconnecting'), 'entered reconnecting state on drop')
  assert.equal(statuses.at(-1), 'done')
  assert.deepEqual(loadSavedUploads(storage), [], 'cleared from localStorage on finish')

  // Simulate reload recovery: one paused upload + one upload whose final answer dropped
  saveUploadRecord({ id: '1'.repeat(32), target: 'attachment', threadId: 't-9', filename: 'paused.zip', size: 1000, offset: 400 }, storage)
  saveUploadRecord({ id: '2'.repeat(32), target: 'files', root: 'vault', folder: 'Notes', filename: 'finished.zip', size: 2000, offset: 1800 }, storage)
  const rec = await reconcileUploads({
    storage,
    fetchImpl: async (url) => {
      if (url.includes('1'.repeat(32))) return { ok: true, status: 200, json: async () => ({ id: '1'.repeat(32), status: 'uploading', offset: 600, size: 1000 }) }
      return { ok: true, status: 200, json: async () => ({ id: '2'.repeat(32), status: 'completed', offset: 2000, size: 2000, result: { root: 'large', path: 'Notes/finished.zip' } }) }
    },
  })
  assert.equal(rec.active.length, 1)
  assert.equal(rec.active[0].offset, 600)
  assert.equal(rec.completed.length, 1)
  assert.equal(rec.completed[0].result.path, 'Notes/finished.zip')
  assert.equal(loadSavedUploads(storage).length, 1)
})

test('startResumableUpload fails immediately with plain words on 507 disk full', async () => {
  const storage = memStorage()
  const file = fakeFile(Buffer.alloc(100), 'huge.zip')
  const msg = 'Not enough room on your server for this file (4.0 GB). Only 1.2 GB is free right now. Free up some space in Files and try again.'
  const handle = startResumableUpload({
    file,
    target: 'files',
    root: 'vault',
    folder: '',
    storage,
    fetchImpl: async () => ({ ok: false, status: 507, json: async () => ({ error: msg, code: 'disk_full' }) }),
  })
  await assert.rejects(handle.promise, (err) => {
    assert.equal(err.status, 507)
    assert.equal(err.message, msg)
    return true
  })
  assert.equal(storage.getItem(UPLOADS_STORAGE_KEY), null)
})

test('GB formatting, resumable caps, attachmentFileRef and sent chip rendering', () => {
  assert.equal(formatBytes(2.5 * 1024 ** 3), '2.5 GB')
  assert.equal(formatRate(12.5 * 1024 ** 2), '12.5 MB/s')
  assert.equal(formatEta(75), '1m 15s left')
  assert.equal(bytes(3 * 1024 ** 3), '3 GB')
  assert.equal(tooBig({ name: 'export.zip', size: 3 * 1024 ** 3 }, 10 << 20, 512 << 20, 'export.zip', 10 * 1024 ** 3), null)
  assert.match(tooBig({ name: 'export.zip', size: 11 * 1024 ** 3 }, 10 << 20, 512 << 20, 'export.zip', 10 * 1024 ** 3), /10 GB/)
  assert.equal(uploadRefusal({ name: 'export.zip', size: 3 * 1024 ** 3 }, { max: 10 << 20, resumableMax: 10 * 1024 ** 3, types: ['zip'] }), '')

  assert.deepEqual(
    attachmentFileRef({ root: 'large', rel_path: 'Chats/2026-12-02/export.zip', path: '/home/u/large-files/Chats/2026-12-02/export.zip' }),
    { root: 'large', path: 'Chats/2026-12-02/export.zip' },
  )
  installDom()
  const host = h('div')
  morph(host, messageFiles([{ root: 'large', rel_path: 'Chats/2026-12-02/export.zip', path: '/home/u/large-files/Chats/2026-12-02/export.zip', name: 'export.zip', size: 2.2 * 1024 ** 3, type: 'application/zip' }]))
  assert.equal(all(host, 'chip-name')[0].textContent, 'export.zip')
  assert.equal(all(host, 'chip-size')[0].textContent, '2.2 GB')

  // Large files root is preserved by rootsOf while system remains hidden.
  const roots = rootsOf({
    roots: [
      { root: 'vault', name: 'Vault' },
      { root: 'spaces', name: 'AI Spaces' },
      { root: 'large', name: 'Large files' },
      { root: 'system', name: 'System' },
    ],
  })
  assert.deepEqual(roots.map((r) => r.root), ['vault', 'spaces', 'large'])
  assert.equal(roots[2].name, 'Large files')
})
