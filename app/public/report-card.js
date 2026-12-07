// Built-in ready card for sending a scrubbed report to Loam's makers
// (`loam-filing-a-bug-or-feature`, fenced as ```card report=<id> [topic=<topic>]).
// Single source of truth: fetches the frozen preview directly from the server's
// reports store so agent text cannot alter what goes out, renders on the exact
// same `.thread-card` surface and "Leaves Loam" chrome as inline cards, and
// opens real clickable GitHub links without iframe popup restrictions.
import { h, kept } from './ui.js'
import { markdown } from './markdown.js'
import {
  COLLAPSED_FILE_LIMIT,
  describeEmptyHunkNote,
  describeFileChange,
  describeFileHeaderMeta,
  parseUnifiedDiff,
  significantCommits,
  splitSignoffLine,
} from './report-diff.js'

const KIND_LABELS = {
  bug: 'Bug',
  feature: 'Feature',
  idea: 'Idea',
  pr: 'Pull request',
}

function signerName(report) {
  const name = String(report?.identity?.name || '').trim()
  if (name) return name
  const m = /^Signed-off-by:\s+(.+?)\s+<[^>]+>\s*$/i.exec(String(report?.signoff || '').trim())
  if (m) return m[1].trim()
  return report?.account ? `@${report.account}` : ''
}

function renderMarkdownNode(mdText, expanded) {
  const nodes = markdown(String(mdText ?? ''), { onLink: false })
  return h('div', {
    class: `report-card-body report-card-md${expanded ? ' is-expanded' : ''}`,
  }, ...nodes)
}

function safeGithubUrl(raw) {
  const s = String(raw ?? '').trim()
  if (/^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/issues(?:\/\d+|\/new\?[^\s]*)$/.test(s)) return s
  if (/^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/pull\/\d+$/.test(s)) return s
  if (/^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/compare\/[^\s]+$/.test(s)) return s
  if (/^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/fork$/.test(s)) return s
  if (/^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/blob\/[A-Za-z0-9_./-]+\/CLA\.md$/.test(s) && !s.includes('..')) return s
  return ''
}

function formatRemoved(removed) {
  if (!removed || typeof removed !== 'object') {
    return 'Checked for personal details — nothing personal was found.'
  }
  const entries = Object.entries(removed)
    .filter(([, n]) => Number(n) > 0)
    .sort(([a], [b]) => a.localeCompare(b))
  if (!entries.length) {
    return 'Checked for personal details — nothing personal was found.'
  }
  return `Taken out: ${entries.map(([what, n]) => `${what} (${n})`).join('; ')}.`
}

