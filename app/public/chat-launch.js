// A small, inert first frame while the module graph starts. The real Chats
// view replaces it in one draw; this never routes a link or issues a request.
;(() => {
  const entry = document.querySelector('[data-loam-app]')
  const url = new URL(location.href)
  const workspace = history.state?.workspace
  const show = url.pathname === '/' && !url.search && !url.hash && (!workspace || (workspace.tab === 'chats' && workspace.front === 'list'))
  let started = false
  async function start() {
    if (started) return
    started = true
    const styles = []
    for (const link of document.querySelectorAll('[data-loam-rel]')) {
      const rel = link.dataset.loamRel
      if (rel === 'stylesheet') styles.push(new Promise(resolve => {
        link.onload = link.onerror = resolve
      }))
      link.rel = rel
    }
    await Promise.all(styles)
    const script = document.createElement('script')
    script.type = 'module'
    script.src = entry.dataset.loamApp
    document.body.append(script)
  }
  if (!show) { start(); return }
  // Give the local preview a frame before parsing the full app. The timer
  // also starts a page opened in a background tab where rAF is suspended.
  requestAnimationFrame(() => requestAnimationFrame(start))
  setTimeout(start, 100)
  const template = document.getElementById('chat-launch')
  const view = template.content.cloneNode(true)
  const list = view.querySelector('.chat-launch-rows')
  // The same on-disk list as thread-local.js. The host refreshes it after paint.
  let rows = []
  try {
    const saved = JSON.parse(localStorage.getItem('loam.chats.launch.v1'))?.body?.threads
    if (Array.isArray(saved)) rows = saved.filter(row => row && !row.archived && typeof row.id === 'string').slice(0, 10)
  } catch { /* A fresh browser or blocked storage gets placeholders. */ }

  function section(title, group) {
    if (!group.length) return
    const heading = document.createElement('h2')
    heading.className = 'group-kicker kicker tt-section-heading'
    heading.textContent = title
    list.append(heading)
    for (const row of group) {
      const line = document.createElement('div')
      line.className = 'srow tt-row tt-quiet'
      const top = document.createElement('div')
      top.className = 'srow-top'
      const face = document.createElement('span')
      face.className = 'chat-launch-face'
      const label = document.createElement('div')
      label.className = row ? 'srow-title' : 'chat-launch-placeholder'
      if (row) label.textContent = typeof row.title === 'string' && row.title || 'New thread'
      top.append(face, label)
      line.append(top)
      list.append(line)
    }
  }
  section('Pinned', rows.filter(row => row.pinned))
  section('Recent', rows.length ? rows.filter(row => !row.pinned) : Array(5).fill(null))
  template.replaceWith(view)
})()
