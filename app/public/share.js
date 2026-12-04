// Share chooser and status UI for `/_share`.
// Reads pending multi-target shares written to IndexedDB by `sw.js`, lets the
// user pick a plugin, relays the payload via same-origin POST, and redirects.

import { pickDefaultAgent, buildErrorHandoff, newSubmissionId, isUnreachableError } from './error-handoff.js'

const SHARE_DB_NAME = 'loam-share-v1'
const SHARE_DB_STORE = 'pending'

let cachedAgentInfo = null
async function loadShareAgent() {
  if (typeof navigator?.onLine === 'boolean' && !navigator.onLine) return null
  if (cachedAgentInfo) return cachedAgentInfo
  try {
    const [agentsRes, personaRes, ownerRes] = await Promise.all([
      fetch('/api/agents', { credentials: 'same-origin', cache: 'no-store' }),
      fetch('/api/system/persona', { credentials: 'same-origin', cache: 'no-store' }).catch(() => null),
      fetch('/api/owner', { credentials: 'same-origin', cache: 'no-store' }).catch(() => null),
    ])
    if (!agentsRes.ok) return null
    const agentsBody = await agentsRes.json().catch(() => null)
    const personaBody = personaRes?.ok ? await personaRes.json().catch(() => null) : null
    const ownerBody = ownerRes?.ok ? await ownerRes.json().catch(() => null) : null
    const agent = pickDefaultAgent(agentsBody?.agents ?? [], personaBody?.persona ?? null)
    if (!agent) return null
    cachedAgentInfo = { agent, version: ownerBody?.loam_version || '' }
    return cachedAgentInfo
  } catch {
    return null
  }
}

function attachShareAskButton(container, { message, surface = 'share', action = 'Sharing to Loam' }) {
  if (!container || !message || isUnreachableError({ message })) return
  loadShareAgent().then(info => {
    if (!info || !container.isConnected) return
    const btn = el('button', {
      type: 'button',
      class: 'share-link-secondary share-ask-btn',
      text: `Ask ${info.agent.name} about this`,
      onclick: async () => {
        btn.disabled = true
        btn.textContent = `Asking ${info.agent.name}…`
        try {
          const createdRes = await fetch('/api/threads', {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify({ persona: info.agent.id, title: 'Error in Share' }),
          })
          if (!createdRes.ok) throw new Error('Could not open thread')
          const created = await createdRes.json()
          const tid = created?.id ?? created?.thread?.id
          if (!tid) throw new Error('Missing thread id')
          const payload = buildErrorHandoff({ message, surface, action, page: 'Share', route: location.pathname }, { agent: info.agent, version: info.version })
          const msgRes = await fetch(`/api/threads/${encodeURIComponent(tid)}/messages`, {
            method: 'PUT',
            credentials: 'same-origin',
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify({ ...payload, submission_id: newSubmissionId() }),
          })
          if (!msgRes.ok) throw new Error('Could not send error')
          location.assign(`/threads/${encodeURIComponent(tid)}`)
        } catch {
          btn.disabled = false
          btn.textContent = `Ask ${info.agent.name} about this`
        }
      },
    })
    container.append(btn)
  })
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag)
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue
    if (k === 'class') node.className = v
    else if (k === 'text') node.textContent = v
    else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2), v)
    else node.setAttribute(k, String(v))
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue
    node.append(typeof child === 'string' ? document.createTextNode(child) : child)
  }
  return node
}

function safeSameOriginPath(value) {
  if (typeof value !== 'string' || !value.startsWith('/') || value.startsWith('//')) return false
  for (let i = 0; i < value.length; i++) {
    const c = value.charCodeAt(i)
    if (c <= 32 || value[i] === '\\') return false
  }
  const pathPart = value.split('#', 1)[0].split('?', 1)[0]
  return !pathPart.includes('//') && !pathPart.split('/').includes('..')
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

function formatBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes < 0) return ''
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

function openShareDb() {
  return new Promise((resolve, reject) => {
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

async function readPending(id) {
  const db = await openShareDb()
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(SHARE_DB_STORE, 'readonly')
      const req = tx.objectStore(SHARE_DB_STORE).get(id)
      req.onsuccess = () => resolve(req.result || null)
      req.onerror = () => reject(req.error || new Error('Could not read pending share'))
    })
  } finally {
    db.close()
  }
}