function issueShortLabel(repo, number, url) {
  if (repo && number) return `${repo}#${number}`
  const m = /^https:\/\/github\.com\/([^/]+\/[^/]+)\/(?:issues|pull)\/(\d+)$/.exec(String(url ?? ''))
  if (m) return `${m[1]}#${m[2]}`
  return String(url ?? '').replace(/^https:\/\//, '') || 'View on GitHub'
}

function renderSignoffNode(signoffLine) {
  const { prefix, local, domainParts } = splitSignoffLine(signoffLine)
  if (!local) return h('span', { class: 'report-card-signoff-text', text: prefix })
  const addrChildren = [local, h('wbr')]
  domainParts.forEach((part, idx) => {
    if (idx > 0) addrChildren.push(h('wbr'))
    addrChildren.push(part)
  })
  return h('span', { class: 'report-card-signoff-text' },
    prefix,
    h('span', { class: 'report-card-signoff-addr' }, ...addrChildren))
}

function renderChangesSummary(parsedFiles, fallbackFiles = []) {
  const rows = parsedFiles.length
    ? parsedFiles.map((file) => ({ name: file.path || 'File', stat: describeFileChange(file) }))
    : fallbackFiles.map((name) => ({ name: String(name), stat: '' }))
  const shown = rows.slice(0, COLLAPSED_FILE_LIMIT)
  const hiddenCount = rows.length - shown.length
  const children = shown.map((row) => h('div', { class: 'report-card-file-row' },
    h('span', { class: 'report-card-file-name', text: row.name }),
    row.stat ? h('span', { class: 'report-card-file-sep', 'aria-hidden': 'true', text: ' · ' }) : null,
    row.stat ? h('span', { class: 'report-card-file-stat', text: row.stat }) : null))
  if (hiddenCount > 0) {
    children.push(h('div', {
      class: 'report-card-files-more',
      text: `and ${hiddenCount} more ${hiddenCount === 1 ? 'file' : 'files'}`,
    }))
  }
  return h('div', { class: 'report-card-changes-summary' }, ...children)
}

function renderReadableDiff(parsedFiles, rawDiffText = '') {
  if (!parsedFiles.length) {
    return h('div', { class: 'report-card-body report-card-diff is-expanded' },
      h('div', { class: 'report-card-diff-note', text: String(rawDiffText ?? '').trim() || 'No changes.' }))
  }
  const sections = parsedFiles.map((file) => {
    const meta = describeFileHeaderMeta(file)
    const bodyNodes = []
    if (file.hunks.length) {
      file.hunks.forEach((hunk, hunkIdx) => {
        if (hunkIdx > 0) {
          bodyNodes.push(h('div', { class: 'report-card-diff-gap', 'aria-hidden': 'true' }))
        }
        const hunkLines = hunk.lines.map((line) => {
          if (line.kind === 'note') {
            return h('div', { class: 'report-card-diff-note', text: line.text })
          }
          const mark = line.kind === 'add' ? '+' : (line.kind === 'del' ? '−' : ' ')
          return h('div', { class: `report-card-diff-line is-${line.kind}` },
            h('span', { class: 'report-card-diff-mark', 'aria-hidden': 'true', text: mark }),
            h('span', { class: 'report-card-diff-code', text: line.text === '' ? '\u00A0' : line.text }))
        })
        bodyNodes.push(h('div', { class: 'report-card-diff-hunk' }, ...hunkLines))
      })
    } else {
      const note = describeEmptyHunkNote(file)
      if (note) bodyNodes.push(h('div', { class: 'report-card-diff-note', text: note }))
    }
    return h('div', { class: 'report-card-diff-file' },
      h('div', { class: 'report-card-diff-filehead' },
        h('span', { class: 'report-card-diff-filename', text: file.path || 'File' }),
        meta ? h('span', { class: 'report-card-diff-filemeta', text: meta }) : null),
      ...bodyNodes)
  })
  return h('div', { class: 'report-card-diff is-expanded' }, ...sections)
}

function arrowSvg() {
  const doc = globalThis.document
  if (!doc?.createElementNS) return h('span', { 'aria-hidden': 'true', text: '↗' })
  const ns = 'http://www.w3.org/2000/svg'
  const svg = doc.createElementNS(ns, 'svg')
  svg.setAttribute('viewBox', '0 0 12 12')
  svg.setAttribute('width', '12')
  svg.setAttribute('height', '12')
  svg.setAttribute('fill', 'none')
  svg.setAttribute('stroke', 'currentColor')
  svg.setAttribute('stroke-width', '1.4')
  svg.setAttribute('stroke-linecap', 'round')
  svg.setAttribute('stroke-linejoin', 'round')
  svg.setAttribute('aria-hidden', 'true')
  const path = doc.createElementNS(ns, 'path')
  path.setAttribute('d', 'M5 2H2v8h8V7M7 2h3v3M10 2 5.5 6.5')
  svg.appendChild(path)
  return svg
}

function checkSvg() {
  const doc = globalThis.document
  if (!doc?.createElementNS) return h('span', { 'aria-hidden': 'true', text: '✓' })
  const ns = 'http://www.w3.org/2000/svg'
  const svg = doc.createElementNS(ns, 'svg')
  svg.setAttribute('viewBox', '0 0 14 14')
  svg.setAttribute('width', '12')
  svg.setAttribute('height', '12')
  svg.setAttribute('fill', 'none')
  svg.setAttribute('stroke', 'currentColor')
  svg.setAttribute('stroke-width', '2')
  svg.setAttribute('stroke-linecap', 'round')
  svg.setAttribute('stroke-linejoin', 'round')
  svg.setAttribute('aria-hidden', 'true')
  const path = doc.createElementNS(ns, 'path')
  path.setAttribute('d', 'M2.75 7.3 5.6 10.15 11.25 4.2')
  svg.appendChild(path)
  return svg
}

let popSerial = 0

export function createReportCardWidget({
  key,
  cardId,
  reportId,
  topic = '',
  title = '',
  basePath = null,
  api = null,
  state = null,
  canClose = true,
  contextMeta = null,
  onStateChange = null,
  onOpenThread = null,
  onOpenGithub = null,
}) {
  const root = h('div', {
    class: 'thread-card-wrap report-card-wrap',
    key,
    'data-card-id': cardId,
    'data-report-id': reportId,
  })
  const popId = `loam-rc-pop-${++popSerial}`
  const detailsId = `loam-rc-det-${popSerial}`
  const agreementId = `loam-rc-agr-${popSerial}`
  const rec = {
    api,
    basePath,
    state: state ? { ...state } : { status: 'open' },
    canClose,
    contextMeta,
    onStateChange,
    onOpenThread,
    onOpenGithub,
    data: null,
    loading: false,
    loaded: false,
    loadError: '',
    busy: '',
    autoDiscovering: false,
    error: '',
    discoverNote: '',
    forkUrl: '',
    fallbackGithub: false,
    errorCode: '',
    popOpen: false,
    agreementOpen: false,
    detailsOpen: false,
    expanded: false,
    diffExpanded: false,
    sentExpanded: false,
    copiedKey: '',
    copyTimer: null,
    overflows: false,
    enteredOpen: false,
    awaitingReturn: false,
    returnWatchOn: false,
    lastAutoCheckAt: 0,
    retryTimer: null,
    didLoadAutoCheck: false,
    destroyed: false,
    fetchSerial: 0,
  }

  function effectiveOutcome() {
    const cs = rec.state || {}
    if (rec.data?.state === 'sent') return 'sent'
    if (cs.status === 'answered' && cs.kind === 'report_sent') return 'sent'
    if (rec.data?.state === 'pushed') return 'pushed'
    if (rec.data?.state === 'declined') return 'declined'
    if (cs.status === 'answered' && cs.kind === 'report_declined') return 'declined'
    if (cs.status === 'closed') return 'closed'
    if (rec.data?.state === 'missing') return 'missing'
    if (rec.data?.state === 'open') return 'open'
    if (rec.loadError) return 'load-error'
    return 'loading'
  }

  function onReturnFromTab() {
    if (rec.destroyed || effectiveOutcome() !== 'pushed') return
    if (globalThis.document?.visibilityState === 'hidden') return
    const now = Date.now()
    const minGap = rec.awaitingReturn ? 1000 : 4000
    if (now - rec.lastAutoCheckAt < minGap) return
    doDiscover({ auto: true })
  }

  function syncReturnWatch(shouldWatch) {
    const want = Boolean(shouldWatch) && !rec.destroyed
    if (want === rec.returnWatchOn) return
    rec.returnWatchOn = want
    const doc = globalThis.document
    const win = globalThis.window
    if (want) {
      doc?.addEventListener?.('visibilitychange', onReturnFromTab)
      win?.addEventListener?.('focus', onReturnFromTab)
      win?.addEventListener?.('pageshow', onReturnFromTab)
    } else {
      doc?.removeEventListener?.('visibilitychange', onReturnFromTab)
      win?.removeEventListener?.('focus', onReturnFromTab)
      win?.removeEventListener?.('pageshow', onReturnFromTab)
      clearTimeout(rec.retryTimer)
      rec.retryTimer = null
    }
  }

  async function loadDraft({ force = false } = {}) {
    if (rec.destroyed || !rec.api || !rec.basePath) return
    if (rec.loading && !force) return
    if (rec.loaded && !force) return
    const seq = ++rec.fetchSerial
    rec.loading = true
    rec.loadError = ''
    render()
    try {
      const res = await rec.api('GET', `${rec.basePath}/report`)
      if (rec.destroyed || seq !== rec.fetchSerial) return
      rec.data = res || null
      if (res?.card_state && typeof res.card_state === 'object' && Object.keys(res.card_state).length) {
        rec.state = { ...rec.state, ...res.card_state }
      }
      rec.loaded = true
      rec.loading = false
      render()
      if (effectiveOutcome() === 'pushed' && !rec.didLoadAutoCheck) {
        rec.didLoadAutoCheck = true
        doDiscover({ auto: true })
      }
    } catch (err) {
      if (rec.destroyed || seq !== rec.fetchSerial) return
      rec.loading = false
      rec.loaded = true
      rec.loadError = err?.message || 'Could not load this report draft.'
      render()
    }
  }

  async function doClose() {
    if (rec.busy) return
    rec.popOpen = false
    const prev = rec.state
    rec.state = { ...prev, status: 'closed' }
    render()
    if (rec.api && rec.basePath) {
      try {
        const res = await rec.api('POST', `${rec.basePath}/close`, {})
        if (res?.state) rec.state = res.state
        rec.onStateChange?.({ cardId, state: rec.state, response: res })
      } catch {
        rec.state = prev
        render()
      }
    }
  }

  async function doReopen() {
    if (rec.busy) return
    const prev = rec.state
    rec.state = { ...prev, status: 'open' }
    render()
    if (rec.api && rec.basePath) {
      try {
        const res = await rec.api('POST', `${rec.basePath}/reopen`, {})
        if (res?.state) rec.state = res.state
        rec.onStateChange?.({ cardId, state: rec.state, response: res })
        if (!rec.data) loadDraft({ force: true })
      } catch {
        rec.state = prev
        render()
      }
    }
  }

  async function doSend() {
    if (rec.busy || !rec.api || !rec.basePath) return
    rec.busy = 'send'
    rec.error = ''
    rec.discoverNote = ''
    rec.forkUrl = ''
    rec.errorCode = ''
    rec.popOpen = false
    render()
    try {
      const res = await rec.api('POST', `${rec.basePath}/report`, { action: 'send' })
      if (rec.destroyed) return
      rec.busy = ''
      rec.fallbackGithub = false
      rec.data = { ...(rec.data || {}), ...res }
      if (res?.state === 'pushed') {
        if (res?.card_state && typeof res.card_state === 'object') {
          rec.state = { ...rec.state, ...res.card_state }
        }
        render()
        rec.onStateChange?.({ cardId, state: rec.state, response: res })
        return
      }
      rec.state = res?.card_state || {
        status: 'answered',
        kind: 'report_sent',
        issue_url: res?.pr_url || res?.issue_url,
        issue_number: res?.pr_number || res?.issue_number,
        pr_url: res?.pr_url || null,
        pr_number: res?.pr_number || null,
        updated: Boolean(res?.updated),
        repo: res?.repo,
        report_title: res?.report_title || rec.data?.report?.title || '',
        report_kind: res?.report_kind || rec.data?.report?.kind || '',
      }
      render()
      rec.onStateChange?.({ cardId, state: rec.state, response: res })
    } catch (err) {
      if (rec.destroyed) return
      rec.busy = ''
      const body = err?.body && typeof err.body === 'object' ? err.body : null
      rec.errorCode = String(body?.code || '')
      rec.forkUrl = safeGithubUrl(body?.fork_url || '')
      rec.fallbackGithub = body?.fallback_github !== false && rec.errorCode !== 'privacy'
      rec.error = body?.error || err?.message || 'Could not reach the destination right now. Your draft is saved — try again.'
      render()
    }
  }

  async function doDiscover({ auto = false } = {}) {
    if (rec.destroyed || rec.busy || rec.autoDiscovering || !rec.api || !rec.basePath) return
    if (effectiveOutcome() !== 'pushed') return
    const wasAwaiting = rec.awaitingReturn
    if (auto) {
      rec.autoDiscovering = true
      rec.lastAutoCheckAt = Date.now()
    } else {
      rec.busy = 'discover'
      rec.error = ''
      rec.discoverNote = ''
      render()
    }
    try {
      const res = await rec.api('POST', `${rec.basePath}/report`, { action: 'discover' })
      if (rec.destroyed) return
      if (auto) rec.autoDiscovering = false
      else rec.busy = ''
      rec.data = { ...(rec.data || {}), ...res }
      if (res?.found && res?.state === 'sent') {
        rec.awaitingReturn = false
        rec.discoverNote = ''
        rec.error = ''
        clearTimeout(rec.retryTimer)
        rec.retryTimer = null
        rec.state = res?.card_state || {
          status: 'answered',
          kind: 'report_sent',
          issue_url: res?.pr_url || res?.issue_url,
          issue_number: res?.pr_number || res?.issue_number,
          pr_url: res?.pr_url || null,
          pr_number: res?.pr_number || null,
          repo: res?.repo,
          report_title: res?.report_title || rec.data?.report?.title || '',
          report_kind: 'pr',
        }
        render()
        rec.onStateChange?.({ cardId, state: rec.state, response: res })
        return
      }
      if (auto) {
        if (wasAwaiting) {
          rec.awaitingReturn = false
          clearTimeout(rec.retryTimer)
          rec.retryTimer = setTimeout(() => {
            rec.retryTimer = null
            if (!rec.destroyed && effectiveOutcome() === 'pushed' && globalThis.document?.visibilityState !== 'hidden') {
              doDiscover({ auto: true })
            }
          }, 3000)
        }
      } else {
        rec.discoverNote = 'Not on GitHub yet — press the button on the GitHub page, then come back here.'
        render()
      }
    } catch (err) {
      if (rec.destroyed) return
      if (auto) {
        rec.autoDiscovering = false
      } else {
        rec.busy = ''
        const body = err?.body && typeof err.body === 'object' ? err.body : null
        rec.error = body?.error || err?.message || 'Could not check GitHub right now. Try again.'
        render()
      }
    }
  }

  async function doDecline() {
    if (rec.busy || !rec.api || !rec.basePath) return
    rec.busy = 'decline'
    rec.error = ''
    rec.errorCode = ''
    rec.popOpen = false
    render()
    try {
      const res = await rec.api('POST', `${rec.basePath}/report`, { action: 'decline' })
      if (rec.destroyed) return
      rec.busy = ''
      rec.data = { ...(rec.data || {}), ...res }
      rec.state = res?.card_state || {
        status: 'answered',
        kind: 'report_declined',
        topic: res?.topic || topic,
        report_title: res?.report_title || rec.data?.report?.title || '',
        report_kind: res?.report_kind || rec.data?.report?.kind || '',
      }
      render()
      rec.onStateChange?.({ cardId, state: rec.state, response: res })
    } catch (err) {
      if (rec.destroyed) return
      rec.busy = ''
      const body = err?.body && typeof err.body === 'object' ? err.body : null
      rec.error = body?.error || err?.message || 'Could not save your choice right now. Try again.'
      render()
    }
  }

  async function copyText(text, keyName = 'body') {
    if (!text) return
    try {
      await globalThis.navigator?.clipboard?.writeText(text)
      rec.copiedKey = keyName
      render()
      clearTimeout(rec.copyTimer)
      rec.copyTimer = setTimeout(() => {
        rec.copiedKey = ''
        if (!rec.destroyed) render()
      }, 2200)
    } catch {
      rec.error = 'Could not copy automatically — select the text above and copy it.'
      render()
    }
  }

  function measureOverflow(preEl, wrapEl, flagKey = 'overflows', expandedKey = 'expanded') {
    if (!preEl || rec[expandedKey]) return
    const check = () => {
      if (rec.destroyed || !preEl.isConnected || rec[expandedKey]) return
      const over = preEl.scrollHeight > preEl.clientHeight + 4
      if (over !== rec[flagKey]) {
        rec[flagKey] = over
        wrapEl?.classList?.toggle?.('has-overflow', over)
        const btn = wrapEl?.querySelector?.('.report-card-expand')
        if (btn) btn.hidden = !over
      }
    }
    if (typeof globalThis.requestAnimationFrame === 'function') globalThis.requestAnimationFrame(check)
    else check()
  }

  function buildContextNode() {
    if (!rec.contextMeta) return null
    return h('div', { class: 'thread-card-context' },
      h('span', { class: 'thread-card-context-label', text: rec.contextMeta.label }),
      rec.contextMeta.threadId && rec.onOpenThread
        ? h('button', {
            class: 'thread-card-context-link quietlink',
            type: 'button',
            text: 'Open thread',
            onclick: (e) => { e.stopPropagation(); rec.onOpenThread(rec.contextMeta.threadId) },
          })
        : null)
  }

  function buildAgreementPanel({
    version = '1.0',
    date = '',
    url = '',
    text = '',
  }) {
    const safeUrl = safeGithubUrl(url)
    const metaLabel = [
      'Contributor agreement',
      version ? `v${version}` : '',
      date,
    ].filter(Boolean).join(' · ')
    const raw = String(text || '').trim()
    const bodyNodes = raw
      ? markdown(raw, { onLink: false, soft: true })
      : [h('p', {
          text: 'You keep ownership of your work. It ships in Loam under AGPL-3.0-only, and you also give Loam’s owner the right to license it under other terms in the future without asking you again. Every version already published under the AGPL stays available under the AGPL.',
        })]
    return h('div', {
      class: 'report-card-agreement',
      id: agreementId,
      role: 'region',
      'aria-label': 'Contributor agreement',
    },
      h('div', { class: 'report-card-agreement-bar' },
        h('span', { class: 'report-card-agreement-meta', text: metaLabel }),
        safeUrl
          ? h('a', {
              class: 'report-card-agreement-link',
              href: safeUrl,
              target: '_blank',
              rel: 'noopener noreferrer',
            }, h('span', { text: 'GitHub' }), arrowSvg())
          : null),
      h('div', { class: 'report-card-agreement-body' }, ...bodyNodes))
  }

  function buildPrDetailsNode({
    repoName,
    baseBranch = 'main',
    baseLabel = '',
    updatesPr = null,
    issueNum = null,
    forkRepo = '',
    headBranch = '',
    signoffLine = '',
    signoffNote = '',
    agreementLine = '',
    agreementVersion = '',
    agreementUrl = '',
    agreementNote = '',
    standalone = false,
  }) {
    const destText = issueNum
      ? `${repoName}#${issueNum}${baseBranch ? ` · ${baseBranch}` : ''}`
      : (updatesPr
          ? `${repoName}#${updatesPr} · ${baseBranch}`
          : [repoName, baseBranch, baseLabel ? `from ${baseLabel}` : ''].filter(Boolean).join(' · '))
    const copyTextVal = [forkRepo, headBranch].filter(Boolean).join(' · ')
    const safeAgrUrl = safeGithubUrl(agreementUrl)
    const hasCla = Boolean(agreementLine || agreementVersion)
    const rows = [
      h('div', { class: 'report-card-dl-row' },
        h('dt', { text: 'Repository' }),
        h('dd', { text: destText })),
    ]
    if (copyTextVal) {
      rows.push(
        h('div', { class: 'report-card-dl-row' },
          h('dt', { text: 'Your copy' }),
          h('dd', { text: copyTextVal })),
      )
    }
    if (signoffLine) {
      rows.push(
        h('div', { class: 'report-card-dl-row' },
          h('dt', { text: 'Sign-off line' }),
          h('dd', { class: 'report-card-dl-mono' },
            renderSignoffNode(signoffLine),
            h('button', {
              class: 'report-card-copy',
              type: 'button',
              text: rec.copiedKey === 'signoff' ? 'Copied' : 'Copy',
              onclick: (e) => { e.stopPropagation(); copyText(signoffLine, 'signoff') },
            }))),
      )
    }
    if (agreementLine) {
      rows.push(
        h('div', { class: 'report-card-dl-row' },
          h('dt', { text: 'Agreement line' }),
          h('dd', { class: 'report-card-dl-mono' },
            renderSignoffNode(agreementLine),
            h('button', {
              class: 'report-card-copy',
              type: 'button',
              text: rec.copiedKey === 'agreement' ? 'Copied' : 'Copy',
              onclick: (e) => { e.stopPropagation(); copyText(agreementLine, 'agreement') },
            }))),
      )
    }
    const defaultTermsNote = hasCla
      ? 'Certifies under DCO 1.1 that this change is yours to submit and agrees to Loam’s Individual Contributor License Agreement (CLA 1.0): you keep ownership of your work, it ships under AGPL-3.0-only, and you grant Loam’s owner the right to license it under other terms later.'
      : 'Signing off certifies under DCO 1.1 that you have the right to submit this change under Loam’s licence (AGPL-3.0-only).'
    rows.push(
      h('div', { class: 'report-card-dl-row' },
        h('dt', { text: hasCla ? 'Terms & licence' : 'Certificate & licence' }),
        h('dd', {},
          h('span', {
            text: hasCla
              ? `CLA ${agreementVersion || '1.0'} · DCO 1.1 · AGPL-3.0-only`
              : 'DCO 1.1 · AGPL-3.0-only',
          }),
          h('p', {
            class: 'report-card-dl-note',
            text: (hasCla ? (agreementNote || signoffNote) : signoffNote) || defaultTermsNote,
          }),
          safeAgrUrl
            ? h('a', {
                class: 'report-card-dl-link',
                href: safeAgrUrl,
                target: '_blank',
                rel: 'noopener noreferrer',
              }, h('span', { text: 'Read CLA.md on GitHub' }), arrowSvg())
            : null)),
    )
    return h('div', {
      class: `report-card-details${standalone ? ' is-standalone' : ''}`,
      id: standalone ? undefined : detailsId,
    }, h('dl', { class: 'report-card-dl' }, ...rows))
  }

  function buildChangesBox({
    diffText = '',
    files = [],
    commits = [],
    reportTitle = '',
    expanded = false,
    collapsible = false,
    isSent = false,
  }) {
    const parsedFiles = parseUnifiedDiff(diffText)
    const fileCount = files.length || parsedFiles.length
    const label = fileCount
      ? `What changes · ${fileCount} ${fileCount === 1 ? 'file' : 'files'}`
      : 'What changes'
    const shownCommits = significantCommits(commits, reportTitle)
    const commitSummary = shownCommits.length
      ? h('div', { class: 'report-card-commits' },
          ...shownCommits.map((c) => h('div', { class: 'report-card-commit-row' },
            h('span', { class: 'report-card-commit-dot', 'aria-hidden': 'true', text: '•' }),
            h('span', { class: 'report-card-commit-subj', text: c.subject || c.sha || '' }))))
      : null
    const showExpanded = !collapsible || expanded
    const hasDiffContent = Boolean(String(diffText || '').trim())
    const bodyEl = showExpanded
      ? renderReadableDiff(parsedFiles, diffText)
      : renderChangesSummary(parsedFiles, files)
    const toggleBtn = collapsible && hasDiffContent
      ? h('button', {
          class: 'report-card-expand',
          type: 'button',
          'aria-expanded': String(expanded),
          text: expanded ? 'Show less' : 'Show all',
          onclick: (e) => {
            e.stopPropagation()
            rec.diffExpanded = !rec.diffExpanded
            render()
          },
        })
      : null
    return h('div', {
      class: `report-card-preview${isSent ? ' is-sent-preview' : ''} is-diff${showExpanded ? ' is-expanded' : ''}`,
    },
      h('div', { class: 'report-card-preview-bar' },
        h('span', { class: 'report-card-preview-label', text: label }),
        h('button', {
          class: 'report-card-copy',
          type: 'button',
          text: rec.copiedKey === 'diff' ? 'Copied' : 'Copy',
          onclick: (e) => { e.stopPropagation(); copyText(diffText || '', 'diff') },
        })),
      commitSummary,
      bodyEl,
      toggleBtn)
  }

  function render() {
    const mode = effectiveOutcome()
    syncReturnWatch(mode === 'pushed')
    root.dataset.cardState = mode
    root.className = 'thread-card-wrap report-card-wrap'

    if (!rec.api || !rec.basePath) {
      root.replaceChildren(
        h('div', { class: 'thread-card-aside stale' }, title || 'Report to Loam’s makers'),
      )
      return
    }

    if (mode === 'closed') {
      root.replaceChildren(
        h('div', { class: 'thread-card-aside' },
          'You closed this · ',
          h('button', {
            class: 'thread-card-reopen',
            type: 'button',
            text: 'open again',
            onclick: (e) => { e.stopPropagation(); doReopen() },
          })),
      )
      return
    }

    if (mode === 'pushed') {
      const report = rec.data?.report || null
      const repoName = rec.data?.repo || report?.repo || 'loamhq/loam'
      const baseBranch = report?.base_branch || 'main'
      const baseLabel = report?.base_label || ''
      const forkRepo = rec.data?.fork_repo || report?.fork_repo || ''
      const headBranch = rec.data?.head_branch || report?.head_branch || ''
      const compareUrl = safeGithubUrl(rec.data?.compare_url || '')
      const compareFits = rec.data?.compare_fits !== false
      const rTitle = report?.title || rec.data?.report_title || title || 'Offer to Loam’s makers'
      const bodyText = typeof report?.body === 'string' ? report.body : ''
      const diffText = typeof report?.diff === 'string' ? report.diff : ''
      const files = Array.isArray(report?.files) ? report.files : []
      const signoffLine = report?.signoff || ''
      const metaNode = buildContextNode()
      const closeBtn = rec.canClose
        ? h('button', {
            class: 'thread-card-close',
            type: 'button',
            disabled: Boolean(rec.busy),
            'aria-label': 'Close for now',
            title: 'Close for now',
            onclick: (e) => { e.stopPropagation(); doClose() },
          }, h('span', { 'aria-hidden': 'true', text: '×' }))
        : null
      const outTag = h('span', { class: 'thread-card-out is-static' }, arrowSvg(), h('span', { text: 'Leaves Loam' }))
      const pushedActions = []
      if (compareUrl) {
        pushedActions.push(
          h('a', {
            class: 'report-card-btn primary',
            href: compareUrl,
            target: '_blank',
            rel: 'noopener noreferrer',
            onclick: () => {
              rec.awaitingReturn = true
              rec.lastAutoCheckAt = 0
            },
          }, h('span', { text: 'Finish on GitHub' }), arrowSvg()),
        )
      }
      if (!compareFits && bodyText) {
        pushedActions.push(
          h('button', {
            class: 'report-card-copy-link',
            type: 'button',
            text: rec.copiedKey === 'body' ? 'Copied' : 'Copy what it says',
            onclick: (e) => { e.stopPropagation(); copyText(bodyText, 'body') },
          }),
        )
      }
      const card = h('section', {
        class: 'thread-card report-card is-pushed',
        role: 'status',
        'aria-label': `One more step on GitHub: ${rTitle}`,
      },
        h('div', { class: 'thread-card-head' },
          h('div', { class: 'thread-card-head-left' }, metaNode, outTag),
          closeBtn),
        h('div', { class: 'report-card-sent-inner flush-top' },
          h('div', { class: 'report-card-status' },
            h('span', { class: 'report-card-badge is-step', 'aria-hidden': 'true' }, arrowSvg()),
            h('span', { class: 'report-card-status-text', text: 'One more step on GitHub' })),
          h('h3', { class: 'report-card-title is-settled', text: rTitle }),
          h('p', {
            class: 'report-card-hint is-pushed-hint',
            text: compareFits
              ? 'GitHub asks you to press a button there. Loam takes it from here.'
              : 'GitHub asks you to press a button there. Copy what it says below to paste it in — Loam takes it from here.',
          }),
          rec.error
            ? h('div', { class: 'report-card-error', role: 'alert', 'data-error-handoff': 'skip', text: rec.error })
            : null,
          rec.discoverNote
            ? h('p', { class: 'report-card-hint is-discover-note', text: rec.discoverNote })
            : null,
          h('div', { class: 'report-card-actions' }, ...pushedActions),
          h('div', { class: 'report-card-issue-row' },
            h('button', {
              class: 'report-card-toggle report-card-check',
              type: 'button',
              disabled: Boolean(rec.busy),
              text: rec.busy === 'discover' ? 'Checking GitHub…' : 'Already pressed it? Check now',
              onclick: (e) => { e.stopPropagation(); doDiscover({ auto: false }) },
            }),
            (bodyText || diffText || signoffLine)
              ? h('button', {
                  class: 'report-card-toggle',
                  type: 'button',
                  'aria-expanded': String(rec.sentExpanded),
                  text: rec.sentExpanded ? 'Hide details' : 'Details',
                  onclick: (e) => {
                    e.stopPropagation()
                    rec.sentExpanded = !rec.sentExpanded
                    render()
                  },
                })
              : null),
          rec.sentExpanded && bodyText
            ? h('div', { class: 'report-card-preview is-sent-preview' },
                h('div', { class: 'report-card-preview-bar' },
                  h('span', { class: 'report-card-preview-label', text: 'What it says' }),
                  h('button', {
                    class: 'report-card-copy',
                    type: 'button',
                    text: rec.copiedKey === 'body' ? 'Copied' : 'Copy',
                    onclick: (e) => { e.stopPropagation(); copyText(bodyText, 'body') },
                  })),
                renderMarkdownNode(bodyText, true))
            : null,
          rec.sentExpanded && diffText
            ? buildChangesBox({
                diffText,
                files,
                commits: Array.isArray(report?.commits) ? report.commits : [],
                reportTitle: rTitle,
                expanded: true,
                collapsible: false,
                isSent: true,
              })
            : null,
          rec.sentExpanded
            ? buildPrDetailsNode({
                repoName,
                baseBranch,
                baseLabel,
                forkRepo,
                headBranch,
                signoffLine,
                signoffNote: report?.signoff_note,
                agreementLine: report?.agreement || '',
                agreementVersion: report?.agreement_version || (report?.agreement ? (rec.data?.agreement_version || '1.0') : ''),
                agreementUrl: report?.agreement_url || rec.data?.agreement_url || '',
                agreementNote: report?.agreement_note || '',
                standalone: true,
              })
            : null))
      root.replaceChildren(card)
      return
    }

    if (mode === 'sent') {
      const report = rec.data?.report || null
      const kindCode = report?.kind || rec.data?.report_kind || rec.state?.report_kind || ''
      const isPr = kindCode === 'pr'
      const isUpdated = Boolean(rec.data?.updated || rec.state?.updated)
      const issueUrl = safeGithubUrl(rec.data?.pr_url || rec.data?.issue_url || rec.state?.pr_url || rec.state?.issue_url)
      const repoName = rec.data?.repo || report?.repo || rec.state?.repo || 'loamhq/loam'
      const issueNum = rec.data?.pr_number || rec.data?.issue_number || rec.state?.pr_number || rec.state?.issue_number || null
      const rTitle = report?.title || rec.data?.report_title || rec.state?.report_title || title || (isPr ? 'Offer to Loam’s makers' : 'Report')
      const rKind = !isPr ? (KIND_LABELS[kindCode] || '') : ''
      const bodyText = typeof report?.body === 'string' ? report.body : ''
      const diffText = isPr && typeof report?.diff === 'string' ? report.diff : ''
      const files = isPr && Array.isArray(report?.files) ? report.files : []
      const signoffLine = isPr && report?.signoff ? report.signoff : ''
      const replyRes = rec.data?.reply_result || rec.state?.reply || null
      const statusText = isPr
        ? (isUpdated ? 'Update sent to Loam’s makers' : 'Sent to Loam’s makers')
        : 'Sent to Loam’s makers'
      const followupText = isPr
        ? 'Loam will tell you when they reply.'
        : 'Loam will let you know when a maker replies or a release fixes it.'
      const card = h('section', {
        class: `thread-card report-card is-sent${isPr ? ' is-sent-pr' : ''}`,
        role: 'status',
        'aria-label': `${statusText}: ${rTitle}`,
      },
        h('div', { class: 'report-card-sent-inner' },
          h('div', { class: 'report-card-status' },
            h('span', { class: 'report-card-badge', 'aria-hidden': 'true' }, checkSvg()),
            h('span', { class: 'report-card-status-text', text: statusText }),
            rKind ? h('span', { class: 'report-card-kind-sep', text: `· ${rKind}` }) : null),
          h('h3', { class: 'report-card-title is-settled', text: rTitle }),
          h('div', { class: 'report-card-issue-row' },
            issueUrl
              ? h('a', {
                  class: 'report-card-issue-link',
                  href: issueUrl,
                  target: '_blank',
                  rel: 'noopener noreferrer',
                  title: isPr ? issueShortLabel(repoName, issueNum, issueUrl) : undefined,
                }, h('span', { text: isPr ? 'See it on GitHub' : issueShortLabel(repoName, issueNum, issueUrl) }), arrowSvg())
              : h('span', { class: 'report-card-meta', text: repoName }),
            (bodyText || diffText || (isPr && signoffLine))
              ? h('button', {
                  class: 'report-card-toggle',
                  type: 'button',
                  'aria-expanded': String(rec.sentExpanded),
                  text: rec.sentExpanded ? (isPr ? 'Hide details' : 'Hide text') : 'Show what was sent',
                  onclick: (e) => {
                    e.stopPropagation()
                    rec.sentExpanded = !rec.sentExpanded
                    render()
                  },
                })
              : null),
          replyRes?.state === 'manual' && replyRes.text
            ? h('div', { class: 'report-card-preview is-sent-preview' },
                h('div', { class: 'report-card-preview-bar' },
                  h('span', { class: 'report-card-preview-label', text: 'Reply to paste on GitHub' }),
                  h('button', {
                    class: 'report-card-copy',
                    type: 'button',
                    text: rec.copiedKey === 'reply' ? 'Copied' : 'Copy reply',
                    onclick: (e) => { e.stopPropagation(); copyText(replyRes.text, 'reply') },
                  })),
                renderMarkdownNode(replyRes.text, true))
            : null,
          rec.sentExpanded && bodyText
            ? (isPr
                ? h('div', { class: 'report-card-preview is-sent-preview' },
                    h('div', { class: 'report-card-preview-bar' },
                      h('span', { class: 'report-card-preview-label', text: 'What it says' }),
                      h('button', {
                        class: 'report-card-copy',
                        type: 'button',
                        text: rec.copiedKey === 'body' ? 'Copied' : 'Copy',
                        onclick: (e) => { e.stopPropagation(); copyText(bodyText, 'body') },
                      })),
                    renderMarkdownNode(bodyText, true))
                : h('div', { class: 'report-card-preview is-sent-preview' },
                    h('div', { class: 'report-card-body is-expanded', text: bodyText })))
            : null,
          rec.sentExpanded && diffText
            ? buildChangesBox({
                diffText,
                files,
                commits: Array.isArray(report?.commits) ? report.commits : [],
                reportTitle: rTitle,
                expanded: true,
                collapsible: false,
                isSent: true,
              })
            : null,
          rec.sentExpanded && isPr
            ? buildPrDetailsNode({
                repoName,
                baseBranch: report?.base_branch || 'main',
                baseLabel: report?.base_label || '',
                issueNum,
                forkRepo: rec.data?.fork_repo || report?.fork_repo || '',
                headBranch: rec.data?.head_branch || report?.head_branch || '',
                signoffLine,
                signoffNote: report?.signoff_note,
                agreementLine: report?.agreement || '',
                agreementVersion: report?.agreement_version || (report?.agreement ? (rec.data?.agreement_version || '1.0') : ''),
                agreementUrl: report?.agreement_url || rec.data?.agreement_url || '',
                agreementNote: report?.agreement_note || '',
                standalone: true,
              })
            : null,
          h('p', {
            class: 'report-card-followup',
            text: followupText,
          })))
      root.replaceChildren(card)
      return
    }

    if (mode === 'declined') {
      const report = rec.data?.report || null
      const isPr = (report?.kind || rec.data?.report_kind || rec.state?.report_kind) === 'pr'
      const rTitle = report?.title || rec.data?.report_title || rec.state?.report_title || ''
      const effTopic = rec.data?.topic || rec.state?.topic || topic || ''
      const sub = effTopic
        ? (isPr ? 'Won’t offer this again. Your change stays on this install.' : 'Won’t offer this again.')
        : (isPr ? 'Draft kept locally. Your change stays on this install.' : 'Draft kept locally.')
      root.replaceChildren(
        h('section', {
          class: 'thread-card-aside report-card-declined',
          role: 'status',
          'aria-label': rTitle ? `Not sent: ${rTitle}` : 'Report not sent',
        },
          h('span', { class: 'report-card-declined-mark', 'aria-hidden': 'true', text: '—' }),
          h('div', { class: 'report-card-declined-copy' },
            h('div', { class: 'report-card-declined-line' },
              h('span', { class: 'report-card-declined-head', text: 'Not sent' }),
              rTitle ? h('span', { class: 'report-card-declined-title', text: ` · ${rTitle}` }) : null),
            h('div', {
              class: 'report-card-declined-sub',
              text: sub,
            }))),
      )
      return
    }

    if (mode === 'missing') {
      root.replaceChildren(
        h('div', { class: 'thread-card-aside stale' }, 'Report draft is no longer saved on this install.'),
      )
      return
    }

    if (mode === 'load-error') {
      root.replaceChildren(
        h('div', { class: 'thread-card-aside stale' },
          `${rec.loadError} `,
          h('button', {
            class: 'thread-card-reopen',
            type: 'button',
            text: 'Try again',
            onclick: (e) => { e.stopPropagation(); loadDraft({ force: true }) },
          })),
      )
      return
    }

    if (mode === 'loading') {
      root.replaceChildren(
        h('section', { class: 'thread-card report-card is-loading', role: 'status', 'aria-label': 'Loading report preview' },
          h('div', { class: 'report-card-loading-line' },
            h('span', { class: 'reply-visual-dot', 'aria-hidden': 'true' }),
            h('span', { text: 'Loading report preview…' }))),
      )
      return
    }

    // mode === 'open'
    const report = rec.data.report
    if (report.kind === 'pr') {
      const repoName = report.repo || 'loamhq/loam'
      const baseBranch = report.base_branch || 'main'
      const baseLabel = report.base_label || ''
      const updatesPr = report.updates_pr || null
      const connected = Boolean(report.github_connected && report.signoff && report.account)
      const nowConnected = Boolean(rec.data.github_now_connected)
      const nowLogin = rec.data.github_now_login || ''
      const branchMoved = Boolean(rec.data.branch_moved)
      const accountChanged = Boolean(rec.data.account_changed)
      const agreementChanged = Boolean(rec.data.agreement_changed)
      const repoChanged = Boolean(rec.data.repo_changed || rec.data.relay_changed)
      const blocked = branchMoved || accountChanged || agreementChanged || repoChanged || rec.errorCode === 'privacy' || rec.errorCode === 'branch_moved' || rec.errorCode === 'account_changed' || rec.errorCode === 'agreement_changed'
      const canSend = connected && !blocked
      const commits = Array.isArray(report.commits) ? report.commits : []
      const files = Array.isArray(report.files) ? report.files : []
      const forkRepo = report.fork_repo || ''
      const headBranch = report.head_branch || ''
      const willFork = Boolean(report.will_create_fork && connected && !updatesPr)
      const ownerName = signerName(report)

      const metaNode = buildContextNode()
      const outBtn = h('button', {
        class: 'thread-card-out',
        type: 'button',
        'aria-expanded': String(rec.popOpen),
        'aria-controls': popId,
        onclick: (e) => {
          e.stopPropagation()
          rec.popOpen = !rec.popOpen
          render()
        },
      }, arrowSvg(), h('span', { text: 'Leaves Loam' }))
      const popNode = h('div', {
        class: 'thread-card-pop',
        id: popId,
        role: 'region',
        'aria-label': 'Where this offer goes',
        hidden: !rec.popOpen,
      },
        h('div', { class: 'thread-card-pop-main' },
          ...(connected
            ? [
                updatesPr
                  ? 'When you tap Send, this update is sent to '
                  : 'When you tap Send, this change and description are sent to ',
                h('strong', { text: 'github.com' }),
                ' under ',
                h('strong', { text: `@${report.account}` }),
                updatesPr
                  ? ' for your open offer to Loam’s makers.'
                  : ' for Loam’s makers to review.',
              ]
            : [
                'Offering this under your name sends it publicly to ',
                h('strong', { text: 'github.com' }),
                ' for Loam’s makers to review. Connect GitHub first.',
              ])),
        h('small', {
          text: willFork
            ? `The first time, GitHub makes a public copy of Loam under @${report.account}. Nothing leaves your Loam until you tap Send.`
            : 'Nothing leaves your Loam until you tap Send.',
        }))
      const closeBtn = rec.canClose
        ? h('button', {
            class: 'thread-card-close',
            type: 'button',
            disabled: Boolean(rec.busy),
            'aria-label': 'Close for now',
            title: 'Close for now',
            onclick: (e) => { e.stopPropagation(); doClose() },
          }, h('span', { 'aria-hidden': 'true', text: '×' }))
        : null
      const headNode = h('div', { class: 'thread-card-head' },
        h('div', { class: 'thread-card-head-left' }, metaNode, outBtn),
        closeBtn)

      const subtitleText = connected
        ? (updatesPr
            ? `Updates your offer on GitHub, from your account @${report.account}.`
            : `Goes to Loam on GitHub, from your account @${report.account}.`)
        : (nowConnected
            ? `Goes to Loam on GitHub, from your account @${nowLogin}.`
            : 'Goes to Loam on GitHub under your name.')

      const descEl = renderMarkdownNode(report.body || '', rec.expanded)
      const descWrap = h('div', {
        class: `report-card-preview${rec.expanded ? ' is-expanded' : ''}${rec.overflows && !rec.expanded ? ' has-overflow' : ''}`,
      },
        h('div', { class: 'report-card-preview-bar' },
          h('span', { class: 'report-card-preview-label', text: 'What it says' }),
          h('button', {
            class: 'report-card-copy',
            type: 'button',
            text: rec.copiedKey === 'body' ? 'Copied' : 'Copy',
            onclick: (e) => { e.stopPropagation(); copyText(report.body || '', 'body') },
          })),
        h('div', { class: 'report-card-body-clip' }, descEl),
        h('button', {
          class: 'report-card-expand',
          type: 'button',
          hidden: !rec.overflows && !rec.expanded,
          'aria-expanded': String(rec.expanded),
          text: rec.expanded ? 'Show less' : 'Show all',
          onclick: (e) => {
            e.stopPropagation()
            rec.expanded = !rec.expanded
            render()
          },
        }))

      const diffWrap = buildChangesBox({
        diffText: report.diff || '',
        files,
        commits,
        reportTitle: report.title || '',
        expanded: rec.diffExpanded,
        collapsible: true,
        isSent: false,
      })

      const replyWrap = report.reply
        ? h('div', { class: 'report-card-preview' },
            h('div', { class: 'report-card-preview-bar' },
              h('span', { class: 'report-card-preview-label', text: 'Reply to the makers' }),
              h('button', {
                class: 'report-card-copy',
                type: 'button',
                text: rec.copiedKey === 'reply' ? 'Copied' : 'Copy',
                onclick: (e) => { e.stopPropagation(); copyText(report.reply || '', 'reply') },
              })),
            renderMarkdownNode(report.reply, true))
        : null

      const firstTimeNote = willFork
        ? h('p', {
            class: 'report-card-fork-note',
            text: 'The first time, GitHub makes a public copy of Loam under your account. That is how GitHub takes contributions.',
          })
        : null

      const agrVersion = report.agreement_version || rec.data.agreement_version || '1.0'
      const agrDate = report.agreement_date || rec.data.agreement_date || ''
      const agrUrl = report.agreement_url || rec.data.agreement_url || `https://github.com/${repoName}/blob/${baseBranch}/CLA.md`
      const agrText = rec.data.agreement_text || report.agreement_text || ''
      const agreementToggle = h('button', {
        class: 'report-card-details-toggle report-card-agreement-toggle',
        type: 'button',
        'aria-expanded': String(rec.agreementOpen),
        'aria-controls': agreementId,
        text: rec.agreementOpen ? 'Hide agreement' : 'Read the agreement',
        onclick: (e) => {
          e.stopPropagation()
          rec.agreementOpen = !rec.agreementOpen
          render()
        },
      })
      const agreementPanel = rec.agreementOpen
        ? buildAgreementPanel({
            version: agrVersion,
            date: agrDate,
            url: agrUrl,
            text: agrText,
          })
        : null

      const detailsToggle = h('button', {
        class: 'report-card-details-toggle',
        type: 'button',
        'aria-expanded': String(rec.detailsOpen),
        'aria-controls': detailsId,
        text: rec.detailsOpen ? 'Hide details' : 'Details',
        onclick: (e) => {
          e.stopPropagation()
          rec.detailsOpen = !rec.detailsOpen
          render()
        },
      })
      const detailsPanel = rec.detailsOpen
        ? buildPrDetailsNode({
            repoName,
            baseBranch,
            baseLabel,
            updatesPr,
            forkRepo,
            headBranch,
            signoffLine: connected ? report.signoff : '',
            signoffNote: report.signoff_note,
            agreementLine: connected ? (report.agreement || '') : '',
            agreementVersion: agrVersion,
            agreementUrl: agrUrl,
            agreementNote: report.agreement_note || '',
          })
        : null

      const agreeLinks = h('div', { class: 'report-card-agree-links' },
        agreementToggle,
        detailsToggle)

      const agreeNode = connected
        ? h('div', { class: 'report-card-agree' },
            h('p', { class: 'report-card-agree-text' },
              'By tapping Send, you put your name (',
              h('strong', { text: ownerName }),
              ') on this change, confirm it is yours to share, keep ownership of it, and give Loam’s owner the right to ship it under Loam’s open licence or other terms later.'),
            agreeLinks,
            agreementPanel,
            detailsPanel)
        : h('div', { class: 'report-card-agree is-disconnected' },
            h('p', { class: 'report-card-agree-text' },
              h('strong', {
                text: nowConnected
                  ? `GitHub is connected as @${nowLogin}.`
                  : 'Sending this under your name needs a GitHub account.',
              })),
            h('p', {
              class: 'report-card-agree-sub',
              text: nowConnected
                ? 'Ask your agent for a fresh card so your name is included before sending.'
                : 'Without one, you can still ask your agent to send this fix as a report.',
            }),
            agreeLinks,
            agreementPanel,
            detailsPanel)

      const alertText = rec.error
        || (branchMoved ? 'This change was edited after this card was made. Ask your agent for a fresh card before sending.' : '')
        || (accountChanged ? 'Your connected GitHub account changed after this card was made. Ask your agent for a fresh card.' : '')
        || (agreementChanged ? 'This offer was prepared before the current contributor agreement. Ask your agent for a fresh card before sending.' : '')
        || (repoChanged ? 'The destination changed after this card was made. Ask your agent for a fresh card.' : '')

      const actions = []
      if (connected) {
        actions.push(
          h('button', {
            class: 'report-card-btn primary',
            type: 'button',
            disabled: Boolean(rec.busy) || !canSend,
            text: rec.busy === 'send'
              ? 'Sending…'
              : (rec.error && canSend ? 'Try again' : (updatesPr ? 'Send update' : 'Send')),
            onclick: (e) => { e.stopPropagation(); doSend() },
          }),
        )
        actions.push(
          h('button', {
            class: 'report-card-btn',
            type: 'button',
            disabled: Boolean(rec.busy),
            text: rec.busy === 'decline' ? 'Saving…' : 'Not now',
            onclick: (e) => { e.stopPropagation(); doDecline() },
          }),
        )
        if (rec.forkUrl) {
          actions.push(
            h('a', {
              class: 'report-card-gh is-emphasized',
              href: rec.forkUrl,
              target: '_blank',
              rel: 'noopener noreferrer',
            }, h('span', { text: 'Create copy on GitHub' }), arrowSvg()),
          )
        }
      } else {
        if (!nowConnected && rec.onOpenGithub) {
          actions.push(
            h('button', {
              class: 'report-card-btn primary',
              type: 'button',
              disabled: Boolean(rec.busy),
              text: 'Connect GitHub',
              onclick: (e) => { e.stopPropagation(); rec.onOpenGithub() },
            }),
          )
        }
        actions.push(
          h('button', {
            class: 'report-card-btn',
            type: 'button',
            disabled: Boolean(rec.busy),
            text: rec.busy === 'decline' ? 'Saving…' : 'Not now',
            onclick: (e) => { e.stopPropagation(); doDecline() },
          }),
        )
      }

      const inner = h('div', { class: 'report-card-inner flush-top' },
        h('p', {
          class: 'report-card-kicker',
          text: updatesPr ? 'Update your offer to Loam’s makers' : 'Offer to Loam’s makers',
        }),
        h('h3', { class: 'report-card-title', text: report.title || 'Untitled offer' }),
        h('p', { class: 'report-card-meta', text: subtitleText }),
        firstTimeNote,
        descWrap,
        replyWrap,
        diffWrap,
        h('p', { class: 'report-card-scrub' },
          h('span', { class: 'report-card-dot', 'aria-hidden': 'true', text: '●' }),
          h('span', { text: formatRemoved(report.removed) })),
        agreeNode,
        alertText
          ? h('div', { class: 'report-card-error', role: 'alert', 'data-error-handoff': 'skip', text: alertText })
          : null,
        h('div', { class: 'report-card-actions' }, ...actions))

      const animateIn = !rec.enteredOpen
      rec.enteredOpen = true
      const card = h('section', {
        class: `thread-card report-card report-card-pr${animateIn ? ' thread-card-ready' : ''}`,
        'aria-label': `Offer to Loam’s makers: ${report.title || 'Untitled offer'}`,
      }, headNode, popNode, inner)

      root.replaceChildren(card)
      measureOverflow(descEl, descWrap, 'overflows', 'expanded')
      return
    }

    const kindWord = KIND_LABELS[report.kind] || 'Report'
    const repoName = report.repo || 'loamhq/loam'
    const hasRelay = Boolean(report.relay)
    const relayHost = rec.data.relay_host || ''
    const relayChanged = Boolean(rec.data.relay_changed)
    const canSendRelay = hasRelay && !relayChanged && rec.errorCode !== 'privacy'
    const githubUrl = safeGithubUrl(report.url)
    const fits = report.fits !== false
    const labelsText = hasRelay ? `${report.label || report.kind}, sent-from-Loam` : (report.label || report.kind)
    const metaText = hasRelay
      ? `${repoName} · ${labelsText} · no account needed`
      : `${repoName} · ${labelsText} · opens GitHub`
    const showCopy = !fits || rec.fallbackGithub || !hasRelay

    const metaNode = buildContextNode()
    let outBtn = null
    let popNode = null
    if (hasRelay && relayHost) {
      outBtn = h('button', {
        class: 'thread-card-out',
        type: 'button',
        'aria-expanded': String(rec.popOpen),
        'aria-controls': popId,
        onclick: (e) => {
          e.stopPropagation()
          rec.popOpen = !rec.popOpen
          render()
        },
      }, arrowSvg(), h('span', { text: 'Leaves Loam' }))
      popNode = h('div', {
        class: 'thread-card-pop',
        id: popId,
        role: 'region',
        'aria-label': 'Where this report goes',
        hidden: !rec.popOpen,
      },
        h('div', { class: 'thread-card-pop-main' },
          'When you tap Send, the exact scrubbed text below goes to ',
          h('strong', { text: relayHost }),
          ' to open a public issue on ',
          h('strong', { text: repoName }),
          '.'),
        h('small', {
          text: 'Filed by Loam’s bot with a random install ID for rate limiting — no GitHub account needed. Nothing leaves your Loam until you tap Send.',
        }))
    }

    const hasTopBar = Boolean(outBtn || metaNode)
    const closeBtn = rec.canClose
      ? h('button', {
          class: `thread-card-close${hasTopBar ? '' : ' floating'}`,
          type: 'button',
          disabled: Boolean(rec.busy),
          'aria-label': 'Close for now',
          title: 'Close for now',
          onclick: (e) => { e.stopPropagation(); doClose() },
        }, h('span', { 'aria-hidden': 'true', text: '×' }))
      : null

    const headNode = hasTopBar
      ? h('div', { class: 'thread-card-head' },
          h('div', { class: 'thread-card-head-left' }, metaNode, outBtn),
          closeBtn)
      : null

    const preEl = h('div', {
      class: `report-card-body${rec.expanded ? ' is-expanded' : ''}`,
      text: report.body || '',
    })
    const previewWrap = h('div', {
      class: `report-card-preview${rec.expanded ? ' is-expanded' : ''}${rec.overflows && !rec.expanded ? ' has-overflow' : ''}`,
    },
      h('div', { class: 'report-card-preview-bar' },
        h('span', { class: 'report-card-preview-label', text: 'Exact text to be sent' }),
        showCopy
          ? h('button', {
              class: 'report-card-copy',
              type: 'button',
              text: rec.copiedKey === 'body' ? 'Copied' : 'Copy text',
              onclick: (e) => { e.stopPropagation(); copyText(report.body || '', 'body') },
            })
          : null),
      h('div', { class: 'report-card-body-clip' }, preEl),
      h('button', {
        class: 'report-card-expand',
        type: 'button',
        hidden: !rec.overflows && !rec.expanded,
        'aria-expanded': String(rec.expanded),
        text: rec.expanded ? 'Show less' : 'Show full report',
        onclick: (e) => {
          e.stopPropagation()
          rec.expanded = !rec.expanded
          render()
        },
      }))

    const alertText = rec.error || (relayChanged
      ? 'The report destination changed since this draft was saved. Ask your agent for a fresh preview, or file it on GitHub.'
      : '')

    const actions = []
    if (hasRelay) {
      actions.push(
        h('button', {
          class: 'report-card-btn primary',
          type: 'button',
          disabled: Boolean(rec.busy) || !canSendRelay,
          text: rec.busy === 'send' ? 'Sending…' : (rec.error && canSendRelay ? 'Try again' : 'Send'),
          onclick: (e) => { e.stopPropagation(); doSend() },
        }),
      )
      actions.push(
        h('button', {
          class: 'report-card-btn',
          type: 'button',
          disabled: Boolean(rec.busy),
          text: rec.busy === 'decline' ? 'Saving…' : 'Not now',
          onclick: (e) => { e.stopPropagation(); doDecline() },
        }),
      )
      if (githubUrl) {
        actions.push(
          h('a', {
            class: `report-card-gh${rec.fallbackGithub || relayChanged ? ' is-emphasized' : ''}`,
            href: githubUrl,
            target: '_blank',
            rel: 'noopener noreferrer',
          }, h('span', { text: 'File on GitHub' }), arrowSvg()),
        )
      }
    } else {
      if (githubUrl) {
        actions.push(
          h('a', {
            class: 'report-card-btn primary',
            href: githubUrl,
            target: '_blank',
            rel: 'noopener noreferrer',
          }, h('span', { text: 'Open on GitHub' }), arrowSvg()),
        )
      }
      actions.push(
        h('button', {
          class: 'report-card-btn',
          type: 'button',
          disabled: Boolean(rec.busy),
          text: rec.busy === 'decline' ? 'Saving…' : 'Not now',
          onclick: (e) => { e.stopPropagation(); doDecline() },
        }),
      )
    }

    const inner = h('div', { class: `report-card-inner${hasTopBar ? ' flush-top' : ' inset-close'}` },
      h('p', { class: 'report-card-kicker', text: `Report to Loam’s makers · ${kindWord}` }),
      h('h3', { class: 'report-card-title', text: report.title || 'Untitled report' }),
      h('p', { class: 'report-card-meta', text: metaText }),
      previewWrap,
      h('p', { class: 'report-card-scrub' },
        h('span', { class: 'report-card-dot', 'aria-hidden': 'true', text: '●' }),
        h('span', { text: formatRemoved(report.removed) })),
      !hasRelay
        ? h('p', {
            class: 'report-card-hint',
            text: fits
              ? 'Account-free sending isn’t turned on here. Opens filled in on GitHub — nothing is filed until you press Submit.'
              : 'Account-free sending isn’t turned on here, and this draft is too long for a URL. Copy the text above, then paste it on GitHub.',
          })
        : (!fits && rec.fallbackGithub
            ? h('p', {
                class: 'report-card-hint',
                text: 'This draft is too long for a prefilled GitHub URL. Copy the text above, then paste it into the form.',
              })
            : null),
      alertText
        ? h('div', { class: 'report-card-error', role: 'alert', 'data-error-handoff': 'skip', text: alertText })
        : null,
      h('div', { class: 'report-card-actions' }, ...actions))

    const animateIn = !rec.enteredOpen
    rec.enteredOpen = true
    const card = h('section', {
      class: `thread-card report-card${animateIn ? ' thread-card-ready' : ''}`,
      'aria-label': `Send report: ${report.title || 'Report to Loam’s makers'}`,
    },
      headNode || closeBtn,
      popNode,
      inner)

    root.replaceChildren(card)
    measureOverflow(preEl, previewWrap)
  }

  render()
  if (rec.api && rec.basePath) {
    // Load draft even when already settled so "Show what was sent" works on reload;
    // when card_states already holds the settled status, the UI stays settled with no flash.
    loadDraft()
  }

  return {
    cardId,
    root,
    stub: kept(root),
    prepareReconnect() {},
    sync({ state: nextState, api: nextApi, basePath: nextBasePath, onStateChange: nextCb, onOpenThread: nextOpen, onOpenGithub: nextGh } = {}) {
      const pathChanged = nextBasePath !== undefined && nextBasePath !== rec.basePath
      if (nextApi !== undefined) rec.api = nextApi
      if (nextBasePath !== undefined) rec.basePath = nextBasePath
      if (nextCb !== undefined) rec.onStateChange = nextCb
      if (nextOpen !== undefined) rec.onOpenThread = nextOpen
      if (nextGh !== undefined) rec.onOpenGithub = nextGh
      if (nextState !== undefined) {
        const merged = nextState ? { ...nextState } : { status: 'open' }
        rec.state = merged
        if (merged.status === 'answered' && merged.kind === 'report_sent' && rec.data) {
          rec.data = {
            ...rec.data,
            state: 'sent',
            issue_url: merged.issue_url || rec.data.issue_url,
            issue_number: merged.issue_number || rec.data.issue_number,
            repo: merged.repo || rec.data.repo,
          }
        } else if (merged.status === 'answered' && merged.kind === 'report_declined' && rec.data) {
          rec.data = { ...rec.data, state: 'declined', topic: merged.topic || rec.data.topic }
        }
      }
      render()
      if ((pathChanged || !rec.loaded) && rec.api && rec.basePath) {
        loadDraft({ force: pathChanged })
      }
    },
    destroy() {
      rec.destroyed = true
      syncReturnWatch(false)
      clearTimeout(rec.copyTimer)
      clearTimeout(rec.retryTimer)
    },
  }
}
