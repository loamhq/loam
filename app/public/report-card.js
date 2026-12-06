// Built-in ready card for sending a scrubbed report to Loam's makers
// (`loam-filing-a-bug-or-feature`, fenced as ```card report=<id> [topic=<topic>]).
// Single source of truth: fetches the frozen preview directly from the server's
// reports store so agent text cannot alter what goes out, renders on the exact
// same `.thread-card` surface and "Leaves Loam" chrome as inline cards, and
// opens real clickable GitHub links without iframe popup restrictions.
import { h, kept } from './ui.js'

const KIND_LABELS = {
  bug: 'Bug',
  feature: 'Feature',
  idea: 'Idea',
}

function safeGithubUrl(raw) {
  const s = String(raw ?? '').trim()
  return /^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/issues(?:\/\d+|\/new\?[^\s]*)$/.test(s) ? s : ''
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
  const m = /^https:\/\/github\.com\/([^/]+\/[^/]+)\/issues\/(\d+)$/.exec(String(url ?? ''))
  if (m) return `${m[1]}#${m[2]}`
  return String(url ?? '').replace(/^https:\/\//, '') || 'View issue on GitHub'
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
}) {
  const root = h('div', {
    class: 'thread-card-wrap report-card-wrap',
    key,
    'data-card-id': cardId,
    'data-report-id': reportId,
  })
  const popId = `loam-rc-pop-${++popSerial}`
  const rec = {
    api,
    basePath,
    state: state ? { ...state } : { status: 'open' },
    canClose,
    contextMeta,
    onStateChange,
    onOpenThread,
    data: null,
    loading: false,
    loaded: false,
    loadError: '',
    busy: '',
    error: '',
    fallbackGithub: false,
    errorCode: '',
    popOpen: false,
    expanded: false,
    sentExpanded: false,
    copied: false,
    copyTimer: null,
    overflows: false,
    enteredOpen: false,
    destroyed: false,
    fetchSerial: 0,
  }

  function effectiveOutcome() {
    const cs = rec.state || {}
    if (rec.data?.state === 'sent') return 'sent'
    if (cs.status === 'answered' && cs.kind === 'report_sent') return 'sent'
    if (rec.data?.state === 'declined') return 'declined'
    if (cs.status === 'answered' && cs.kind === 'report_declined') return 'declined'
    if (cs.status === 'closed') return 'closed'
    if (rec.data?.state === 'missing') return 'missing'
    if (rec.data?.state === 'open') return 'open'
    if (rec.loadError) return 'load-error'
    return 'loading'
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
    rec.errorCode = ''
    rec.popOpen = false
    render()
    try {
      const res = await rec.api('POST', `${rec.basePath}/report`, { action: 'send' })
      if (rec.destroyed) return
      rec.busy = ''
      rec.fallbackGithub = false
      rec.data = { ...(rec.data || {}), ...res }
      rec.state = res?.card_state || {
        status: 'answered',
        kind: 'report_sent',
        issue_url: res?.issue_url,
        issue_number: res?.issue_number,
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
      rec.fallbackGithub = body?.fallback_github !== false && rec.errorCode !== 'privacy'
      rec.error = body?.error || err?.message || 'Could not reach the report relay right now. Your draft is saved — try again, or file it on GitHub.'
      render()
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

  async function copyBody(text) {
    if (!text) return
    try {
      await globalThis.navigator?.clipboard?.writeText(text)
      rec.copied = true
      render()
      clearTimeout(rec.copyTimer)
      rec.copyTimer = setTimeout(() => {
        rec.copied = false
        if (!rec.destroyed) render()
      }, 2200)
    } catch {
      rec.error = 'Could not copy automatically — select the report text above and copy it.'
      render()
    }
  }

  function measureOverflow(preEl, wrapEl) {
    if (!preEl || rec.expanded) return
    const check = () => {
      if (rec.destroyed || !preEl.isConnected || rec.expanded) return
      const over = preEl.scrollHeight > preEl.clientHeight + 4
      if (over !== rec.overflows) {
        rec.overflows = over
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

  function render() {
    const mode = effectiveOutcome()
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

    if (mode === 'sent') {
      const report = rec.data?.report || null
      const issueUrl = safeGithubUrl(rec.data?.issue_url || rec.state?.issue_url)
      const repoName = rec.data?.repo || report?.repo || rec.state?.repo || 'loamhq/loam'
      const issueNum = rec.data?.issue_number || rec.state?.issue_number || null
      const rTitle = report?.title || rec.data?.report_title || rec.state?.report_title || title || 'Report'
      const rKind = KIND_LABELS[report?.kind || rec.data?.report_kind || rec.state?.report_kind] || ''
      const bodyText = typeof report?.body === 'string' ? report.body : ''

      const card = h('section', {
        class: 'thread-card report-card is-sent',
        role: 'status',
        'aria-label': `Sent report: ${rTitle}`,
      },
        h('div', { class: 'report-card-sent-inner' },
          h('div', { class: 'report-card-status' },
            h('span', { class: 'report-card-badge', 'aria-hidden': 'true' }, checkSvg()),
            h('span', { class: 'report-card-status-text', text: 'Sent to Loam’s makers' }),
            rKind ? h('span', { class: 'report-card-kind-sep', text: `· ${rKind}` }) : null),
          h('h3', { class: 'report-card-title is-settled', text: rTitle }),
          h('div', { class: 'report-card-issue-row' },
            issueUrl
              ? h('a', {
                  class: 'report-card-issue-link',
                  href: issueUrl,
                  target: '_blank',
                  rel: 'noopener noreferrer',
                }, h('span', { text: issueShortLabel(repoName, issueNum, issueUrl) }), arrowSvg())
              : h('span', { class: 'report-card-meta', text: repoName }),
            bodyText
              ? h('button', {
                  class: 'report-card-toggle',
                  type: 'button',
                  'aria-expanded': String(rec.sentExpanded),
                  text: rec.sentExpanded ? 'Hide text' : 'Show what was sent',
                  onclick: (e) => {
                    e.stopPropagation()
                    rec.sentExpanded = !rec.sentExpanded
                    render()
                  },
                })
              : null),
          rec.sentExpanded && bodyText
            ? h('div', { class: 'report-card-preview is-sent-preview' },
                h('div', { class: 'report-card-body is-expanded', text: bodyText }))
            : null,
          h('p', {
            class: 'report-card-followup',
            text: 'Loam will let you know when a maker replies or a release fixes it.',
          })))
      root.replaceChildren(card)
      return
    }

    if (mode === 'declined') {
      const report = rec.data?.report || null
      const rTitle = report?.title || rec.data?.report_title || rec.state?.report_title || ''
      const effTopic = rec.data?.topic || rec.state?.topic || topic || ''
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
              text: effTopic ? 'Won’t offer this again.' : 'Draft kept locally.',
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
              text: rec.copied ? 'Copied' : 'Copy text',
              onclick: (e) => { e.stopPropagation(); copyBody(report.body || '') },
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
    sync({ state: nextState, api: nextApi, basePath: nextBasePath, onStateChange: nextCb, onOpenThread: nextOpen } = {}) {
      const pathChanged = nextBasePath !== undefined && nextBasePath !== rec.basePath
      if (nextApi !== undefined) rec.api = nextApi
      if (nextBasePath !== undefined) rec.basePath = nextBasePath
      if (nextCb !== undefined) rec.onStateChange = nextCb
      if (nextOpen !== undefined) rec.onOpenThread = nextOpen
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
      clearTimeout(rec.copyTimer)
    },
  }
}
