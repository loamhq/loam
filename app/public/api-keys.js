// Settings › Connections › API keys: by provider, entered once (2026-11-18).
//
// The one place a person goes for keys. Each provider (OpenAI, Google,
// and any a plugin declares) holds one shared key; every plugin that
// declared that provider in its PLUGIN.md uses it, unless the person gives
// that plugin a different key of its own. The host checks a key before it is
// kept and never sends one back: the page sees whether a key is set, where it
// came from, its last check, and at most the last four characters.
//
// A pasted value lives in its field until the form is sent, and the field is
// cleared before the request goes. Nothing here persists a value.
import { h, icon } from './ui.js'
import { providerMark } from './marks.js'
import { formatDate } from './time.js'

// The marks the API keys draw: the OpenAI knot is the Codex mark's own path, so
// it is that mark; the rest are drawn as their first letter on the tile.
const MARK = { openai: 'codex', google: 'gemini' }
const SPARK = 'M12 1.5c.35 5.6 4.9 10.15 10.5 10.5-5.6.35-10.15 4.9-10.5 10.5C11.65 16.9 7.1 12.35 1.5 12 7.1 11.65 11.65 7.1 12 1.5z'
// Eight-ray burst for Fireworks AI (24-unit monochrome path, fill=currentColor).
const BURST = 'M12 1.5 13.8 8.2 19.4 4.6 15.8 10.2 22.5 12 15.8 13.8 19.4 19.4 13.8 15.8 12 22.5 10.2 15.8 4.6 19.4 8.2 13.8 1.5 12 8.2 10.2 4.6 4.6 10.2 8.2Z'

function mark(id, size = 20) {
  if (id === 'google' || id === 'fireworks') {
    const ns = 'http://www.w3.org/2000/svg', root = document.createElementNS(ns, 'svg'), path = document.createElementNS(ns, 'path')
    for (const [k, v] of Object.entries({ width: size, height: size, viewBox: '0 0 24 24', fill: 'currentColor', 'aria-hidden': 'true', class: 'mark', 'data-mark': id })) root.setAttribute(k, v)
    path.setAttribute('d', id === 'google' ? SPARK : BURST)
    root.append(path)
    return root
  }
  return providerMark(MARK[id] ?? id, size, (id[0] ?? '?').toUpperCase())
}

export function names(list) {
  return list.length < 2 ? list.join('') : `${list.slice(0, -1).join(', ')} and ${list.at(-1)}`
}

function safeHttps(raw) {
  if (typeof raw !== 'string' || !raw) return null
  try { const u = new URL(raw); return u.protocol === 'https:' ? u.href : null } catch { return null }
}

// One line under a provider's name in the list.
export function providerLine(p) {
  const core = (p.core_users ?? []).map(u => u.name)
  const users = [...core, ...p.plugins.map(u => u.name)]
  const needs = p.plugins.filter(u => u.on && !u.has_key && !u.optional).map(u => u.name)
  if (!p.set) return needs.length ? `No key · ${names(needs)} needs one` : users.length ? `No key · for ${names(users)}` : 'No key'
  const failed = p.checked && p.checked.ok === false
  const head = failed ? 'Key refused when last checked' : p.source === 'box' ? 'Set on this server' : 'Key saved'
  const subject = !failed && typeof p.checked?.subject === 'string' && p.checked.subject.trim() ? p.checked.subject.trim() : null
  return [head, subject, users.length ? names(users) : null].filter(Boolean).join(' · ')
}

// Whether the Connections row should carry the "needs you" dot.
export function providerWarn(p) {
  return Boolean((p.set && p.checked?.ok === false) || p.plugins.some(u => u.on && !u.has_key && !u.optional))
}

