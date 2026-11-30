import { h } from './ui.js'
import { formatDate } from './time.js'

const DEVICE_ID_KEY = 'loam-ui.notifications.deviceId'
const PRESENCE_REFRESH_MS = 25000

export const NOTIFICATION_LEVELS = [
  {
    id: 'everything',
    label: 'Everything',
    description: 'Every reply or finished update from an agent, plus anything an agent pings you about directly.',
  },
  {
    id: 'agents',
    label: 'Up to my agents',
    description: 'Your agents decide what’s worth a buzz. Tell them what you want to hear about.',
  },
  {
    id: 'off',
    label: 'Off',
    description: 'No notifications on any device.',
  },
]

export function normalizeLevel(level) {
  if (level === 'needs_owner') return 'agents'
  return NOTIFICATION_LEVELS.some((o) => o.id === level) ? level : 'everything'
}

export function isIosDevice(nav = globalThis.navigator) {
  if (!nav) return false
  const ua = String(nav.userAgent || '')
  if (/iPhone|iPad|iPod/i.test(ua)) return true
  const platform = String(nav.platform || '')
  const touchPoints = Number(nav.maxTouchPoints || 0)
  return platform === 'MacIntel' && touchPoints > 1
}

export function isStandaloneDisplay(win = globalThis) {
  if (win?.navigator?.standalone === true) return true
  try {
    return Boolean(win?.matchMedia?.('(display-mode: standalone)')?.matches)
  } catch {
    return false
  }
}