async function deletePending(id) {
  const db = await openShareDb()
  try {
    await new Promise((resolve, reject) => {
      const tx = db.transaction(SHARE_DB_STORE, 'readwrite')
      tx.objectStore(SHARE_DB_STORE).delete(id)
      tx.oncomplete = () => resolve()
      tx.onerror = () => reject(tx.error || new Error('Could not delete pending share'))
    })
  } finally {
    db.close()
  }
}

async function relayToTarget(target, record) {
  const field = target.field || 'file'
  const files = Array.isArray(record.files) ? record.files : []
  let lastData = {}

  const sendOnce = async (batch) => {
    const fd = new FormData()
    for (const file of batch) {
      fd.append(field, file, file.name || 'shared-file')
    }
    if (record.title) fd.append('title', record.title)
    if (record.text) fd.append('text', record.text)
    if (record.url) fd.append('url', record.url)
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
      throw new Error(errMsg)
    }
    lastData = data && typeof data === 'object' ? data : {}
  }

  if (files.length === 0) {
    await sendOnce([])
  } else if (target.multiple) {
    await sendOnce(files)
  } else {
    for (const file of files) {
      await sendOnce([file])
    }
  }

  return pickRedirect(target, lastData)
}

function cardHeader(title, subtitle) {
  return el('header', { class: 'share-head' },
    el('img', { class: 'share-brand-icon', src: '/icon-192.png', alt: '' }),
    el('div', {},
      el('h1', { class: 'share-title', text: title }),
      subtitle ? el('p', { class: 'share-subtitle', text: subtitle }) : null,
    ),
  )
}

function renderStatus(root, { title, subtitle, message, primaryHref = '/', primaryLabel = 'Open Loam', secondaryHref = null, secondaryLabel = null, isError = false, surface = 'share' }) {
  const actions = el('div', { class: 'share-actions' },
    secondaryHref ? el('a', { class: 'share-link-secondary', href: secondaryHref, text: secondaryLabel }) : null,
    el('a', { class: 'share-link-primary', href: primaryHref, text: primaryLabel }),
  )
  root.replaceChildren(
    el('section', { class: 'share-card' },
      cardHeader(title, subtitle),
      el('p', { class: 'share-status-body', text: message }),
      actions,
    ),
  )
  if (isError) attachShareAskButton(actions, { message: `${title}. ${message}`, surface })
}

function renderChooser(root, record) {
  const files = Array.isArray(record.files) ? record.files : []
  const targets = Array.isArray(record.targets) ? record.targets : []
  let busy = false
  let errorMsg = ''
  let activeId = null

  function draw() {
    const payloadNodes = []
    if (files.length > 0) {
      payloadNodes.push(
        el('p', { class: 'share-payload-label', text: files.length === 1 ? 'Shared file' : `${files.length} shared files` }),
        el('ul', { class: 'share-file-list' },
          ...files.map((file) => el('li', { class: 'share-file-item' },
            el('span', { class: 'share-file-name', text: file.name || 'Shared file' }),
            el('span', { class: 'share-file-meta', text: formatBytes(file.size) }),
          )),
        ),
      )
    }
    const textBits = [record.title, record.text, record.url].filter(Boolean).join(' — ')
    if (textBits) {
      if (files.length === 0) {
        payloadNodes.push(el('p', { class: 'share-payload-label', text: 'Shared note' }))
      }
      payloadNodes.push(el('p', { class: 'share-text-preview', text: textBits.slice(0, 200) }))
    }

    const targetButtons = targets.map((target) => {
      const isSending = busy && activeId === target.id
      const initial = (target.label || target.pluginId || '?').trim().charAt(0).toUpperCase()
      const iconBox = el('span', { class: 'share-target-icon', 'aria-hidden': 'true' },
        target.icon ? el('img', { src: target.icon, alt: '' }) : initial,
      )
      return el('button', {
        class: 'share-target-btn',
        type: 'button',
        disabled: busy,
        'data-target-id': target.id,
        onclick: async () => {
          if (busy) return
          busy = true
          activeId = target.id
          errorMsg = ''
          draw()
          try {
            const dest = await relayToTarget(target, record)
            await deletePending(record.id).catch(() => {})
            location.replace(dest)
          } catch (err) {
            busy = false
            activeId = null
            errorMsg = err?.message || `Could not send to ${target.label}.`
            draw()
          }
        },
      },
      iconBox,
      el('span', { class: 'share-target-copy' },
        el('span', { class: 'share-target-name', text: isSending ? `Sending to ${target.label}…` : target.label }),
        target.description ? el('span', { class: 'share-target-desc', text: target.description }) : null,
      ),
      el('span', { class: 'share-target-chevron', 'aria-hidden': 'true', text: '›' }),
      )
    })

    root.replaceChildren(
      el('section', { class: 'share-card' },
        cardHeader('Share to Loam', 'Choose where to send this'),
        payloadNodes.length > 0 ? el('div', { class: 'share-payload' }, ...payloadNodes) : null,
        el('p', { class: 'share-section-label', text: 'Send to' }),
        el('div', { class: 'share-targets', role: 'list' }, ...targetButtons),
        errorMsg ? (() => {
          const p = el('p', { class: 'share-error', role: 'alert', text: errorMsg })
          attachShareAskButton(p, { message: errorMsg, surface: 'share-chooser' })
          return p
        })() : null,
        el('div', { class: 'share-actions' },
          el('a', {
            class: 'share-link-secondary',
            href: '/',
            text: 'Cancel',
            onclick: () => { deletePending(record.id).catch(() => {}) },
          }),
        ),
      ),
    )
  }

  draw()
}

