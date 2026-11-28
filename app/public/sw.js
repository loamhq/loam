// Loam service worker — installability plus Web Share Target relay.
//
// Deliberately no page/asset cache: this page is a window onto a session that
// runs on the host, and a stale shell serving a stale transcript would be worse
// than no page at all. Only POST /_share is intercepted so Android WebAPK share
// payloads (which can arrive with Origin: null) are relayed via same-origin
// fetch to the matching enabled plugin(s).

const SW_VERSION = 'loam-sw-2'
const SHARE_ACTION = '/_share'
const SHARE_DB_NAME = 'loam-share-v1'
const SHARE_DB_STORE = 'pending'
const SHARE_TTL_MS = 15 * 60 * 1000

self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()))

function safeSameOriginPath(value) {
  if (typeof value !== 'string' || !value.startsWith('/') || value.startsWith('//')) return false
  for (let i = 0; i < value.length; i++) {
    const c = value.charCodeAt(i)
    if (c <= 32 || value[i] === '\\') return false
  }
  const pathPart = value.split('#', 1)[0].split('?', 1)[0]
  return !pathPart.includes('//') && !pathPart.split('/').includes('..')
}

function redirect303(pathOrUrl) {
  const dest = safeSameOriginPath(pathOrUrl) ? pathOrUrl : '/'
  return Response.redirect(new URL(dest, self.location.origin).href, 303)
}

function lookupPath(obj, dotted) {
  let cur = obj
  for (const part of dotted.split('.')) {
    if (cur == null || typeof cur !== 'object') return undefined
    cur = cur[part]
  }
  return cur
}

function resolveTemplate(template, data) {
  if (typeof template !== 'string' || !template) return '/'
  const rendered = template.replace(/\{([A-Za-z0-9_.-]+)\}/g, (_, key) => {
    const val = lookupPath(data, key)
    if (val === undefined || val === null) return ''
    return encodeURIComponent(String(val))
  })
  return safeSameOriginPath(rendered) ? rendered : '/'
}

function pickRedirect(target, responseData) {
  if (responseData && typeof responseData.redirect === 'string' && safeSameOriginPath(responseData.redirect)) {
    return responseData.redirect
  }
  return resolveTemplate(target.redirect || `/x/${encodeURIComponent(target.pluginId)}/`, responseData || {})
}

function fileMatchesToken(file, rawToken) {
  const token = String(rawToken || '').trim().toLowerCase()
  if (!token) return false
  const name = String(file?.name || '').toLowerCase()
  const type = String(file?.type || '').split(';', 1)[0].trim().toLowerCase()
  if (token === '*/*') return true
  if (token.startsWith('.')) return name.endsWith(token)
  if (token.endsWith('/*')) return type.startsWith(token.slice(0, -1))
  return type === token
}

function matchShareTargets(targets, payload) {
  if (!Array.isArray(targets)) return []
  const files = payload.files || []
  if (files.length > 0) {
    return targets.filter((target) => {
      const accept = Array.isArray(target?.accept) ? target.accept : []
      if (accept.length === 0) return false
      return files.every((file) => accept.some((token) => fileMatchesToken(file, token)))
    })
  }
  if (payload.title || payload.text || payload.url) {
    return targets.filter((target) => target?.acceptsText === true)
  }
  return []
}

function appendTextFields(fd, payload) {
  if (payload.title) fd.append('title', payload.title)
  if (payload.text) fd.append('text', payload.text)
  if (payload.url) fd.append('url', payload.url)
}

async function relayToTarget(target, payload) {
  const field = target.field || 'file'
  const files = payload.files || []
  let lastData = {}

  const sendOnce = async (batch) => {
    const fd = new FormData()
    for (const file of batch) {
      fd.append(field, file, file.name || 'shared-file')
    }
    appendTextFields(fd, payload)
    const res = await fetch(target.endpoint, {
      method: 'POST',
      body: fd,
      credentials: 'same-origin',
    })
    const ctype = (res.headers.get('content-type') || '').toLowerCase()
    const data = ctype.includes('json') ? await res.json().catch(() => ({})) : {}
    if (!res.ok) {
      const errMsg = typeof data?.error === 'string' && data.error.trim()
        ? data.error.trim()
        : `Upload failed (${res.status})`
      return { ok: false, status: res.status, error: errMsg }
    }
    lastData = data && typeof data === 'object' ? data : {}
    return { ok: true, data: lastData }
  }

  if (files.length === 0) {
    const res = await sendOnce([])
    if (!res.ok) return res
  } else if (target.multiple) {
    const res = await sendOnce(files)
    if (!res.ok) return res
  } else {
    for (const file of files) {
      const res = await sendOnce([file])
      if (!res.ok) return res
    }
  }

  return { ok: true, redirect: pickRedirect(target, lastData), data: lastData }
}

