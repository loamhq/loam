// A small, inert first frame while the module graph starts. The real Chats
// view replaces it in one draw; this never routes a link or issues a request.
;(() => {
  const url = new URL(location.href)
  // The sign-in link deliberately bypasses the local shell. Once the portal
  // has let this page through, restore the original address.
  if (url.searchParams.has('loam-signin')) {
    url.searchParams.delete('loam-signin')
    history.replaceState(history.state, '', url)
  }
  const workspace = history.state?.workspace
  if (url.pathname !== '/' || url.search || url.hash || (workspace && (workspace.tab !== 'chats' || workspace.front !== 'list'))) return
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