async function boot() {
  const root = document.getElementById('share-root')
  if (!root) return
  const params = new URLSearchParams(location.search)
  const id = params.get('id')
  const status = params.get('status')

  if (id) {
    try {
      const record = await readPending(id)
      if (!record || !Array.isArray(record.targets) || record.targets.length === 0) {
        return renderStatus(root, {
          title: 'Share expired',
          subtitle: 'Nothing waiting to send',
          message: 'That shared item is no longer available. Share it again from the source app.',
          isError: true,
          surface: 'share-expired',
        })
      }
      return renderChooser(root, record)
    } catch {
      return renderStatus(root, {
        title: 'Could not open share',
        subtitle: 'Storage unavailable',
        message: 'Loam could not read the shared file from browser storage. Try sharing it again.',
        isError: true,
        surface: 'share-storage',
      })
    }
  }

  if (status === 'no-target') {
    const names = params.get('names')
    const detail = names
      ? `No enabled Loam plugin accepts ${names}.`
      : 'No enabled Loam plugin accepts this file type.'
    return renderStatus(root, {
      title: 'Nothing can open this',
      subtitle: 'No matching plugin',
      message: `${detail} Turn on a plugin that handles it in Settings › Plugins, then try again.`,
      primaryHref: '/apps',
      primaryLabel: 'Open Apps',
      secondaryHref: '/',
      secondaryLabel: 'Back to Loam',
      isError: true,
      surface: 'share-no-target',
    })
  }

  if (status === 'signin') {
    return renderStatus(root, {
      title: 'Sign in first',
      subtitle: 'Loam session required',
      message: 'Open Loam and sign in, then share the file again.',
    })
  }

  if (status === 'reload') {
    return renderStatus(root, {
      title: 'Finish setting up Share',
      subtitle: 'One quick refresh',
      message: 'Open Loam once so its background worker activates, then share the file again.',
    })
  }

  if (status === 'error') {
    const target = params.get('target')
    const err = params.get('error') || 'The shared file could not be uploaded.'
    return renderStatus(root, {
      title: target ? `Could not send to ${target}` : 'Share failed',
      subtitle: 'Upload error',
      message: err,
      isError: true,
      surface: 'share-upload',
    })
  }

  if (status === 'unavailable') {
    return renderStatus(root, {
      title: 'Share unavailable',
      subtitle: 'Could not check share targets',
      message: 'Loam could not reach its share targets just now. Try sharing again in a moment.',
      isError: true,
      surface: 'share-unavailable',
    })
  }

  if (status === 'empty') {
    return renderStatus(root, {
      title: 'Nothing was shared',
      subtitle: 'Empty share payload',
      message: 'No file or link arrived with that share request.',
      isError: true,
      surface: 'share-empty',
    })
  }

  renderStatus(root, {
    title: 'Share to Loam',
    subtitle: 'Ready for Android Share',
    message: 'Share a supported file from another app and choose Loam to send it straight to a matching plugin.',
  })
}

boot()
