import { h, icon } from './ui.js'
import { askAgentButton } from './error-handoff.js'

const SVG_NS = 'http://www.w3.org/2000/svg'

const MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

export function formatReleaseDate(isoDay) {
  if (typeof isoDay !== 'string') return ''
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(isoDay.trim())
  if (!match) return ''
  const year = Number(match[1])
  const month = Number(match[2])
  const day = Number(match[3])
  if (month < 1 || month > 12 || day < 1 || day > 31) return ''
  return `${MONTH_NAMES[month - 1]} ${day}, ${year}`
}

function safeExternalHref(raw) {
  if (typeof raw !== 'string') return null
  try {
    const url = new URL(raw.trim())
    return url.protocol === 'https:' || url.protocol === 'http:' ? url.href : null
  } catch {
    return null
  }
}

// Render inline Markdown (**bold**, `code`, [label](https://...)) into safe DOM
// nodes without innerHTML.
export function renderInlineMarkdown(text) {
  const input = String(text ?? '')
  if (!input) return []
  const out = []
  const tokenRe = /(\*\*([^*]+?)\*\*|`([^`]+?)`|\[([^\]]+?)\]\(((?:[^()\s]|\([^()\s]*\))+)\))/g
  let last = 0
  let match
  while ((match = tokenRe.exec(input)) !== null) {
    if (match.index > last) out.push(input.slice(last, match.index))
    if (match[2] !== undefined) {
      out.push(h('strong', {}, ...renderInlineMarkdown(match[2])))
    } else if (match[3] !== undefined) {
      out.push(h('code', { class: 'whats-new-code', text: match[3] }))
    } else if (match[4] !== undefined) {
      const href = safeExternalHref(match[5])
      if (href) {
        out.push(h('a', {
          class: 'quietlink',
          href,
          target: '_blank',
          rel: 'noopener noreferrer',
          text: match[4],
        }))
      } else {
        out.push(match[4])
      }
    }
    last = tokenRe.lastIndex
  }
  if (last < input.length) out.push(input.slice(last))
  return out
}

function svgEl(tag, attrs = {}, children = []) {
  const node = document.createElementNS(SVG_NS, tag)
  for (const [key, value] of Object.entries(attrs)) {
    if (value !== null && value !== undefined && value !== false) node.setAttribute(key, String(value))
  }
  for (const child of children) {
    if (child) node.append(child)
  }
  return node
}

// A small 3D isometric release parcel styled purely with Loam's active theme
// tokens (zero inline styles so CSP stays strict). Plays a calm float + lift +
// glint sequence on arrival and rests quietly; stops under reduced motion.
export function updateBannerGlyph() {
  return svgEl('svg', {
    class: 'wn-3d-svg',
    viewBox: '0 0 40 40',
    width: '36',
    height: '36',
    'aria-hidden': 'true',
    focusable: 'false',
  }, [
    svgEl('ellipse', { class: 'wn-3d-shadow', cx: '20', cy: '35.2', rx: '10.8', ry: '2.3' }),
    svgEl('g', { class: 'wn-3d-body' }, [
      svgEl('g', { class: 'wn-3d-base' }, [
        svgEl('path', { class: 'wn-3d-inner-glow', d: 'M10.4 18.6 L20 13.6 L29.6 18.6 L20 23.6 Z' }),
        svgEl('path', { class: 'wn-3d-face-left', d: 'M8.5 19.2 L20 25.3 L20 33.4 L8.5 27.3 Z' }),
        svgEl('path', { class: 'wn-3d-face-right', d: 'M31.5 19.2 L20 25.3 L20 33.4 L31.5 27.3 Z' }),
        svgEl('path', { class: 'wn-3d-ribbon-left', d: 'M13.2 21.7 L15.8 23.1 L15.8 31.2 L13.2 29.8 Z' }),
        svgEl('path', { class: 'wn-3d-ribbon-right', d: 'M26.8 21.7 L24.2 23.1 L24.2 31.2 L26.8 29.8 Z' }),
        svgEl('path', { class: 'wn-3d-edge', d: 'M20 25.3 L20 33.4' }),
      ]),
      svgEl('g', { class: 'wn-3d-cap' }, [
        svgEl('path', { class: 'wn-3d-cap-left', d: 'M7.4 16.5 L20 23.1 L20 25.5 L7.4 18.9 Z' }),
        svgEl('path', { class: 'wn-3d-cap-right', d: 'M32.6 16.5 L20 23.1 L20 25.5 L32.6 18.9 Z' }),
        svgEl('path', { class: 'wn-3d-cap-top', d: 'M20 9.9 L32.6 16.5 L20 23.1 L7.4 16.5 Z' }),
        svgEl('path', { class: 'wn-3d-cap-facet', d: 'M20 11.7 L29.2 16.5 L20 21.3 L10.8 16.5 Z' }),
        svgEl('path', { class: 'wn-3d-sheen', d: 'M15.4 12.3 L18.4 10.7 L24.8 20.6 L21.8 22.2 Z' }),
        svgEl('path', { class: 'wn-3d-specular', d: 'M8.1 16.5 L20 22.7 L31.9 16.5' }),
      ]),
    ]),
    svgEl('path', {
      class: 'wn-3d-glint',
      d: 'M31.6 4.8 L32.4 7.7 L35.3 8.5 L32.4 9.3 L31.6 12.2 L30.8 9.3 L27.9 8.5 L30.8 7.7 Z',
    }),
    svgEl('circle', { class: 'wn-3d-dot', cx: '9.4', cy: '9.6', r: '1.25' }),
  ])
}

export function createWhatsNew({ api, changed, openSettings }) {
  const st = {
    data: null,
    loading: false,
    loaded: false,
    error: '',
    dismissedVersion: null,
    seenInFlight: null,
  }
  let loadPromise = null

  function activeBanner() {
    const banner = st.data?.banner ?? null
    if (!banner?.version) return null
    if (st.dismissedVersion && st.dismissedVersion === banner.version) return null
    return banner
  }

  async function load({ quiet = false } = {}) {
    if (loadPromise) return loadPromise
    st.loading = true
    if (!quiet) st.error = ''
    loadPromise = (async () => {
      try {
        const next = await api('GET', '/update/releases')
        st.data = next && typeof next === 'object' ? next : null
        st.loaded = true
        st.error = ''
        if (st.data?.banner?.version && st.dismissedVersion === st.data.banner.version) {
          st.data = { ...st.data, banner: null }
        }
      } catch (err) {
        if (!quiet) {
          st.error = [404, 405].includes(err?.status)
            ? 'Release notes aren’t available on this server yet.'
            : (err?.message || 'Couldn’t load release notes.')
        }
      } finally {
        st.loading = false
        loadPromise = null
        changed()
      }
      return st.data
    })()
    return loadPromise
  }

  async function markSeen(reason = 'opened', version = null) {
    const target = version || st.data?.banner?.version || st.data?.current_version || null
    if (!target) return
    st.dismissedVersion = target
    if (st.data?.banner?.version === target) {
      st.data = { ...st.data, banner: null, seen_version: target }
    }
    changed()
    if (st.seenInFlight === `${target}:${reason}`) return
    st.seenInFlight = `${target}:${reason}`
    try {
      const updated = await api('POST', '/update/releases/seen', { version: target, reason })
      if (updated && typeof updated === 'object') {
        st.data = updated
        st.loaded = true
      }
    } catch {
      // Keep the banner dismissed locally; next focus/load reconciles with host.
    } finally {
      if (st.seenInFlight === `${target}:${reason}`) st.seenInFlight = null
      changed()
    }
  }

  async function opened() {
    if (!st.loaded) await load({ quiet: false })
    const banner = activeBanner()
    if (banner?.version) {
      await markSeen('opened', banner.version)
    }
  }

  function applyEvent(event) {
    if (!event || event.type !== 'update.whats_new') return
    if (!st.data) {
      load({ quiet: true })
      return
    }
    const nextBanner = event.banner && typeof event.banner === 'object' ? event.banner : null
    const nextSeen = typeof event.seen_version === 'string' ? event.seen_version : st.data.seen_version
    if (!nextBanner) st.dismissedVersion = nextSeen || st.dismissedVersion
    else st.dismissedVersion = null
    st.data = { ...st.data, seen_version: nextSeen, banner: nextBanner }
    changed()
  }

  function summary() {
    const version = st.data?.current_version
    return version ? `Loam ${version}` : 'Release notes'
  }

  function bannerView() {
    const banner = activeBanner()
    if (!banner) return null
    return h('div', {
      class: 'update-banner',
      key: `update-banner:${banner.version}`,
      role: 'region',
      'aria-label': `Loam updated to ${banner.version}`,
    },
      h('button', {
        type: 'button',
        class: 'update-banner-main',
        'aria-label': `Loam updated to ${banner.version}. See what’s new`,
        onclick: () => {
          openSettings?.('whats-new')
        },
      },
        h('span', { class: 'update-banner-icon', 'aria-hidden': 'true' }, updateBannerGlyph()),
        h('span', { class: 'update-banner-copy' },
          h('span', { class: 'update-banner-title', text: `Loam updated to ${banner.version}` }),
          h('span', { class: 'update-banner-sub', text: 'See what’s new' })),
        h('span', { class: 'update-banner-chevron', 'aria-hidden': 'true' }, icon.chevronRight(11))),
      h('button', {
        type: 'button',
        class: 'update-banner-close',
        'aria-label': `Dismiss update notice for Loam ${banner.version}`,
        text: '×',
        onclick: () => markSeen('dismissed', banner.version),
      }))
  }

  function renderItem(item, idx) {
    return h('li', { class: 'whats-new-item', key: `item:${idx}` },
      item.audience ? h('div', { class: 'whats-new-audience', text: item.audience }) : null,
      h('p', { class: 'whats-new-text' }, ...renderInlineMarkdown(item.text)))
  }

  function renderRelease(release) {
    const dateText = formatReleaseDate(release.date)
    const major = Array.isArray(release.major) ? release.major : []
    const small = release.latest && Array.isArray(release.small) ? release.small : []
    const fullHref = safeExternalHref(release.url)
    return h('article', {
      class: `card whats-new-release${release.latest ? ' whats-new-latest' : ' whats-new-earlier'}`,
      key: `release:${release.version}`,
    },
      h('header', { class: 'whats-new-release-head' },
        h('div', { class: 'whats-new-release-meta' },
          release.latest ? h('span', { class: 'kicker whats-new-badge', text: 'Current release' }) : null,
          h('div', { class: 'whats-new-version-row' },
            h('h3', {
              class: release.latest ? 'display whats-new-version' : 'whats-new-version-sub',
              text: `Loam ${release.version}`,
            }),
            dateText ? h('time', { class: 'note whats-new-date', datetime: release.date, text: dateText }) : null)),
        fullHref ? h('a', {
          class: 'quietlink whats-new-full-link',
          href: fullHref,
          target: '_blank',
          rel: 'noopener noreferrer',
          'aria-label': `Full notes for Loam ${release.version} on GitHub`,
        }, 'Full notes', icon.external(13)) : null),
      major.length ? h('div', { class: 'whats-new-group whats-new-group-major' },
        release.latest ? h('h4', { class: 'kicker whats-new-group-label', text: 'Major updates' }) : null,
        h('ul', { class: 'whats-new-list whats-new-major' }, ...major.map(renderItem))) : null,
      small.length ? h('div', { class: `whats-new-group whats-new-group-small${major.length ? ' has-divider' : ''}` },
        h('h4', { class: 'kicker whats-new-group-label', text: 'Smaller improvements' }),
        h('ul', { class: 'whats-new-list whats-new-small' }, ...small.map(renderItem))) : null,
      !major.length && !small.length
        ? h('p', { class: 'note whats-new-empty-release', text: 'Maintenance and behind-the-scenes improvements.' })
        : null)
  }

  function view({ back = true, settingsBack, settingsHead } = {}) {
    const data = st.data
    const releases = Array.isArray(data?.releases) ? data.releases : []
    const latest = releases.find(r => r.latest) ?? releases[0] ?? null
    const earlier = releases.filter(r => r !== latest)
    const allHref = safeExternalHref(data?.all_url)
    const subtitle = data?.current_version
      ? `Running Loam ${data.current_version}.`
      : 'Recent releases on this Loam.'

    return [
      back ? settingsBack('Settings', 'root') : null,
      settingsHead('What’s new', subtitle),
      st.loading && !st.loaded
        ? h('p', { class: 'note', role: 'status', text: 'Reading release notes…' })
        : st.error && !releases.length
          ? h('section', { class: 'card whats-new-error', role: 'status' },
              h('p', { text: st.error }),
              askAgentButton({
                message: st.error,
                surface: 'settings-whats-new',
                page: 'Settings › What’s new',
                inThread: false,
                variant: 'pill',
              }))
          : !releases.length
            ? h('section', { class: 'card whats-new-empty' },
                h('p', { class: 'note', text: 'No release notes are bundled on this install yet.' }))
            : h('div', { class: 'whats-new-feed' },
                latest ? renderRelease(latest) : null,
                earlier.length ? h('section', { class: 'whats-new-earlier-section', 'aria-labelledby': 'whats-new-earlier-heading' },
                  h('h3', { class: 'kicker whats-new-section-label', id: 'whats-new-earlier-heading', text: 'Earlier major updates' }),
                  h('div', { class: 'whats-new-earlier-list' }, ...earlier.map(renderRelease))) : null,
                allHref ? h('p', { class: 'whats-new-foot' },
                  h('a', {
                    class: 'quietlink whats-new-all-link',
                    href: allHref,
                    target: '_blank',
                    rel: 'noopener noreferrer',
                  }, 'All release notes on GitHub', icon.external(13))) : null),
    ]
  }

  return { st, load, opened, markSeen, applyEvent, activeBanner, summary, bannerView, view }
}