export function detectDeviceLabel(nav = globalThis.navigator) {
  const ua = String(nav?.userAgent || '')
  const platform = String(nav?.userAgentData?.platform || nav?.platform || '')
  let os = ''
  if (/iPhone/i.test(ua)) os = 'iPhone'
  else if (/iPad/i.test(ua) || (platform === 'MacIntel' && Number(nav?.maxTouchPoints || 0) > 1)) os = 'iPad'
  else if (/Android/i.test(ua) || /Android/i.test(platform)) os = 'Android'
  else if (/Mac OS X|Macintosh|macOS/i.test(ua) || /macOS|Mac/i.test(platform)) os = 'macOS'
  else if (/Windows/i.test(ua) || /Windows/i.test(platform)) os = 'Windows'
  else if (/CrOS/i.test(ua)) os = 'ChromeOS'
  else if (/Linux/i.test(ua) || /Linux/i.test(platform)) os = 'Linux'

  let browser = ''
  if (/Edg\//i.test(ua) || /EdgA\//i.test(ua) || /EdgiOS\//i.test(ua)) browser = 'Edge'
  else if (/Firefox\/|FxiOS\//i.test(ua)) browser = 'Firefox'
  else if (/OPR\/|Opera/i.test(ua)) browser = 'Opera'
  else if (/CriOS\//i.test(ua) || (/Chrome\//i.test(ua) && !/Chromium\//i.test(ua))) browser = 'Chrome'
  else if (/Chromium\//i.test(ua)) browser = 'Chromium'
  else if (/Safari\//i.test(ua)) browser = 'Safari'

  if (browser && os) return `${browser} on ${os}`
  if (os) return os
  if (browser) return browser
  return 'This device'
}

export function urlBase64ToUint8Array(base64String) {
  const value = String(base64String || '').trim()
  const padded = value + '='.repeat((4 - (value.length % 4)) % 4)
  const raw = atob(padded.replace(/-/g, '+').replace(/_/g, '/'))
  const bytes = new Uint8Array(raw.length)
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i)
  return bytes
}

export function uint8ArrayToUrlBase64(bytes) {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes)
  let bin = ''
  for (let i = 0; i < arr.length; i++) bin += String.fromCharCode(arr[i])
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

export async function hashEndpoint(endpoint, cryptoObj = globalThis.crypto) {
  if (typeof endpoint !== 'string' || !endpoint) return null
  if (!cryptoObj?.subtle?.digest) return null
  try {
    const data = new TextEncoder().encode(endpoint)
    const digest = await cryptoObj.subtle.digest('SHA-256', data)
    return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0')).join('').slice(0, 24)
  } catch {
    return null
  }
}

function readStoredDeviceId(storage) {
  try {
    return storage?.getItem?.(DEVICE_ID_KEY) || null
  } catch {
    return null
  }
}

function writeStoredDeviceId(storage, id) {
  try {
    if (id) storage?.setItem?.(DEVICE_ID_KEY, id)
    else storage?.removeItem?.(DEVICE_ID_KEY)
  } catch {}
}

function levelLabel(level) {
  const norm = normalizeLevel(level)
  return NOTIFICATION_LEVELS.find((o) => o.id === norm)?.label ?? 'Everything'
}

function deviceAddedDate(value) {
  if (!value) return null
  const ms = Date.parse(value)
  if (!Number.isFinite(ms) || new Date(ms).getFullYear() < 2000) return null
  return formatDate(value)
}

export function createNotifications({
  api,
  changed,
  win = globalThis,
  storage = (() => { try { return globalThis.localStorage } catch { return null } })(),
  now = Date.now,
} = {}) {
  const st = {
    loaded: false,
    loading: false,
    level: 'everything',
    vapidPublicKey: null,
    devices: [],
    currentEndpointHash: null,
    storedDeviceId: readStoredDeviceId(storage),
    permission: 'default',
    iosNeedsInstall: false,
    supported: false,
    busy: '',
    error: '',
  }

  let lastPresenceKey = null
  let lastPresenceAt = 0
  let presenceTimer = null
  let latestThreads = []

  function detectEnvironment() {
    const nav = win?.navigator
    const ios = isIosDevice(nav)
    const standalone = isStandaloneDisplay(win)
    st.iosNeedsInstall = ios && !standalone
    const hasSw = Boolean(nav && 'serviceWorker' in nav)
    const hasPush = Boolean(win && 'PushManager' in win)
    const hasNotif = Boolean(win && 'Notification' in win)
    st.supported = hasSw && hasPush && hasNotif
    st.permission = hasNotif ? String(win.Notification.permission || 'default') : 'unsupported'
  }

  async function currentSubscription() {
    const sw = win?.navigator?.serviceWorker
    if (!sw) return null
    try {
      const reg = (await sw.getRegistration?.('/sw.js')) || (await sw.getRegistration?.())
      if (!reg?.pushManager?.getSubscription) return null
      return await reg.pushManager.getSubscription()
    } catch {
      return null
    }
  }

  async function inspectCurrentSubscription() {
    const sub = await currentSubscription()
    if (!sub?.endpoint) {
      st.currentEndpointHash = null
      return null
    }
    const hVal = await hashEndpoint(sub.endpoint, win?.crypto)
    st.currentEndpointHash = hVal
    return sub
  }

  function currentDevice() {
    if (st.currentEndpointHash) {
      const byHash = st.devices.find((d) => d.endpoint_hash === st.currentEndpointHash)
      if (byHash) return byHash
    }
    if (st.storedDeviceId) {
      const byId = st.devices.find((d) => d.id === st.storedDeviceId)
      if (byId) return byId
    }
    return null
  }

  function isThisDevice(device) {
    if (!device) return false
    if (st.currentEndpointHash) return device.endpoint_hash === st.currentEndpointHash
    return Boolean(st.storedDeviceId && device.id === st.storedDeviceId)
  }

  function applyServerState(data) {
    if (!data || typeof data !== 'object') return
    if (typeof data.level === 'string') st.level = normalizeLevel(data.level)
    if (typeof data.vapid_public_key === 'string') st.vapidPublicKey = data.vapid_public_key
    if (Array.isArray(data.devices)) st.devices = data.devices
    st.loaded = true
    const mine = currentDevice()
    if (mine) {
      st.storedDeviceId = mine.id
      writeStoredDeviceId(storage, mine.id)
    } else if (st.storedDeviceId && !st.devices.some((d) => d.id === st.storedDeviceId)) {
      st.storedDeviceId = null
      writeStoredDeviceId(storage, null)
    }
  }

  async function load({ quiet = false } = {}) {
    detectEnvironment()
    if (st.loading) return
    st.loading = true
    if (!quiet) st.error = ''
    try {
      const [data] = await Promise.all([
        api('GET', '/settings/notifications'),
        inspectCurrentSubscription(),
      ])
      applyServerState(data)
    } catch (e) {
      if (!quiet) st.error = e?.body?.error || e?.message || 'Notifications couldn’t be loaded.'
    } finally {
      st.loading = false
      changed()
    }
  }

  async function initPresence(getThreads) {
    detectEnvironment()
    await inspectCurrentSubscription()
    if (st.currentEndpointHash && typeof getThreads === 'function') {
      syncPresence(getThreads(), { force: true })
    }
  }

  function sendPresence(threads, { keepalive = false } = {}) {
    const epHash = st.currentEndpointHash
    if (!epHash) return
    const payload = { endpoint_hash: epHash, threads }
    if (keepalive && typeof win?.fetch === 'function') {
      win.fetch('/api/notifications/presence', {
        method: 'POST',
        credentials: 'same-origin',
        keepalive: true,
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(payload),
      }).catch(() => {})
      return
    }
    api('POST', '/notifications/presence', payload).catch(() => {})
  }

  function syncPresence(threads, { keepalive = false, force = false } = {}) {
    const list = Array.isArray(threads) ? [...new Set(threads.filter((t) => typeof t === 'string' && t))].sort() : []
    latestThreads = list
    if (!st.currentEndpointHash) return
    const key = list.join(',')
    const ts = now()
    if (!force && key === lastPresenceKey && (list.length === 0 || ts - lastPresenceAt < PRESENCE_REFRESH_MS)) {
      return
    }
    lastPresenceKey = key
    lastPresenceAt = ts
    sendPresence(list, { keepalive })
    if (presenceTimer) { clearInterval(presenceTimer); presenceTimer = null }
    if (list.length > 0 && typeof setInterval === 'function') {
      presenceTimer = setInterval(() => {
        if (!st.currentEndpointHash || latestThreads.length === 0) {
          clearInterval(presenceTimer)
          presenceTimer = null
          return
        }
        lastPresenceAt = now()
        sendPresence(latestThreads)
      }, PRESENCE_REFRESH_MS)
    }
  }

  function stopPresence() {
    if (presenceTimer) { clearInterval(presenceTimer); presenceTimer = null }
    if (st.currentEndpointHash && lastPresenceKey) {
      lastPresenceKey = ''
      sendPresence([], { keepalive: true })
    }
  }

  async function enableThisDevice() {
    if (st.busy) return
    detectEnvironment()
    if (st.iosNeedsInstall || !st.supported) return
    st.busy = 'enable'
    st.error = ''
    changed()
    try {
      if (!st.vapidPublicKey) {
        const data = await api('GET', '/settings/notifications')
        applyServerState(data)
      }
      if (!st.vapidPublicKey) {
        throw new Error('This server has no push key configured yet.')
      }
      const perm = await win.Notification.requestPermission()
      st.permission = String(perm || 'default')
      if (perm !== 'granted') {
        st.error = perm === 'denied'
          ? 'Notifications are blocked in your browser settings.'
          : 'Notification permission wasn’t granted.'
        return
      }
      const sw = win.navigator.serviceWorker
      let reg = (await sw.getRegistration?.('/sw.js')) || (await sw.getRegistration?.())
      if (!reg) reg = await sw.register('/sw.js')
      if (sw.ready) reg = await sw.ready
      let sub = await reg.pushManager.getSubscription()
      if (sub?.options?.applicationServerKey) {
        const existingKey = uint8ArrayToUrlBase64(sub.options.applicationServerKey)
        if (existingKey && existingKey !== st.vapidPublicKey) {
          await sub.unsubscribe().catch(() => {})
          sub = null
        }
      }
      if (!sub) {
        sub = await reg.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: urlBase64ToUint8Array(st.vapidPublicKey),
        })
      }
      const raw = typeof sub.toJSON === 'function' ? sub.toJSON() : sub
      if (!raw?.endpoint || !raw?.keys?.p256dh || !raw?.keys?.auth) {
        throw new Error('The browser returned an incomplete push subscription.')
      }
      const label = detectDeviceLabel(win.navigator)
      const res = await api('POST', '/notifications/subscriptions', {
        endpoint: raw.endpoint,
        keys: { p256dh: raw.keys.p256dh, auth: raw.keys.auth },
        label,
        origin: win.location?.origin || '',
      })
      st.currentEndpointHash = res?.device?.endpoint_hash || (await hashEndpoint(raw.endpoint, win?.crypto))
      if (res?.device?.id) {
        st.storedDeviceId = res.device.id
        writeStoredDeviceId(storage, res.device.id)
      }
      applyServerState(res)
      if (latestThreads.length > 0) syncPresence(latestThreads, { force: true })
    } catch (e) {
      st.error = e?.body?.error || e?.message || 'Couldn’t turn on notifications for this device.'
    } finally {
      st.busy = ''
      changed()
    }
  }

  async function setLevel(level) {
    const next = normalizeLevel(level)
    if (st.busy || st.level === next) return
    const prev = st.level
    st.level = next
    st.busy = 'level'
    st.error = ''
    changed()
    try {
      const data = await api('PATCH', '/settings/notifications', { level: next })
      applyServerState(data)
    } catch (e) {
      st.level = prev
      st.error = e?.body?.error || e?.message || 'Couldn’t save notification level.'
    } finally {
      st.busy = ''
      changed()
    }
  }

  async function toggleDevice(id, enabled) {
    if (st.busy) return
    st.busy = `device:${id}`
    st.error = ''
    changed()
    try {
      const data = await api('PATCH', `/notifications/devices/${encodeURIComponent(id)}`, { enabled })
      applyServerState(data)
    } catch (e) {
      st.error = e?.body?.error || e?.message || 'Couldn’t update this device.'
    } finally {
      st.busy = ''
      changed()
    }
  }

  async function removeDevice(id) {
    if (st.busy) return
    const target = st.devices.find((d) => d.id === id)
    const removingSelf = isThisDevice(target)
    st.busy = `remove:${id}`
    st.error = ''
    changed()
    try {
      const data = await api('DELETE', `/notifications/devices/${encodeURIComponent(id)}`)
      if (removingSelf) {
        stopPresence()
        const sub = await currentSubscription()
        await sub?.unsubscribe?.().catch(() => {})
        st.currentEndpointHash = null
        st.storedDeviceId = null
        writeStoredDeviceId(storage, null)
      }
      applyServerState(data)
    } catch (e) {
      st.error = e?.body?.error || e?.message || 'Couldn’t remove this device.'
    } finally {
      st.busy = ''
      changed()
    }
  }

  function summary() {
    if (!st.loaded) return 'Devices and level'
    if (st.level === 'off') return 'Off'
    const onCount = st.devices.filter((d) => d.enabled).length
    if (onCount === 0) return st.devices.length ? 'Off on all devices' : 'Not on yet'
    return `${onCount} ${onCount === 1 ? 'device' : 'devices'} · ${levelLabel(st.level)}`
  }

  function thisDeviceCard() {
    if (st.iosNeedsInstall) {
      return h('section', { class: 'card notifications-card notifications-ios-card', 'aria-labelledby': 'notifications-ios' },
        h('h3', { id: 'notifications-ios', text: 'Add Loam to your Home Screen first' }),
        h('p', { text: 'On iPhone and iPad, notifications only work after Loam is added to your Home Screen. Tap Share, choose Add to Home Screen, and open Loam from there.' }))
    }
    if (!st.supported) {
      return h('section', { class: 'card notifications-card', 'aria-labelledby': 'notifications-unsupported' },
        h('h3', { id: 'notifications-unsupported', text: 'Not supported in this browser' }),
        h('p', { text: 'This browser doesn’t support push notifications.' }))
    }
    if (st.permission === 'denied') {
      return h('section', { class: 'card notifications-card', 'aria-labelledby': 'notifications-blocked' },
        h('h3', { id: 'notifications-blocked', text: 'Notifications are blocked' }),
        h('p', { text: 'Allow notifications for this site in your browser’s settings, then come back here to turn them on.' }))
    }
    if (currentDevice()) return null
    return h('section', { class: 'card notifications-card', 'aria-labelledby': 'notifications-this-device' },
      h('h3', { id: 'notifications-this-device', text: 'This device' }),
      h('p', { text: 'Get push notifications on this device for agent replies and updates.' }),
      h('div', { class: 'notifications-actions' },
        h('button', {
          class: 'pillbtn primary',
          type: 'button',
          disabled: st.busy === 'enable',
          text: st.busy === 'enable' ? 'Turning on…' : 'Turn on for this device',
          onclick: () => enableThisDevice(),
        })))
  }

  function devicesCard() {
    if (!st.devices.length) return null
    return h('section', { class: 'card notifications-card', 'aria-labelledby': 'notifications-devices' },
      h('h3', { class: 'kicker', id: 'notifications-devices', text: 'Devices' }),
      h('ul', { class: 'notifications-device-list', 'aria-label': 'Devices' }, ...st.devices.map((device) => {
        const mine = isThisDevice(device)
        const added = deviceAddedDate(device.created_at)
        const sub = [
          mine ? 'This device' : null,
          device.enabled ? 'On' : 'Off',
          added ? `Added ${added}` : null,
        ].filter(Boolean).join(' · ')
        const busy = st.busy === `device:${device.id}` || st.busy === `remove:${device.id}`
        return h('li', { class: 'notifications-device-item', key: device.id },
          h('div', { class: 'notifications-device-who' },
            h('div', { class: 'notifications-device-name', text: device.label }),
            h('div', { class: 'note', text: sub })),
          h('div', { class: 'notifications-device-controls' },
            h('button', {
              class: 'schedule-switch',
              type: 'button',
              role: 'switch',
              'aria-label': `Notifications on ${device.label}`,
              'aria-checked': String(Boolean(device.enabled)),
              'aria-disabled': String(busy),
              disabled: busy,
              onclick: () => toggleDevice(device.id, !device.enabled),
            }, h('span', { 'aria-hidden': 'true' })),
            h('button', {
              class: 'pillbtn notifications-remove',
              type: 'button',
              disabled: busy,
              'aria-label': `Remove ${device.label}`,
              text: 'Remove',
              onclick: () => removeDevice(device.id),
            })))
      })))
  }

  function levelCard() {
    const active = normalizeLevel(st.level)
    const busy = st.busy === 'level'
    const onKeyDown = (event, idx) => {
      const len = NOTIFICATION_LEVELS.length
      let next = null
      if (event.key === 'ArrowDown' || event.key === 'ArrowRight') next = (idx + 1) % len
      else if (event.key === 'ArrowUp' || event.key === 'ArrowLeft') next = (idx - 1 + len) % len
      if (next === null) return
      event.preventDefault()
      const opt = NOTIFICATION_LEVELS[next]
      setLevel(opt.id)
      const list = event.currentTarget?.parentElement
      const buttons = list?.querySelectorAll?.('.notifications-level-opt')
      buttons?.[next]?.focus?.()
    }
    return h('section', { class: 'card notifications-card notifications-level-card', 'aria-labelledby': 'notifications-level' },
      h('h3', { class: 'kicker', id: 'notifications-level', text: 'Level' }),
      h('p', { class: 'note', text: 'Applies to all your devices.' }),
      h('div', { class: 'notifications-levels', role: 'radiogroup', 'aria-labelledby': 'notifications-level' },
        ...NOTIFICATION_LEVELS.map((opt, idx) => {
          const selected = active === opt.id
          return h('button', {
            key: opt.id,
            type: 'button',
            role: 'radio',
            class: `notifications-level-opt${selected ? ' on' : ''}`,
            'aria-checked': String(selected),
            tabindex: selected ? '0' : '-1',
            disabled: busy,
            onclick: () => setLevel(opt.id),
            onkeydown: (event) => onKeyDown(event, idx),
          },
            h('span', { class: `notifications-radio${selected ? ' on' : ''}`, 'aria-hidden': 'true' }),
            h('span', { class: 'notifications-level-text' },
              h('span', { class: 'notifications-level-label', text: opt.label }),
              h('span', { class: 'notifications-level-desc', text: opt.description })))
        })))
  }

  function view({ back = true, settingsBack, settingsHead } = {}) {
    detectEnvironment()
    if (!st.loaded && !st.loading) load()
    return [
      back ? settingsBack('Settings', 'root') : null,
      settingsHead('Notifications'),
      st.error ? h('p', { class: 'note warn', role: 'alert', text: st.error }) : null,
      h('div', { class: 'notifications-sections' },
        thisDeviceCard(),
        devicesCard(),
        levelCard()),
    ]
  }

  return {
    st,
    detectEnvironment,
    inspectCurrentSubscription,
    load,
    initPresence,
    syncPresence,
    stopPresence,
    enableThisDevice,
    setLevel,
    toggleDevice,
    removeDevice,
    summary,
    view,
  }
}
