import { installation } from './installation.js'
import { owner, setOwner } from './owner.js'
import { quoteLine } from './thread-replies.js'
import { effortFits } from './providers.js'
// Explicit preview only. Synthetic personas and vault paths; in-memory data is
// discarded on reload and never sent to the runtime or stored in the browser.
export function createThreadFixture({ modern = true } = {}) {
  if (!owner().id) setOwner({ id: 'preview-owner', name: 'You', accepts: ['preview-owner'] })
  const agents = [ { id: 'sprout', name: 'Sprout' }, { id: 'quill', name: 'Quill' }, { id: 'scout', name: 'Scout' }, { id: 'ledger', name: 'Ledger' }, { id: 'pip', name: 'Pip' } ]
  const providers = [ { id: 'claude-code', name: 'Claude', connected: true, models: [{ id: 'swift', name: 'Swift' }, { id: 'deep', name: 'Deep' }] }, { id: 'codex', name: 'ChatGPT', connected: true }, { id: 'antigravity', name: 'Gemini', connected: true, usage: null } ]
  // Each agent's work model, as its profile would say (`f.workModels.sprout = {...}`).
  const workModels = {}
  const now = () => new Date().toISOString()
  let counter = 10
  const members = agents.map((a) => ({ persona: a.id, engine: 'claude-code', ...(modern ? { model: null, effort: null, last_spoke_at: a.id === 'sprout' || a.id === 'quill' ? now() : null, busy: false } : {}) }))
  const thread = (id, title, persona, extra = {}) => ({ id, title, default: persona, members: persona ? [{ persona, engine: 'claude-code', ...(modern ? { model: null, effort: null, last_spoke_at: null, busy: false } : {}) }] : [], last: { author: persona, text: 'A little progress, and a clear next step.', at: now() }, unread: 0, pinned: false, ...(modern ? { icon: null, archived: false } : {}), created: now(), ...extra })
  const morning = thread('morning-notes', 'Morning notes', 'sprout', { pinned: true, members: structuredClone(members), unread: 2 })
  const plan = thread('a-quieter-week', 'A little room for the week', 'sprout', { members: members.slice(0, 3), unread: 2 })
  const records = new Map([morning, plan, thread('small-details', 'The small details that make a difference', 'quill'), thread('weekend', 'Somewhere new for the weekend', 'scout')].map((t) => [t.id, { thread: t,
    has_more: false, turn: null, messages: t.id === 'morning-notes' ? [
      { id: 'm1', author: 'sprout', at: now(), kind: 'bulletin', text: 'Good morning. The week’s notes are gathered, and there are two small decisions to make when you have a moment.', did: [] },
      { id: 'm2', author: 'quill', at: now(), kind: 'bulletin', text: 'The first draft is ready to read. I left a link and the one decision it needs here.', did: [] },
    ] : [
      { id: 'm1', author: owner().id, at: now(), kind: 'message', text: 'Let’s make a little room for the week. @quill could you help with the words?', did: [] },
      { id: 'm2', kind: 'system', text: 'You brought in Quill', at: now() },
      { id: 'm3', author: t.default, at: now(), kind: 'message', text: 'A calmer week starts with a short list. I’ve gathered the loose ends and put the things worth keeping in the notes.\n\n**One useful next step:** choose the one thing you want to give your best attention to. Everything else can wait its turn.', did: [{ label: 'Read the week’s notes and gathered the open questions' }, { label: 'Said: Let’s leave a little room for the unexpected.' }, { label: '↳ Gathered the open questions' }, { label: 'Grouped the loose ends into a short, workable list' }, { label: 'Added two reminders to the notes' }] },
      { id: 'm4', author: 'quill', at: now(), kind: 'message', text: 'I’m here. Let’s keep the plan light enough to use. A little clarity goes a long way.', did: [{ label: 'Reviewed the plan and simplified the next steps' }] },
    ] }]))
  const listeners = new Map(), listListeners = new Set()
  const emitRow = (id) => { const row = records.get(id)?.thread; if (row) for (const fn of listListeners) fn({ type: 'thread.changed', thread: id, summary: structuredClone(row) }) }
  const emit = (id, e) => { for (const fn of listeners.get(id) ?? []) fn(e); if (modern) emitRow(id) }
  const copy = (o) => structuredClone(o)
  function create(persona, source = null) {
    const t = thread(`new-${++counter}`, 'New thread', persona, { last: null })
    records.set(t.id, { thread: t, messages: [], has_more: false, turn: null,
      ...(source ? { draft_reply: source, ordered_submissions: true } : {}),
    })
    emitRow(t.id)
    return copy(source ? { ...t, draft_reply: source, ordered_submissions: true } : t)
  }
  const api = async (method, path, body) => {
    await new Promise((r) => setTimeout(r, 140))
    if (path.split('?')[0] === '/threads') {
      if (method === 'GET') return { threads: [...records.values()].map((r) => copy(r.thread)).filter((t) => !t.archived || path.includes('archived=1')), agents: copy(agents) }
      return create(body.persona ?? null)
    }
    if (path.split('?')[0] === '/threads/seen' && method === 'POST') {
      const marked = []
      for (const rec of records.values()) {
        if (rec.thread.unread > 0) {
          rec.thread.unread = 0
          marked.push(rec.thread.id)
          emit(rec.thread.id, { type: 'thread.changed', summary: copy(rec.thread) })
        }
      }
      return { marked: marked.length, threads: marked }
    }
    // Sample replies keep no full steps; a 404 is how a runtime says so, and the page shows each reply's `did` instead.
    if (/^\/threads\/[^/?]+\/steps\b/.test(path)) throw Object.assign(new Error('Sample threads keep no steps.'), { status: 404 })
    const match = /^\/threads\/([^/?]+)(?:\/(messages|attachments|branch))?/.exec(path)
    if (!match) return { accepted: true }
    const id = decodeURIComponent(match[1]), action = match[2], r = records.get(id)
    if (!r) throw new Error('This sample thread does not exist.')
    function sourceQuote(threadId, messageId) {
      const record = records.get(threadId), message = record?.messages.find((m) => m.id === messageId && m.kind !== 'system')
      if (!message) throw Object.assign(new Error('This earlier message is no longer available.'), { status: 404 })
      return { ...message, thread: threadId, title: record.thread.title }
    }
    if (action === 'branch') return create(body.persona, sourceQuote(id, body.message))
    if (method === 'DELETE') {
      if (r.turn) throw Object.assign(new Error('a turn is running in this thread; delete it when the turn has finished'), { status: 409 })
      records.delete(id); for (const fn of listListeners) fn({ type: 'thread.removed', thread: id }); return { deleted: true }
    }
    if (action === 'attachments') return { attachments: [{ path: `${installation().attachments}/preview/${body.name}`, name: body.name, size: body.size, type: body.type }] }
    if (action === 'messages') {
      const prior = body.submission_id && r.messages.find((m) => m.submission_id === body.submission_id)
      if (prior) return { accepted: true, message: copy(prior) }
      const source = body.reply_thread && sourceQuote(body.reply_thread, body.reply_to)
      if (source && !body.text.trim()) throw Object.assign(new Error('Write a message to open the branch.'), { status: 400 })
      if (body.reply_to && !source && !r.messages.some((m) => m.id === body.reply_to)) throw Object.assign(new Error('This earlier message is no longer available.'), { status: 404 })
      const message = { id: `m${++counter}`, author: owner().id, at: now(), kind: 'message', text: body.text, did: [], ...(body.reply_to ? { reply_to: body.reply_to } : {}), ...(body.attachments?.length ? { attachments: body.attachments.map((path) => ({ path, name: path.split('/').at(-1) })) } : {}) }
      if (body.submission_id) message.submission_id = body.submission_id
      if (source) {
        message.reply_source = source
        r.thread.branched_from = { thread: source.thread, message: source.id, reply: true }
      }
      delete r.draft_reply
      if (r.thread.title === 'New thread') r.thread.title = body.text.slice(0, 60)
      r.messages.push(message); emit(id, { type: 'message.done', message: copy(message) })
      const tagged = agents.filter((a) => body.text.toLowerCase().includes(`@${a.id}`))
      const targets = tagged.length ? tagged.map((a) => a.id) : [r.thread.default].filter(Boolean)
      for (const persona of targets) {
        if (!r.thread.members.some((m) => m.persona === persona)) {
          r.thread.members.push({ persona, engine: 'claude-code', ...(modern ? { model: null, effort: null, last_spoke_at: null, busy: false } : {}) })
          const joined = { id: `m${++counter}`, author: 'system', kind: 'system', text: `You brought in ${agents.find((a) => a.id === persona).name}` }
          r.messages.push(joined); emit(id, { type: 'member.joined', persona, engine: 'claude-code', by: owner().id }); emit(id, { type: 'message.done', message: copy(joined) })
        }
        const replyId = `m${++counter}`
        r.turn = { persona, engine: 'claude-code' }; emit(id, { type: 'turn.started', ...r.turn })
        setTimeout(() => emit(id, { type: 'turn.step', persona, label: 'Read the thread and gathered the open questions', steps: 1 }), 200)
        const text = source ? `Picking up from “${quoteLine(source)}” I’d start with one small decision, then keep the rest of the plan flexible.`
          : 'Let’s give that a little room. I’ll keep the next step small, and put anything worth keeping here.'
        const words = text.match(/\S+\s*/g)
        words.forEach((delta, i) => setTimeout(() => {
          emit(id, { type: 'message.delta', persona, text: delta, draft: words.slice(0, i + 1).join('') })
          if (i === words.length - 1) {
            const reply = { id: replyId, author: persona, at: now(), kind: 'message', text, did: [{ label: 'Read the thread and considered the next step' }] }
            r.messages.push(reply); r.thread.last = { author: persona, text, at: now() }
            r.turn = null; emit(id, { type: 'message.done', message: copy(reply) })
            emit(id, { type: 'thread.changed', summary: copy(r.thread) }); emit(id, { type: 'turn.finished', persona })
          }
        }, 600 + i * 45))
      }
      return { accepted: true, message: copy(message) }
    }
    if (method === 'PATCH') {
      if (body.draft_reply === null) delete r.draft_reply
      if (body.seen) r.thread.unread = 0
      if (Object.hasOwn(body, 'default')) r.thread.default = body.default
      for (const field of ['icon', 'pinned', 'archived']) if (Object.hasOwn(body, field)) r.thread[field] = body[field]
      // Work or personal (lib/loam_work_scope.py): the record keeps the mark; `work` is whether work-only models may run.
      if (Object.hasOwn(body, 'scope')) { r.thread.scope = body.scope; r.thread.scope_by = body.scope ? 'owner' : null; r.thread.work = body.scope === 'work' }
      for (const [persona, engine] of Object.entries(body.engine ?? body.engines ?? {})) {
        const member = r.thread.members.find((m) => m.persona === persona)
        if (!member) continue
        if ((member.engine_override ?? null) !== engine) { member.model = null; member.effort = null }
        member.engine_override = engine; member.engine = engine ?? 'claude-code'
      }
      for (const [persona, model] of Object.entries(body.model ?? {})) {
        const member = r.thread.members.find((m) => m.persona === persona)
        if (member) {
          member.model = model
          if (model) member.engine_override = member.engine
          const prov = providers.find((p) => p.id === member.engine)
          if (member.effort && !effortFits(prov, model ?? member.default_model ?? null, member.effort)) member.effort = null
        }
      }
      for (const [persona, effort] of Object.entries(body.effort ?? body.efforts ?? {})) {
        const member = r.thread.members.find((m) => m.persona === persona)
        if (!member) continue
        member.effort = effort
        if (effort) member.engine_override = member.engine
      }
      if (body.title) r.thread.title = body.title
      for (const persona of body.add ?? []) if (!r.thread.members.some((m) => m.persona === persona)) { r.thread.members.push({ persona, engine: 'claude-code', ...(modern ? { model: null, effort: null, last_spoke_at: null, busy: false } : {}) }); emit(id, { type: 'member.joined', persona, engine: 'claude-code' }) }
      if (body.remove) r.thread.members = r.thread.members.filter((m) => !body.remove.includes(m.persona))
      // As the runtime says of each member (lib/loam_work_scope.py): why its
      // own work-only pick will not run here, and its agent's work model in a work thread.
      for (const m of r.thread.members) {
        if (modern) m.engine_override ??= null
        m.refused = !r.thread.work && /^hooshcode(-[a-z]+)?\//.test(m.model ?? '') ? `This thread is not marked as work, so '${m.model}' is not used: Houshcode models are for work only. Mark the thread as work in its details, or pick another model for this member.` : null
        m.work_model = r.thread.work ? (workModels[m.persona] ?? null) : null
      }
      emit(id, { type: 'thread.changed', summary: copy(r.thread) })
      return copy(r.thread)
    }
    const params = new URL(path, 'http://fixture').searchParams
    const before = params.get('before'), limit = Number(params.get('limit') ?? 50)
    const end = before ? r.messages.findIndex((m) => m.id === before) : r.messages.length
    const wantSeen = !before && !['0', 'false'].includes(String(params.get('seen') ?? '1').toLowerCase())
    if (wantSeen && r.thread.unread > 0) {
      r.thread.unread = 0
      emit(id, { type: 'thread.changed', summary: copy(r.thread) })
    }
    return { ...copy(r), messages: copy(r.messages.slice(Math.max(0, end - limit), end)), has_more: end > limit }
  }
  return { api, agents, providers, workModels, subscribeList: modern ? (fn) => {
    fn({ type: 'threads.snapshot', threads: [...records.values()].map((r) => copy(r.thread)), agents: copy(agents) }); listListeners.add(fn); return () => listListeners.delete(fn)
  } : null, subscribe: (id, fn, after = null) => {
    const r = records.get(id)
    fn({ type: 'thread.snapshot', thread: id, turn: copy(r?.turn ?? null) })
    if (after) { const at = r.messages.findIndex((m) => m.id === after); for (const message of r.messages.slice(at + 1)) fn({ type: 'message.done', message: copy(message) }) }
    if (!listeners.has(id)) listeners.set(id, new Set())
    listeners.get(id).add(fn)
    return () => listeners.get(id).delete(fn)
  } }
}