function openShareDb() {
  return new Promise((resolve, reject) => {
    if (typeof indexedDB === 'undefined') {
      reject(new Error('IndexedDB unavailable'))
      return
    }
    const req = indexedDB.open(SHARE_DB_NAME, 1)
    req.onupgradeneeded = () => {
      const db = req.result
      if (!db.objectStoreNames.contains(SHARE_DB_STORE)) {
        db.createObjectStore(SHARE_DB_STORE, { keyPath: 'id' })
      }
    }
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error || new Error('Could not open share store'))
  })
}

async function savePendingShare(record) {
  const db = await openShareDb()
  try {
    await new Promise((resolve, reject) => {
      const tx = db.transaction(SHARE_DB_STORE, 'readwrite')
      const store = tx.objectStore(SHARE_DB_STORE)
      const cutoff = Date.now() - SHARE_TTL_MS
      const cursorReq = store.openCursor()
      cursorReq.onsuccess = () => {
        const cursor = cursorReq.result
        if (cursor) {
          if (!cursor.value?.createdAt || cursor.value.createdAt < cutoff) {
            cursor.delete()
          }
          cursor.continue()
        }
      }
      store.put(record)
      tx.oncomplete = () => resolve()
      tx.onerror = () => reject(tx.error || new Error('Could not save pending share'))
    })
  } finally {
    db.close()
  }
}

function makeShareId() {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `s-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

async function handleShare(request) {
  try {
    const form = await request.formData()
    const files = []
    for (const [, value] of form.entries()) {
      if (value && typeof value !== 'string') {
        files.push(value)
      }
    }
    const readStr = (key) => {
      const v = form.get(key)
      return typeof v === 'string' ? v.trim() : ''
    }
    const payload = {
      files,
      title: readStr('title'),
      text: readStr('text'),
      url: readStr('url'),
    }

    if (payload.files.length === 0 && !payload.title && !payload.text && !payload.url) {
      return redirect303(`${SHARE_ACTION}?status=empty`)
    }

    const targetsRes = await fetch('/api/share-targets', {
      credentials: 'same-origin',
      cache: 'no-store',
    })
    const ctype = (targetsRes.headers.get('content-type') || '').toLowerCase()
    if (targetsRes.status === 401 || targetsRes.status === 403 || targetsRes.redirected || !ctype.includes('json')) {
      return redirect303(`${SHARE_ACTION}?status=signin`)
    }
    if (!targetsRes.ok) {
      return redirect303(`${SHARE_ACTION}?status=unavailable`)
    }
    const body = await targetsRes.json().catch(() => ({}))
    const targets = Array.isArray(body?.targets) ? body.targets : []
    const matches = matchShareTargets(targets, payload)

    if (matches.length === 0) {
      const names = payload.files.map((f) => f.name).filter(Boolean).slice(0, 3)
      const q = new URLSearchParams({ status: 'no-target' })
      if (names.length > 0) q.set('names', names.join(', '))
      return redirect303(`${SHARE_ACTION}?${q.toString()}`)
    }

    if (matches.length === 1) {
      const target = matches[0]
      const result = await relayToTarget(target, payload)
      if (result.ok) {
        return redirect303(result.redirect)
      }
      if (target.errorRedirect) {
        return redirect303(resolveTemplate(target.errorRedirect, { error: result.error }))
      }
      const q = new URLSearchParams({
        status: 'error',
        target: target.label || target.pluginId,
        error: result.error,
      })
      return redirect303(`${SHARE_ACTION}?${q.toString()}`)
    }

    // Multiple plugins match: hand the payload to the chooser page via IndexedDB.
    const id = makeShareId()
    try {
      await savePendingShare({
        id,
        createdAt: Date.now(),
        files: payload.files,
        title: payload.title,
        text: payload.text,
        url: payload.url,
        targets: matches,
      })
      return redirect303(`${SHARE_ACTION}?id=${encodeURIComponent(id)}`)
    } catch {
      // If IndexedDB is unavailable, fall back to the first matching plugin
      // rather than dropping the shared file.
      const fallback = await relayToTarget(matches[0], payload)
      if (fallback.ok) return redirect303(fallback.redirect)
      const q = new URLSearchParams({
        status: 'error',
        target: matches[0].label || matches[0].pluginId,
        error: fallback.error,
      })
      return redirect303(`${SHARE_ACTION}?${q.toString()}`)
    }
  } catch (err) {
    const q = new URLSearchParams({
      status: 'error',
      error: String(err?.message || 'Could not receive the shared item.'),
    })
    return redirect303(`${SHARE_ACTION}?${q.toString()}`)
  }
}

self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'POST') return
  let url
  try {
    url = new URL(event.request.url)
  } catch {
    return
  }
  if (url.origin !== self.location.origin || url.pathname !== SHARE_ACTION) return
  event.respondWith(handleShare(event.request))
})

// Exposed only when evaluated in a test sandbox; inert in browser workers.
if (typeof globalThis !== 'undefined' && globalThis.__LOAM_SW_TEST__) {
  globalThis.__LOAM_SW_EXPORTS__ = {
    SW_VERSION,
    SHARE_ACTION,
    fileMatchesToken,
    matchShareTargets,
    resolveTemplate,
    pickRedirect,
    relayToTarget,
    handleShare,
  }
}
