import { h } from './ui.js'
import { formatDateTime } from './time.js'
import { askAgentButton } from './error-handoff.js'

export const updateInProgress = run => ['starting', 'running'].includes(run?.outcome)
const outcomes = { starting: 'Getting ready…', running: 'Updating Loam…', applied: 'Update finished', 'rolled-back': 'Previous version restored', refused: 'Nothing changed', failed: 'The update couldn’t finish', interrupted: 'The update was interrupted' }
const changeKeys = check => ['added', 'changed', 'removed'].filter(key => check?.changes?.[key]?.length)

export function createUpdate({ api, changed, onWhatsNew = null, reload = () => location.reload(), later = setTimeout, cancel = clearTimeout }) {
  const st = { data: null, busy: false, operation: null, error: '', autoBusy: false, autoError: '', refusal: null, review: null, reconnecting: false, confirmRollback: false, detailsOpen: false }
  let timer = null, disposed = false, reloaded = false
  function stop() { disposed = true; cancel(timer); timer = null }
  function follow() {
    cancel(timer)
    if (!disposed && updateInProgress(st.data?.run)) timer = later(poll, 2000)
  }
  function settle(run) {
    st.data = { ...st.data, run, running: updateInProgress(run) }
    if (run.outcome === 'refused') { st.refusal = run.refusal; st.review = run.refusal?.code === 'library-edits' ? run.refusal.library : null }
    if (run.outcome === 'applied' && !reloaded) { reloaded = true; changed(); reload(); return }
    if (!updateInProgress(run)) refresh().catch(() => {})
    follow()
  }
  async function poll() {
    if (disposed) return
    try {
      const run = await api('GET', '/update/progress')
      if (disposed) return
      st.reconnecting = false; st.error = ''; settle(run)
    } catch {
      if (disposed) return
      // The broker and then the web half can restart during an update. Its
      // durable progress is authoritative; a dropped connection is not failure.
      st.reconnecting = true; follow()
    }
    changed()
  }
  async function refresh() {
    const data = await api('GET', '/update')
    if (disposed) return
    st.data = data; follow(); changed()
  }
  async function check() {
    if (st.busy || updateInProgress(st.data?.run)) return
    disposed = false; st.operation = 'check'; st.busy = true; st.error = ''; st.refusal = null; st.review = null; changed()
    try {
      await refresh()
      if (!disposed && !updateInProgress(st.data?.run)) st.data = await api('POST', '/update/check', {})
      if (!disposed) follow()
    } catch (e) {
      if (!disposed) st.error = [404, 405].includes(e.status) ? 'Updates will be available when Loam’s update service is ready.' : e.message
    } finally { st.busy = false; changed() }
  }
  async function setAuto(on) {
    if (st.autoBusy || updateInProgress(st.data?.run)) return
    disposed = false; st.autoBusy = true; st.autoError = ''; changed()
    try {
      const data = await api('PATCH', '/update', { auto_update: Boolean(on) })
      if (disposed) return
      st.data = data; follow()
    } catch (e) {
      if (!disposed) st.autoError = e.message || 'Could not save automatic update setting.'
    } finally { st.autoBusy = false; changed() }
  }
  async function begin(action, accept = false) {
    if (st.busy || updateInProgress(st.data?.run)) return
    st.operation = action; st.busy = true; st.error = ''; st.refusal = null; st.confirmRollback = false; changed()
    try {
      const body = action === 'apply' ? { ...(st.data?.check?.latest?.version ? { to: st.data.check.latest.version } : {}), ...(accept ? { accept_library_edits: true } : {}) } : {}
      const answer = await api('POST', `/update/${action}`, body)
      if (disposed) return
      st.review = null; settle(answer.run)
    } catch (e) {
      st.error = e.message; st.refusal = e.body?.refusal ?? null
      st.review = st.refusal?.code === 'library-edits' ? st.refusal.library : null
    } finally { st.busy = false; changed() }
  }
  const button = (text, onclick, primary = false, disabled = false, extra = '') => h('button', { class: `${primary ? 'primary' : 'pillbtn'}${extra ? ` ${extra}` : ''}`, type: 'button', text, disabled, onclick })
  function view() {
    const data = st.data, check = data?.check, run = data?.run, active = updateInProgress(run), locked = active || st.busy
    const autoOn = data?.auto_update !== false
    const auto = data?.auto ?? null
    const paused = auto?.paused && auto.status === 'paused' ? auto.paused : null
    const deferred = autoOn && auto?.deferred && auto.status === 'deferred' ? auto.deferred : null
    const library = st.review ?? (check?.library?.any ? check.library : null)
    const noVersion = check?.error?.code === 'no-version' || (data && !data.current?.version)
    const development = data?.current?.kind === 'development'
    const localCommits = data?.current?.local_commits
    const localDetails = [Number.isInteger(localCommits) ? `${localCommits} local commit${localCommits === 1 ? '' : 's'}` : null, data?.current?.branch || (!development || data?.current?.version ? data?.current?.kind : null)].filter(Boolean).join(' · ')
    const refusal = st.refusal ?? (run?.outcome === 'refused' ? run.refusal : null) ?? check?.blocked
    const problem = st.error || refusal?.message || (check?.error?.code !== 'no-version' ? check?.error?.message : '')
    const checkedAt = check?.checked_at ? formatDateTime(check.checked_at) : ''
    const lastUpdated = data?.last_updated?.at ? formatDateTime(data.last_updated.at) : ''
    const signing = data?.current?.signing ?? null
    const signingChecked = signing?.checked === true
    const signingText = signing
      ? (signing.checked === false
          ? 'Releases are not signed yet, so Loam installs them as published.'
          : signing.message || '')
      : ''
    const summaryText = noVersion
      ? 'No numbered release is installed yet. You can keep using Loam as usual.'
      : check?.blocked?.code === 'signature'
        ? 'The latest release could not be verified. Nothing was changed.'
        : check?.available && check?.latest?.version
          ? (deferred && deferred.version === check.latest.version
              ? `Loam ${check.latest.version} is ready and waiting for a quiet moment to install.`
              : paused && paused.version === check.latest.version
                ? `Automatic updates paused on Loam ${check.latest.version}. You can review or retry below.`
                : autoOn
                  ? `Loam ${check.latest.version} is ready — scheduled to install overnight while idle, or update now below.`
                  : `Loam ${check.latest.version} is available to install manually below.`)
          : check?.latest && !check?.error
            ? (checkedAt ? `Up to date · Last checked ${checkedAt}` : 'Up to date')
            : checkedAt
              ? `Last checked ${checkedAt}`
              : autoOn
                ? (signingChecked
                    ? 'Verified releases install automatically overnight while Loam is idle.'
                    : 'New releases install automatically overnight while Loam is idle.')
                : 'Automatic updates are off. Check and update manually whenever you like.'
    const metaParts = [
      check?.available && checkedAt ? `Last checked ${checkedAt}` : null,
      lastUpdated ? `${data.last_updated.automatic ? 'Last updated automatically' : 'Last updated'}${data.last_updated.version ? ` to ${data.last_updated.version}` : ''} · ${lastUpdated}` : null,
    ].filter(Boolean)
    const autoSub = !autoOn
      ? 'Off. Loam still checks for releases so you can update manually whenever you’re ready.'
      : deferred
        ? `Waiting for a quiet moment to install Loam ${deferred.version || 'the next release'} without interrupting active work.`
        : (signingChecked
            ? 'Install verified releases overnight while Loam is idle. Active chats, jobs, wakes and crons are never interrupted.'
            : 'Install new releases overnight while Loam is idle. Active chats, jobs, wakes and crons are never interrupted.')
    const pausedNote = paused ? {
      title: `Automatic update paused on Loam ${paused.version || 'latest'}`,
      body: [
        paused.message && paused.message !== problem ? paused.message : null,
        'Loam will not retry this version automatically. A newer release or updating manually clears this.',
      ].filter(Boolean).join(' '),
    } : null
    const releaseNote = autoOn
      ? (deferred && deferred.version === check?.latest?.version
          ? 'Automatic update is waiting for a quiet moment, or you can update now. After the update, your agent will tell you what’s new.'
          : paused && paused.version === check?.latest?.version
            ? 'Automatic update paused on this version. You can still update manually when ready. After the update, your agent will tell you what’s new.'
            : 'Scheduled to install automatically overnight while idle, or you can update now. After the update, your agent will tell you what’s new.')
      : 'After the update, your agent will tell you what’s new.'
    return h('div', { class: 'update-control' },
      h('section', { class: 'card update-version' }, h('p', { class: 'kicker', text: 'Your Loam' }),
        h('div', { class: 'display update-number', text: data?.current?.version ? `Version ${data.current.version}` : development ? 'Development build' : data ? 'Growing towards our first release' : st.busy ? 'Checking your version…' : 'Version unavailable' }),
        h('p', { class: 'note update-summary', text: summaryText }),
        metaParts.length ? h('p', { class: 'note update-meta', text: metaParts.join(' · ') }) : null,
        data?.current?.kind && data.current.kind !== 'stock' && localDetails ? h('p', { class: 'note', text: localDetails }) : null,
        signingText ? h('p', { class: 'note update-signing', text: signingText }) : null,
        h('div', { class: 'update-version-actions' },
          button(st.busy && st.operation === 'check' ? 'Checking…' : 'Check for updates', checkUpdate, false, locked, 'account-action'),
          onWhatsNew ? button('See what’s new', onWhatsNew, false, false, 'account-action') : null)),
      h('section', { class: 'rows update-auto', 'aria-label': 'Automatic updates' },
        h('div', { class: 'setrow update-auto-row' },
          h('div', { class: 'setrow-who' },
            h('div', { class: 'setrow-title', id: 'update-auto-label', text: 'Automatic updates' }),
            h('div', { class: 'setrow-sub', id: 'update-auto-sub', text: autoSub })),
          h('button', {
            type: 'button',
            class: 'schedule-switch',
            role: 'switch',
            'aria-labelledby': 'update-auto-label',
            'aria-describedby': 'update-auto-sub',
            'aria-checked': String(autoOn),
            disabled: st.autoBusy || active || !data,
            onclick: () => setAuto(!autoOn),
          }, h('span', { 'aria-hidden': 'true' }))),
        pausedNote ? h('div', { class: 'setrow update-auto-note', role: 'status' },
          h('div', { class: 'setrow-who' },
            h('div', { class: 'setrow-title', text: pausedNote.title }),
            h('div', { class: 'setrow-sub' }, pausedNote.body, ' ', askAgentButton({ message: `${pausedNote.title}. ${pausedNote.body}`, surface: 'settings-update-paused', page: 'Settings › About Loam', inThread: false, variant: 'inline' })))) : null,
        st.autoError ? h('div', { class: 'setrow update-auto-error', role: 'alert' },
          h('div', { class: 'setrow-who' },
            h('div', { class: 'setrow-sub', text: st.autoError }))) : null),
      st.busy && st.operation !== 'check' ? h('p', { role: 'status', text: st.operation === 'rollback' ? 'Starting the rollback…' : 'Starting the update…' }) : null,
      check?.latest && !active && (check.available || check.blocked?.code === 'signature') ? h('section', { class: 'card update-release' },
        // A release whose signature does not verify (lib/loam_signing.py) is
        // never offered as ready: the refusal below says why.
        h('h3', { text: check.blocked?.code === 'signature' ? `Loam ${check.latest.version} could not be verified` : `Loam ${check.latest.version} is ready` }),
        // A release that changes nothing in System/Loam drew the heading and
        // "Files included in this release:" over an empty list (the first-day
        // walk, 2026-11-16). The release notes go to the person's agent.
        check.available && check.blocked?.code !== 'signature' ? [h('p', { class: 'note', text: releaseNote }),
          changeKeys(check).length ? [h('h4', { class: 'kicker', text: 'Files in System/Loam this release replaces' }),
            ...changeKeys(check).map(key => h('div', {}, h('p', { class: 'kicker', text: key }), h('ul', {}, check.changes[key].map(file => h('li', { text: file })))))] : null,
          library && !st.review ? libraryView(library) : null,
          !st.review ? button('Update Loam', () => { if (library) { st.review = library; changed() } else runAction() }, true, locked || Boolean(check.blocked && check.blocked.code !== 'library-edits')) : null] : null) : null,
      st.review ? h('section', { class: 'card update-review', 'aria-label': 'Review library changes' },
        h('h3', { text: 'Keep a copy, then update?' }),
        h('p', { text: 'You’ve changed files in System/Loam. Updating replaces them with the release’s copies. Your versions are backed up so your agent can help recover anything you want to keep.' }),
        libraryView(st.review),
        h('div', { class: 'update-actions' }, button('Cancel', () => { st.review = null; changed() }, false, locked), button('Back up and update', () => begin('apply', true), true, locked))) : null,
      problem ? h('div', { class: 'card update-problem', role: 'status' },
        h('p', { text: problem }),
        refusal ? h('p', { class: 'note', text: 'Your agent can help you with this.' }) : null,
        refusal?.files?.length ? h('ul', {}, refusal.files.map(file => h('li', { text: file }))) : null,
        askAgentButton({
          message: problem,
          detail: refusal?.files?.length ? `Files: ${refusal.files.join(', ')}` : undefined,
          surface: 'settings-update',
          page: 'Settings › About Loam',
          isPlugin: true,
          inThread: false,
          variant: 'pill',
        })) : null,
      run ? h('section', { class: 'card update-progress', 'aria-label': 'Update progress' },
        h('h3', { role: 'status', text: outcomes[run.outcome] ?? run.outcome }),
        run.to_version ? h('p', { class: 'note', text: `${run.from_version || 'Earlier version'} → ${run.to_version}` }) : null,
        st.reconnecting ? h('p', { class: 'note', role: 'status', text: 'Loam is restarting. We’ll pick up progress as soon as it returns.' }) : null,
        run.message ? h('p', { text: run.message }) : null,
        run.outcome === 'failed' ? h('p', { class: 'note', text: run.rolled_back ? 'Your previous version was restored. Your agent can help with the failed step.' : 'Your agent can help you finish or restore the previous version.' }) : null,
        run.outcome === 'interrupted' ? h('p', { class: 'note', text: 'You can restore the previous version below.' }) : null,
        !active && !st.reconnecting && ['failed', 'interrupted', 'refused'].includes(run.outcome) ? askAgentButton({
          message: [outcomes[run.outcome] ?? run.outcome, run.message].filter(Boolean).join(': '),
          detail: (run.steps ?? []).filter(s => ['failed', 'refused'].includes(s.status)).map(s => [s.words, s.detail].filter(Boolean).join(' — ')).join('\n') || undefined,
          surface: 'settings-update-run',
          page: 'Settings › About Loam',
          inThread: false,
          variant: 'pill',
        }) : null,
        active && run.steps?.length ? h('ol', { class: 'update-steps' }, run.steps.map(step => h('li', { class: `update-step ${step.status}` },
          h('span', { class: 'update-step-state', text: step.status === 'done' ? '✓' : step.status === 'running' ? '…' : '·', 'aria-hidden': 'true' }),
          h('div', {}, h('div', { text: step.words }), h('span', { class: 'note', text: step.status }))))) : null,
        (active ? run.steps?.some(step => step.detail) : run.steps?.length) ? h('details', { class: 'update-details', open: st.detailsOpen, ontoggle: e => { if (e.currentTarget.isConnected) st.detailsOpen = e.currentTarget.open } },
          h('summary', { text: 'Details' }),
          h('ol', { class: 'update-steps' }, (run.steps ?? []).filter(step => !active || step.detail).map(step => h('li', { class: `update-step ${step.status}` },
            h('span', { class: 'update-step-state', text: step.status === 'done' ? '✓' : step.status === 'running' ? '…' : '·', 'aria-hidden': 'true' }),
            h('div', {}, h('div', { text: step.words }), h('span', { class: 'note', text: step.status }), step.detail ? h('p', { class: 'note', text: step.detail }) : null))))) : null) : null,
      data?.rollback && !active ? h('section', { class: 'card update-rollback' }, h('h3', { text: 'Go back a version' }),
        h('p', { class: 'note', text: `Restore Loam ${data.rollback.to_version || 'to its previous version'}.` }),
        st.confirmRollback ? h('div', {}, h('p', { text: 'Restore the previous release now?' }), h('div', { class: 'update-actions' }, button('Cancel', () => { st.confirmRollback = false; changed() }, false, locked), button('Restore previous version', () => runAction('rollback'), true, locked)))
          : button('Roll back…', () => { st.confirmRollback = true; changed() }, false, locked)) : null)
  }
  const checkUpdate = () => check()
  const runAction = (action = 'apply') => begin(action)
  return { st, check, setAuto, run: begin, poll, stop, view }
}
function libraryView(library) {
  return h('details', { class: 'update-library', open: true }, h('summary', { text: 'Your changes in System/Loam' }),
    ...['edited', 'added', 'deleted'].filter(key => library[key]?.length).map(key => h('p', { class: 'note', text: `${key}: ${library[key].join(', ')}` })),
    h('pre', { tabindex: '0', 'aria-label': 'Library changes', text: library.diff || 'No text diff is available for these files.' }))
}