export function createApiKeys({ api, changed = () => {}, openPlugin = null, openProvider = null, onChange = null }) {
  const st = { list: null, loading: false, error: '', busy: '', message: '', failure: '', editing: null, plugin: null, provider: null,
    project: null, projectName: '', projectFeedback: false, loadedFiles: {} }
  let loadedAt = 0

  async function load(force = false) {
    if (st.loading || (!force && st.list && Date.now() - loadedAt < 15000)) return
    st.loading = true; changed()
    try { st.list = (await api('GET', '/keys')).providers ?? []; st.error = ''; loadedAt = Date.now() }
    catch (e) { st.error = [404, 405].includes(e.status) ? 'This server does not hold shared keys yet. Update Loam to use API keys.' : e.message }
    finally { st.loading = false; changed() }
  }

  function keep(answer) {
    if (answer?.id && st.list) st.list = st.list.map(p => p.id === answer.id ? answer : p)
  }

  async function act(slot, method, path, body, done, project = false) {
    if (st.busy) return
    st.projectFeedback = project
    st.busy = slot; st.failure = ''; st.message = ''; changed()
    try {
      const out = await api(method, path, body)
      keep(out)
      st.message = done(out) ?? ''
      st.editing = null; st.plugin = null
      if (project) st.project = null
      onChange?.(out)
    } catch (e) { st.failure = e.body?.error || e.message }
    finally { st.busy = ''; changed() }
  }

  // The values of a key form, read and cleared before anything is sent.
  function take(form) {
    const values = {}
    for (const input of form.querySelectorAll('.keys-input')) {
      if (input.value.trim()) values[input.getAttribute('data-field')] = input.value
      input.value = ''
      const id = input.getAttribute('id')
      if (id && st.loadedFiles[id]) delete st.loadedFiles[id]
    }
    return values
  }

  const emptyMessage = p => p.fields.some(f => f.format === 'json')
    ? 'Paste the JSON or choose a .json file first.'
    : 'Paste the key first.'

  const save = (p, form) => {
    const values = take(form)
    if (!Object.keys(values).length) { st.failure = emptyMessage(p); changed(); return }
    return act(`save:${p.id}`, 'PUT', `/keys/${encodeURIComponent(p.id)}`, { values }, out => out.checked?.why ?? 'Saved.')
  }
  const saveOwn = (p, u, form) => {
    const values = take(form)
    if (!Object.keys(values).length) { st.failure = emptyMessage(p); changed(); return }
    return act(`own:${u.id}`, 'PUT', `/keys/${encodeURIComponent(p.id)}/plugins/${encodeURIComponent(u.id)}`, { values }, () => `${u.name} now uses its own key.`)
  }
  const useShared = (p, u) => act(`shared:${u.id}`, 'DELETE', `/keys/${encodeURIComponent(p.id)}/plugins/${encodeURIComponent(u.id)}`, undefined, () => `${u.name} uses the shared key again.`)
  const recheck = p => act(`check:${p.id}`, 'POST', `/keys/${encodeURIComponent(p.id)}/check`, {}, out => out.checked?.why ?? '')
  const forget = p => act(`forget:${p.id}`, 'DELETE', `/keys/${encodeURIComponent(p.id)}`, undefined, out => out.set ? 'Forgotten here. The key set on this server is still used.' : 'Key forgotten.')

  function openProject(id, name = '') {
    st.project = id; st.projectName = name
    st.message = ''; st.failure = ''; st.projectFeedback = true
    changed()
  }

  function saveProject(provider, form) {
    const name = st.projectName.trim().toLowerCase()
    const token = form.elements.projectToken
    const value = token.value.trim()
    token.value = ''
    return act('project:save', 'PUT', `/keys/${encodeURIComponent(provider.id)}/projects/${encodeURIComponent(name)}`, { value }, () => `Key saved for ${name}.`, true)
  }

  const forgetProject = (provider, name) => act('project:forget', 'DELETE', `/keys/${encodeURIComponent(provider.id)}/projects/${encodeURIComponent(name)}`, undefined, () => `Key forgotten for ${name}.`, true)

  function fields(p, prefix, busy) {
    return p.fields.map(f => {
      const id = `${prefix}-${f.name}`
      const labelText = p.fields.length > 1 || f.label !== 'API key' ? `${f.label}${f.optional ? ' (optional)' : ''}` : 'API key'
      if (f.format === 'json') {
        const fileId = `${id}-file`
        const loaded = st.loadedFiles[id] || ''
        const pickFile = async e => {
          const input = e.currentTarget
          const file = input.files?.[0]
          input.value = ''
          if (!file) return
          if (typeof file.size === 'number' && file.size > 32768) {
            st.failure = 'That file is too large (at most 8 KB of JSON).'
            delete st.loadedFiles[id]
            changed()
            return
          }
          try {
            const raw = await file.text()
            const fieldWrap = input.parentNode?.parentNode
            const target = fieldWrap?.querySelector?.('.keys-input') ?? document.getElementById?.(id)
            if (target) target.value = raw
            st.loadedFiles[id] = file.name || 'client.json'
            st.failure = ''
            changed()
          } catch {
            st.failure = 'Could not read that file.'
            delete st.loadedFiles[id]
            changed()
          }
        }
        return h('div', { class: 'keys-field', key: f.name },
          h('label', { class: 'keys-field-label', for: id, text: labelText }),
          h('textarea', { class: 'field-input keys-input keys-json-input', rows: '4', 'data-field': f.name, id,
            autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false',
            placeholder: 'Paste the JSON here, or choose a .json file below',
            'aria-label': `${p.name} ${f.label}`, disabled: busy,
            oninput: () => { if (st.loadedFiles[id]) { delete st.loadedFiles[id]; changed() } } }),
          h('div', { class: 'keys-upload-row' },
            h('input', { class: 'keys-file-input', type: 'file', id: fileId, accept: '.json,application/json',
              disabled: busy, onchange: pickFile }),
            h('button', { class: 'pillbtn secondary keys-upload-btn', type: 'button', disabled: busy,
              text: 'Choose .json file', onclick: e => {
                const fileInput = e.currentTarget.parentNode?.querySelector?.('.keys-file-input') ?? document.getElementById?.(fileId)
                fileInput?.click?.()
              } }),
            loaded ? h('span', { class: 'note keys-upload-name', text: `Loaded ${loaded} — click Save key` }) : null))
      }
      return h('label', { class: 'keys-field', key: f.name },
        h('span', { class: 'keys-field-label', text: labelText }),
        h('input', { class: 'field-input keys-input', type: f.secret === false ? 'text' : 'password', 'data-field': f.name, id,
          autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', placeholder: f.secret === false ? (p.shown?.[f.name] ?? '') : 'Paste a key',
          'aria-label': `${p.name} ${f.label}`, disabled: busy }))
    })
  }

  function keyForm(p, { own = null } = {}) {
    const slot = own ? `own:${own.id}` : `save:${p.id}`, busy = st.busy === slot
    return h('form', { class: 'keys-form', onsubmit: e => { e.preventDefault(); own ? saveOwn(p, own, e.currentTarget) : save(p, e.currentTarget) } },
      ...fields(p, own ? `key-${p.id}-${own.id}` : `key-${p.id}`, Boolean(st.busy)),
      h('div', { class: 'keys-actions' },
        h('button', { class: 'pillbtn primary', type: 'submit', disabled: Boolean(st.busy), text: busy ? 'Checking…' : 'Save key' }),
        (own ? st.plugin === own.id : st.editing === p.id) ? h('button', { class: 'pillbtn', type: 'button', disabled: Boolean(st.busy), text: 'Cancel',
          onclick: () => { st.editing = null; st.plugin = null; st.failure = ''; st.loadedFiles = {}; changed() } }) : null,
        !own && p.where ? h('a', { class: 'quietlink keys-where', href: p.where, target: '_blank', rel: 'noopener noreferrer' }, 'Get a key', icon.external(12)) : null))
  }

  function status(p) {
    if (!p.set) return 'No key yet.'
    const shown = Object.values(p.shown ?? {}).filter(v => v && v !== 'set')
    const where = p.source === 'box' ? 'Set on this server' : 'Saved'
    const subject = p.checked?.ok !== false && typeof p.checked?.subject === 'string' && p.checked.subject.trim() ? p.checked.subject.trim() : null
    return [where, subject, ...shown].filter(Boolean).join(' · ')
  }

  function checkedLine(rec) {
    if (!rec?.why) return null
    const when = rec.at ? formatDate(rec.at, { month: 'short', day: 'numeric' }) : null
    return h('p', { class: `note keys-check${rec.ok ? '' : ' warn'}`, text: when ? `${rec.why} · ${when}` : rec.why })
  }

  function checkLink(rec, cls = 'pillbtn primary keys-link') {
    if (!rec?.ok || !rec.link?.label) return null
    const href = safeHttps(rec.link.href)
    if (!href) return null
    return h('a', { class: cls, href, target: '_blank', rel: 'noopener noreferrer' }, rec.link.label, icon.external(12))
  }

  function usedBy(p) {
    const coreUsers = Array.isArray(p.core_users) ? p.core_users : []
    if (!coreUsers.length && !p.plugins.length) return h('p', { class: 'note keys-unused', text: 'No plugin uses this key yet. A plugin that needs it will say so before you install it.' })
    return h('section', { class: 'keys-users', 'aria-label': 'Used by' },
      h('h3', { class: 'kicker', text: 'Used by' }),
      h('div', { class: 'rows' },
        ...coreUsers.map(u => h('button', {
          class: 'setrow keys-core-user', type: 'button', key: `core:${u.id}`,
          onclick: () => openProvider?.(u.id),
        },
          h('div', { class: 'setrow-who' },
            h('div', { class: 'setrow-title', text: u.name }),
            h('div', { class: 'setrow-sub', text: u.why || 'AI provider' })),
          h('span', { class: `keys-badge${!p.set ? ' none' : ''}`, text: p.set ? 'Ready' : 'No key' }),
          openProvider ? icon.chevronRight(10) : null)),
        ...p.plugins.map(u => {
          const open = st.plugin === u.id, own = u.uses === 'own'
          return h('div', { class: `keys-user${open ? ' open' : ''}`, key: u.id },
            h('button', { class: 'setrow', type: 'button', 'aria-expanded': String(open), onclick: () => { st.plugin = open ? null : u.id; st.failure = ''; st.message = ''; changed() } },
              h('div', { class: 'setrow-who' },
                h('div', { class: 'setrow-title', text: u.name }),
                h('div', { class: 'setrow-sub', text: u.why || (u.on ? 'On' : 'Off') })),
              h('span', { class: `keys-badge${own ? ' own' : ''}${!u.has_key ? ' none' : ''}`, text: !u.has_key ? 'No key' : own ? 'Its own key' : 'Shared key' }),
              icon.chevronDown(12)),
            open ? h('div', { class: 'keys-user-detail' },
              u.shared_only ? h('p', { class: 'note', text: 'The shared key connects the personal project. Add a project key to connect another project.' })
                : own ? h('p', { class: 'note', text: `${u.name} uses a key of its own, not the shared one.` })
                : h('p', { class: 'note', text: `${u.name} uses the shared ${p.name} key. Give it a different key to keep its use apart.` }),
              checkedLine(u.checked),
              checkLink(u.checked, 'quietlink keys-link'),
              u.shared_only ? null : keyForm(p, { own: u }),
              own ? h('button', { class: 'pillbtn', type: 'button', disabled: Boolean(st.busy), text: st.busy === `shared:${u.id}` ? 'Switching…' : 'Use the shared key', onclick: () => useShared(p, u) }) : null,
              openPlugin ? h('button', { class: 'quietlink', type: 'button', text: `${u.name} settings`, onclick: () => openPlugin(u.id) }) : null) : null)
        })),
      coreUsers.length && !p.plugins.length
        ? h('p', { class: 'note keys-unused', text: 'Plugins that declare this key can share it too.' })
        : null)
  }

  function projectForm(provider, existing = false) {
    const busy = Boolean(st.busy)
    return h('form', { class: 'keys-form', onsubmit: e => { e.preventDefault(); saveProject(provider, e.currentTarget) } },
      existing ? null : h('label', { class: 'keys-field' },
        h('span', { class: 'keys-field-label', text: 'Project name' }),
        h('input', { class: 'field-input', name: 'projectName', value: st.projectName, maxlength: 48,
          pattern: '[A-Za-z0-9][A-Za-z0-9\\-]{0,47}', placeholder: 'e.g. work',
          oninput: e => { st.projectName = e.currentTarget.value },
          required: true, disabled: busy, autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false' })),
      h('label', { class: 'keys-field' },
        h('span', { class: 'keys-field-label', text: 'Project API token' }),
        h('input', { class: 'field-input', type: 'password', name: 'projectToken',
          required: true, disabled: busy, autocomplete: 'off', placeholder: 'Paste a token' })),
      h('div', { class: 'keys-actions' },
        h('button', { class: 'pillbtn primary', type: 'submit', disabled: busy, text: st.busy === 'project:save' ? 'Checking…' : 'Save project key' }),
        h('button', { class: 'pillbtn', type: 'button', disabled: busy, text: 'Cancel', onclick: () => openProject(null) }),
        existing ? h('button', { class: 'pillbtn', type: 'button', disabled: busy, text: st.busy === 'project:forget' ? 'Forgetting…' : 'Forget key', onclick: () => forgetProject(provider, st.project) }) : null))
  }

  function projectKeys(provider) {
    const { projects } = provider
    const adding = st.project === ''
    return h('section', { class: 'keys-users', 'aria-label': 'Project keys' },
      h('h3', { class: 'kicker', text: 'Project keys' }),
      h('div', { class: 'card keys-card' },
        h('p', { class: 'note', text: `Save a separate token for each additional ${provider.name} project. Agents use its project name.` }),
        projects.length ? h('div', { class: 'rows' }, ...projects.map(project => {
          const open = st.project === project.id
          return h('div', { class: `keys-user${open ? ' open' : ''}`, key: project.id },
            h('button', { class: 'setrow', type: 'button', disabled: Boolean(st.busy), 'aria-expanded': String(open),
              onclick: () => openProject(open ? null : project.id, project.id) },
            h('div', { class: 'setrow-who' }, h('div', { class: 'setrow-title', text: project.id })),
            h('span', { class: 'keys-badge', text: 'Key saved' }), icon.chevronDown(12)),
            open ? h('div', { class: 'keys-user-detail' }, checkedLine(project.checked), projectForm(provider, true)) : null)
        })) : null,
        adding ? projectForm(provider) : h('div', { class: 'keys-actions' },
          h('button', { class: 'pillbtn secondary', type: 'button', disabled: Boolean(st.busy), text: 'Add project', onclick: () => openProject('') })),
        st.projectFeedback && st.message ? h('p', { class: 'note keys-done', role: 'status', text: st.message }) : null,
        st.projectFeedback && st.failure ? h('p', { class: 'note warn', role: 'alert', text: st.failure }) : null))
  }

  function detail(p, { back }) {
    const editing = !p.set || st.editing === p.id
    return [back,
      h('div', { class: 'provider-hero keys-hero' },
        h('div', { class: `icon-tile glyph keys-mark ${p.id}` }, mark(p.id)),
        h('div', { class: 'sheet-head' },
          h('div', { class: 'display sheet-title', role: 'heading', 'aria-level': '2', tabindex: '-1', text: p.name }),
          h('div', { class: 'note', text: p.projects ? `Personal project · ${status(p)}` : status(p) }))),
      h('section', { class: 'card keys-card', 'aria-label': p.projects ? 'Personal project key' : `${p.name} key` },
        editing ? keyForm(p) : [
          h('div', { class: 'keys-checkrow' },
            checkedLine(p.checked) ?? h('p', { class: 'note keys-check', text: p.source === 'box' ? 'Set in this server’s own settings file.' : 'Not checked yet.' }),
            p.checks ? h('button', { class: 'quietlink keys-recheck', type: 'button', disabled: Boolean(st.busy), text: st.busy === `check:${p.id}` ? 'Checking…' : 'Check again', onclick: () => recheck(p) }) : null),
          h('div', { class: 'keys-actions' },
            checkLink(p.checked),
            h('button', { class: 'pillbtn secondary', type: 'button', disabled: Boolean(st.busy), text: 'Replace key', onclick: () => { st.editing = p.id; st.failure = ''; st.message = ''; changed() } }),
            p.source === 'saved' ? h('button', { class: 'pillbtn', type: 'button', disabled: Boolean(st.busy), text: st.busy === `forget:${p.id}` ? 'Forgetting…' : 'Forget', onclick: () => forget(p) }) : null)],
        p.note ? h('p', { class: 'note keys-note', text: p.note }) : null,
        p.refused?.why && p.refused.why !== p.checked?.why && editing ? h('p', { class: 'note warn', text: p.refused.why }) : null,
        !st.projectFeedback && st.message ? h('p', { class: 'note keys-done', role: 'status', text: st.message }) : null,
        !st.projectFeedback && st.failure ? h('p', { class: 'note warn', role: 'alert', text: st.failure }) : null),
      p.projects ? projectKeys(p) : null,
      usedBy(p)]
  }

  // `provider` set: that provider's page; else the list.
  function view({ provider = null, back = null, open = () => {}, head = null }) {
    if (!st.list && !st.loading && !st.error) load()
    if (provider) {
      const p = st.list?.find(item => item.id === provider)
      if (p) return detail(p, { back })
      return [back, h('p', { class: 'reason', text: st.loading || !st.list ? 'Reading keys…' : 'This server no longer lists that provider.' })]
    }
    return [head,
      st.error ? h('p', { class: 'reason', role: 'alert', text: st.error }) : null,
      st.list ? h('div', { class: 'rows keys-list' }, ...st.list.map(p => h('button', { class: 'setrow', type: 'button', key: p.id, onclick: () => { st.editing = null; st.plugin = null; st.project = null; st.failure = ''; st.message = ''; st.loadedFiles = {}; open(p.id) } },
        h('div', { class: `icon-tile glyph keys-mark ${p.id}` }, mark(p.id)),
        h('div', { class: 'setrow-who' }, h('div', { class: 'setrow-title', text: p.name }), h('div', { class: 'setrow-sub', text: providerLine(p) })),
        providerWarn(p) ? h('span', { class: 'navdot', title: 'Needs you' }) : null,
        icon.chevronRight(10)))) : st.error ? null : h('p', { class: 'note', role: 'status', text: 'Reading keys…' }),
      st.list ? h('p', { class: 'footnote keys-foot', text: 'Keys stay on this server. Each goes only to the providers and plugins that asked for it, and nobody can read one back. Your agents can save one for you.' }) : null]
  }

  return { st, load, view, warn: () => (st.list ?? []).some(providerWarn), summary: () => {
    if (!st.list) return 'API keys for your plugins'
    const saved = st.list.filter(p => p.set).length
    return saved ? `${saved} ${saved === 1 ? 'key' : 'keys'}` : 'API keys for your plugins'
  } }
}
