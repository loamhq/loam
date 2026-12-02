// Resumable chunked upload client for Loam (composer and Files).
//
// Zero DOM dependency so every state transition (chunking, progress, 409 offset
// sync, dropped-connection reconnect, disk-full 507 refusal, reload recovery)
// can be tested directly under `node --test`.

export const UPLOADS_STORAGE_KEY = 'loam-ui.resumable-uploads.v1'
export const DEFAULT_CHUNK_BYTES = 4 * 1024 * 1024
const BACKOFF_MS = [1000, 2000, 4000, 8000, 15000]

export function formatBytes(n) {
  if (!Number.isFinite(n) || n < 0) return ''
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`
  if (n < 1024 ** 3) return `${(n / (1024 * 1024)).toFixed(1)} MB`
  return `${(n / 1024 ** 3).toFixed(1)} GB`
}

export function formatRate(bytesPerSec) {
  if (!Number.isFinite(bytesPerSec) || bytesPerSec <= 0) return ''
  if (bytesPerSec < 1024 * 1024) return `${Math.max(1, Math.round(bytesPerSec / 1024))} KB/s`
  return `${(bytesPerSec / (1024 * 1024)).toFixed(1)} MB/s`
}

export function formatEta(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return ''
  if (seconds < 2) return 'almost done'
  if (seconds < 60) return `${Math.ceil(seconds)}s left`
  if (seconds < 300) {
    const m = Math.floor(seconds / 60)
    const s = Math.ceil(seconds % 60)
    return s === 60 ? `${m + 1}m left` : `${m}m ${s}s left`
  }
  if (seconds < 3600) return `${Math.round(seconds / 60)}m left`
  const h = Math.floor(seconds / 3600)
  const m = Math.round((seconds % 3600) / 60)
  return m > 0 ? `${h}h ${m}m left` : `${h}h left`
}

export function fingerprintFile(file, { target = 'attachment', root = '', folder = '', threadId = '' } = {}) {
  const name = String(file?.name ?? '')
  const size = Number.isFinite(file?.size) ? file.size : 0
  const mtime = Number.isFinite(file?.lastModified) ? file.lastModified : 0
  return [target, root, folder, threadId, name, size, mtime].join('|').slice(0, 256)
}

function getStorage(storage) {
  if (storage !== undefined) return storage
  try { return globalThis.localStorage ?? null } catch { return null }
}

export function loadSavedUploads(storage) {
  const s = getStorage(storage)
  if (!s) return []
  try {
    const raw = JSON.parse(s.getItem(UPLOADS_STORAGE_KEY) || '[]')
    return Array.isArray(raw) ? raw.filter(r => r && typeof r.id === 'string') : []
  } catch {
    return []
  }
}

function writeSavedUploads(rows, storage) {
  const s = getStorage(storage)
  if (!s) return
  try {
    if (!rows.length) s.removeItem(UPLOADS_STORAGE_KEY)
    else s.setItem(UPLOADS_STORAGE_KEY, JSON.stringify(rows.slice(0, 30)))
  } catch {}
}

export function saveUploadRecord(record, storage) {
  if (!record?.id) return
  const rows = loadSavedUploads(storage).filter(r => r.id !== record.id)
  rows.unshift({ ...record, savedAt: Date.now() })
  writeSavedUploads(rows, storage)
}

export function removeSavedUpload(id, storage) {
  if (!id) return
  const rows = loadSavedUploads(storage).filter(r => r.id !== id)
  writeSavedUploads(rows, storage)
}

// Reconcile localStorage upload records with the server on load/reload.
// Only talks to the server when localStorage has saved in-progress uploads
// (unless `always: true` is explicitly passed), avoiding noisy 403s on
// unauthenticated test loads.
export async function reconcileUploads({ fetchImpl = globalThis.fetch, storage, always = false } = {}) {
  const saved = loadSavedUploads(storage)
  if (!always && saved.length === 0) return { active: [], completed: [] }
  if (!fetchImpl) return { active: [], completed: [] }
  const active = []
  const completed = []
  const keep = []

  for (const rec of saved) {
    try {
      const res = await fetchImpl(`/api/uploads/${encodeURIComponent(rec.id)}`, {
        method: 'GET',
        credentials: 'same-origin',
        headers: { accept: 'application/json' },
      })
      if (res.status === 404 || res.status === 410) continue
      if (!res.ok) {
        keep.push(rec)
        continue
      }
      const data = await res.json().catch(() => null)
      if (!data) continue
      if (data.status === 'completed' && data.result) {
        completed.push({ ...rec, ...data })
      } else if (data.status === 'uploading') {
        const merged = {
          ...rec,
          offset: Number.isFinite(data.offset) ? data.offset : rec.offset,
          size: Number.isFinite(data.size) ? data.size : rec.size,
          destRoot: data.dest_root ?? rec.destRoot,
          destFolder: data.dest_folder ?? rec.destFolder,
          relocated: Boolean(data.relocated ?? rec.relocated),
          updatedAt: data.updated_at ?? rec.updatedAt,
        }
        keep.push(merged)
        active.push(merged)
      }
    } catch {
      // Network offline on reload: keep saved record so user can still see & resume.
      keep.push(rec)
      active.push(rec)
    }
  }

  writeSavedUploads(keep, storage)
  return { active, completed }
}

export async function cancelServerUpload(id, { fetchImpl = globalThis.fetch, storage } = {}) {
  removeSavedUpload(id, storage)
  if (!id || !fetchImpl) return
  try {
    await fetchImpl(`/api/uploads/${encodeURIComponent(id)}`, {
      method: 'DELETE',
      credentials: 'same-origin',
      headers: { accept: 'application/json' },
    })
  } catch {}
}

function errorMessage(parsed, status, fallback) {
  if (typeof parsed?.error === 'string' && parsed.error.trim()) return parsed.error.trim()
  return fallback || `The upload failed (${status}).`
}

function isFatalStatus(status) {
  return status === 400 || status === 401 || status === 403 || status === 404 || status === 413 || status === 415 || status === 507
}

function defaultSendChunk(url, blob, offset, onChunkProgress, signal) {
  const XHR = globalThis.XMLHttpRequest
  if (!XHR) {
    return globalThis.fetch(url, {
      method: 'PATCH',
      credentials: 'same-origin',
      headers: {
        'upload-offset': String(offset),
        'content-type': 'application/octet-stream',
      },
      body: blob,
      signal,
    }).then(async (res) => {
      const parsed = await res.json().catch(() => null)
      return { status: res.status, parsed }
    })
  }
  return new Promise((resolve, reject) => {
    const xhr = new XHR()
    xhr.open('PATCH', url)
    xhr.withCredentials = true
    xhr.setRequestHeader('Upload-Offset', String(offset))
    xhr.setRequestHeader('Content-Type', 'application/octet-stream')
    const abort = () => xhr.abort()
    signal?.addEventListener('abort', abort, { once: true })
    xhr.addEventListener('loadend', () => signal?.removeEventListener('abort', abort), { once: true })
    xhr.upload?.addEventListener('progress', (event) => {
      if (event.lengthComputable) onChunkProgress(event.loaded, event.total)
    })
    xhr.addEventListener('load', () => {
      let parsed = null
      try { parsed = JSON.parse(xhr.responseText || 'null') } catch {}
      resolve({ status: xhr.status, parsed })
    })
    xhr.addEventListener('error', () => reject(Object.assign(new Error('Connection dropped'), { network: true })))
    xhr.addEventListener('timeout', () => reject(Object.assign(new Error('Upload chunk timed out'), { network: true })))
    xhr.addEventListener('abort', () => reject(Object.assign(new Error('Upload cancelled'), { aborted: true })))
    xhr.send(blob)
  })
}

export function startResumableUpload({
  file,
  name = file?.name ?? 'file',
  target = 'attachment',
  root = 'vault',
  folder = '',
  threadId = null,
  resumeId = null,
  chunkBytes = DEFAULT_CHUNK_BYTES,
  onProgress = () => {},
  fetchImpl = globalThis.fetch,
  sendChunk = defaultSendChunk,
  storage,
  now = () => Date.now(),
  wait = null,
} = {}) {
  const total = Number.isFinite(file?.size) ? file.size : 0
  const fingerprint = fingerprintFile(file, { target, root: target === 'files' ? root : '', folder: target === 'files' ? folder : '', threadId: threadId ?? '' })

  let cancelled = false
  let uploadId = resumeId || null
  let currentAbort = null
  let wakeWait = null
  let rateBps = 0

  function emit(patch) {
    if (cancelled) return
    onProgress({
      id: uploadId,
      total,
      rate: rateBps,
      eta: rateBps > 0 && Number.isFinite(patch.loaded) ? Math.max(0, (total - patch.loaded) / rateBps) : null,
      ...patch,
    })
  }

  function waitForRetry(ms) {
    if (wait) return wait(ms)
    return new Promise((resolve) => {
      const done = () => {
        clearTimeout(timer)
        wakeWait = null
        globalThis.removeEventListener?.('online', done)
        globalThis.document?.removeEventListener?.('visibilitychange', onVis)
        resolve()
      }
      const onVis = () => {
        if (globalThis.document?.visibilityState === 'visible') done()
      }
      wakeWait = done
      const timer = setTimeout(done, ms)
      globalThis.addEventListener?.('online', done, { once: true })
      globalThis.document?.addEventListener?.('visibilitychange', onVis)
    })
  }

  async function initSession() {
    if (uploadId) {
      try {
        const res = await fetchImpl(`/api/uploads/${encodeURIComponent(uploadId)}`, {
          method: 'GET',
          credentials: 'same-origin',
          headers: { accept: 'application/json' },
        })
        if (res.ok) {
          const data = await res.json().catch(() => null)
          if (data && data.size === total) return data
        }
      } catch {}
      uploadId = null
    }
    const body = {
      target,
      filename: name,
      size: total,
      fingerprint,
      ...(target === 'files' ? { root, folder } : { app: 'loam-ui', thread_id: threadId }),
    }
    const res = await fetchImpl('/api/uploads', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'content-type': 'application/json', accept: 'application/json' },
      body: JSON.stringify(body),
    })
    const parsed = await res.json().catch(() => null)
    if (!res.ok) {
      throw Object.assign(new Error(errorMessage(parsed, res.status, 'Could not start the upload.')), {
        status: res.status,
        code: parsed?.code ?? null,
        fatal: isFatalStatus(res.status),
      })
    }
    return parsed
  }

  async function syncOffset(id) {
    const res = await fetchImpl(`/api/uploads/${encodeURIComponent(id)}`, {
      method: 'GET',
      credentials: 'same-origin',
      headers: { accept: 'application/json' },
    })
    const parsed = await res.json().catch(() => null)
    if (res.status === 404) {
      throw Object.assign(new Error('Upload session expired. Please try uploading again.'), { status: 404, fatal: true })
    }
    if (!res.ok) {
      throw Object.assign(new Error(errorMessage(parsed, res.status, 'Could not check upload progress.')), {
        status: res.status,
        fatal: isFatalStatus(res.status),
      })
    }
    return parsed
  }

  const promise = (async () => {
    let session = null
    let initAttempts = 0
    while (!session) {
      if (cancelled) throw Object.assign(new Error('Upload cancelled.'), { aborted: true })
      try {
        session = await initSession()
      } catch (err) {
        if (err?.aborted || err?.fatal) throw err
        const delay = BACKOFF_MS[Math.min(initAttempts, BACKOFF_MS.length - 1)]
        initAttempts += 1
        const offline = globalThis.navigator?.onLine === false
        emit({
          status: 'reconnecting',
          loaded: 0,
          offset: 0,
          attempt: initAttempts,
          message: offline ? 'Offline — waiting to reconnect' : 'Reconnecting…',
        })
        await waitForRetry(offline ? 30_000 : delay)
      }
    }

    uploadId = session.id
    const serverChunk = Number.isFinite(session.chunk_bytes) && session.chunk_bytes > 0 ? session.chunk_bytes : chunkBytes
    let offset = Number.isFinite(session.offset) ? session.offset : 0
    const metaBase = {
      id: uploadId,
      target,
      filename: session.filename ?? name,
      size: total,
      threadId: threadId ?? null,
      root: target === 'files' ? root : null,
      folder: target === 'files' ? folder : null,
      destRoot: session.dest_root ?? root,
      destFolder: session.dest_folder ?? folder,
      relocated: Boolean(session.relocated),
      large: Boolean(session.large),
      fingerprint,
    }

    if (session.status === 'completed' && session.result) {
      removeSavedUpload(uploadId, storage)
      emit({ status: 'done', loaded: total, offset: total, ...metaBase, result: session.result })
      return session
    }

    saveUploadRecord({ ...metaBase, offset }, storage)
    emit({ status: 'uploading', loaded: offset, offset, ...metaBase })

    let attempts = 0
    let needSync = false
    let sentZero = false

    while (offset < total || (total === 0 && !sentZero)) {
      if (cancelled) throw Object.assign(new Error('Upload cancelled.'), { aborted: true })

      if (needSync) {
        try {
          const synced = await syncOffset(uploadId)
          if (synced.status === 'completed' && synced.result) {
            removeSavedUpload(uploadId, storage)
            emit({ status: 'done', loaded: total, offset: total, ...metaBase, result: synced.result })
            return synced
          }
          if (Number.isFinite(synced.offset)) {
            offset = synced.offset
            saveUploadRecord({ ...metaBase, offset }, storage)
          }
          needSync = false
        } catch (err) {
          if (err?.fatal) {
            if (err.status === 404) removeSavedUpload(uploadId, storage)
            throw err
          }
          const delay = BACKOFF_MS[Math.min(attempts, BACKOFF_MS.length - 1)]
          attempts += 1
          const offline = globalThis.navigator?.onLine === false
          emit({
            status: 'reconnecting',
            loaded: offset,
            offset,
            attempt: attempts,
            ...metaBase,
            message: offline ? 'Offline — waiting to reconnect' : 'Reconnecting…',
          })
          await waitForRetry(offline ? 30_000 : delay)
          continue
        }
      }

      const end = Math.min(total, offset + serverChunk)
      const slice = total === 0 ? file.slice(0, 0) : file.slice(offset, end)
      const sliceLen = end - offset
      const startedAt = now()
      let lastTickAt = startedAt
      let lastTickLoaded = 0

      currentAbort = new AbortController()
      try {
        const { status, parsed } = await sendChunk(
          `/api/uploads/${encodeURIComponent(uploadId)}`,
          slice,
          offset,
          (chunkLoaded) => {
            const t = now()
            const dt = (t - lastTickAt) / 1000
            if (dt >= 0.25 && chunkLoaded > lastTickLoaded) {
              const inst = (chunkLoaded - lastTickLoaded) / dt
              rateBps = rateBps > 0 ? rateBps * 0.75 + inst * 0.25 : inst
              lastTickAt = t
              lastTickLoaded = chunkLoaded
            }
            emit({
              status: 'uploading',
              loaded: Math.min(total, offset + chunkLoaded),
              offset,
              ...metaBase,
            })
          },
          currentAbort.signal,
        )
        currentAbort = null

        if (status >= 200 && status < 300 && parsed) {
          attempts = 0
          sentZero = true
          const dt = Math.max(0.05, (now() - startedAt) / 1000)
          if (sliceLen > 0) {
            const inst = sliceLen / dt
            rateBps = rateBps > 0 ? rateBps * 0.75 + inst * 0.25 : inst
          }
          offset = Number.isFinite(parsed.offset) ? parsed.offset : end
          if (parsed.status === 'completed' && parsed.result) {
            removeSavedUpload(uploadId, storage)
            emit({ status: 'done', loaded: total, offset: total, ...metaBase, result: parsed.result })
            return parsed
          }
          saveUploadRecord({ ...metaBase, offset }, storage)
          emit({ status: 'uploading', loaded: offset, offset, ...metaBase })
          continue
        }

        if (status === 409 && parsed) {
          if (parsed.code === 'completed' && parsed.result) {
            removeSavedUpload(uploadId, storage)
            emit({ status: 'done', loaded: total, offset: total, ...metaBase, result: parsed.result })
            return { ...parsed, status: 'completed' }
          }
          if (Number.isFinite(parsed.offset)) {
            offset = parsed.offset
            saveUploadRecord({ ...metaBase, offset }, storage)
            if (parsed.code === 'busy') await waitForRetry(350)
            continue
          }
        }

        if (isFatalStatus(status)) {
          if (status === 404 || status === 415 || (status === 507 && offset === 0)) {
            removeSavedUpload(uploadId, storage)
          }
          throw Object.assign(new Error(errorMessage(parsed, status, 'The upload was refused.')), {
            status,
            code: parsed?.code ?? null,
            fatal: true,
          })
        }

        // Transient server error (408, 429, 502, 503, 504): sync & backoff.
        needSync = true
        const delay = BACKOFF_MS[Math.min(attempts, BACKOFF_MS.length - 1)]
        attempts += 1
        emit({
          status: 'reconnecting',
          loaded: offset,
          offset,
          attempt: attempts,
          ...metaBase,
          message: status === 503 ? 'Server updating — will resume automatically' : 'Connection interrupted — reconnecting…',
        })
        await waitForRetry(delay)
      } catch (err) {
        currentAbort = null
        if (cancelled || err?.aborted) throw Object.assign(new Error('Upload cancelled.'), { aborted: true })
        if (err?.fatal) throw err
        needSync = true
        const delay = BACKOFF_MS[Math.min(attempts, BACKOFF_MS.length - 1)]
        attempts += 1
        const offline = globalThis.navigator?.onLine === false
        emit({
          status: 'reconnecting',
          loaded: offset,
          offset,
          attempt: attempts,
          ...metaBase,
          message: offline ? 'Offline — waiting to reconnect' : 'Reconnecting…',
        })
        await waitForRetry(offline ? 30_000 : delay)
      }
    }

    // Should have completed inside the loop; fetch final status as fallback.
    const final = await syncOffset(uploadId)
    if (final.status === 'completed') removeSavedUpload(uploadId, storage)
    return final
  })()

  return {
    promise,
    get id() { return uploadId },
    resumeNow() {
      wakeWait?.()
    },
    cancel() {
      if (cancelled) return
      cancelled = true
      currentAbort?.abort()
      wakeWait?.()
      if (uploadId) cancelServerUpload(uploadId, { fetchImpl, storage })
    },
  }
}
