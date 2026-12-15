import { readThreadList, readThreadRecord } from './thread-record.js'

const LIST = 'loam.chats.launch.v1'
const TAILS = 'loam.chats.tails.v1'
const draftKey = id => `loam.chats.draft.v1.${id}`
const DAY = 86400000

function read(key) {
  try { return JSON.parse(localStorage.getItem(key)) } catch { return null }
}
function write(key, value) {
  try {
    if (value == null) localStorage.removeItem(key)
    else localStorage.setItem(key, JSON.stringify(value))
  } catch { /* Unavailable storage never prevents reading or composing. */ }
}
function current(value) { return value && Date.now() - value.at < DAY }

// These are small, expendable first views. The first successful host reads
// always replace them; drafts are separate and survive beyond this window.
export function readLocalListing() {
  const entry = read(LIST)
  try { return current(entry) ? readThreadList(entry.body) : null } catch { return null }
}
export function keepLocalListing({ threads, agents }) {
  write(LIST, { at: Date.now(), body: { threads: threads.slice(0, 100), agents } })
}
export function readLocalTail(id) {
  const entry = tails().find(entry => entry.body?.thread?.id === id)
  try { return entry ? readThreadRecord(entry.body, id) : null } catch { return null }
}
function tails() {
  const rows = read(TAILS)
  return Array.isArray(rows) ? rows.filter(current) : []
}
export function keepLocalTail({ thread, messages, has_more }) {
  const others = tails().filter(entry => entry.body?.thread?.id !== thread.id)
  const body = { thread, messages: messages.slice(-12).map(({ steps, viewKey, ...message }) => message),
    has_more: has_more || messages.length > 12, turn: null }
  while (body.messages.length && JSON.stringify(body).length > 48000) {
    body.messages.shift(); body.has_more = true
  }
  write(TAILS, body.messages.length ? [{ at: Date.now(), body }, ...others.slice(0, 4)] : others)
}
export function forgetLocalTail(id) { write(TAILS, tails().filter(entry => entry.body?.thread?.id !== id)) }
export function clearLocalThreads() { write(LIST, null); write(TAILS, null) }
export function readLocalDraft(id) {
  const value = read(draftKey(id))
  return typeof value?.text === 'string' && Array.isArray(value.attachments) ? value : null
}
export function keepLocalDraft(id, value) { write(draftKey(id), value) }
