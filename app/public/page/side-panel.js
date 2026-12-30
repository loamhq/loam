import { mount as mountFiles } from './files.js'
import { mount as mountComposer } from './composer.js'
import { mount as mountTranscript } from './transcript.js'
import { mount as mountSheets } from './sheets.js'
import { mount as mountConversation } from './conversation.js'
import { createApps, canFrame, buildAppThread, appURL, findAppByURL, missingAppMessage } from '../apps.js'
import { createAttachments, carriesFiles, filesFrom } from '../attach.js'
import { createProfiles, mountProfile } from '../agent-profile.js'
import { createSchedules } from '../schedules.js'
import { createActivity } from '../activity.js'
import { createMessageState } from '../chat-ui.js'
import { fileView, folderView, fileHeaderParts, hasCustomFileViewer, openFileMenu, nameOf, parentOf, splitPath, ROOT_LOOK } from '../files.js'
import { agentLook } from '../sessions.js'
import { h, icon, blob } from '../ui.js'
import { copyText } from '../clipboard.js'
import { panelDOM } from '../panels.js'
import { historyBackButton } from '../panel-history.js'
import { renderPanel, itemDescriptor, itemHref } from '../panel-items.js'
import { anchorOf } from '../markdown.js'

export function mountSidePanel(base, activityOptions) {
  const local = { screen: 'home', mainItem: null, attach: createAttachments(), sheet: null, pop: null, editor: false,
    draftFocused: false, dragging: false, lastNotice: null, profileAgent: null }
  const state = new Proxy(local, {
    get: (target, name) => name === 'collapsed' ? false : Object.hasOwn(target, name) ? target[name] : base.state[name],
    set: (target, name, value) => {
      target[name] = value
      return true
    },
  })
  const modules = [], own = { panelId: 'side', state, root: panelDOM('side') }
  own.panelDOM = own.root
  const messageState = createMessageState()
  own.messageState = messageState; own.longMine = messageState.long
  const host = new Proxy(own, {
    get: (target, name) => {
      if (Object.hasOwn(target, name)) return target[name]
      const part = modules.findLast(part => name in part)
      if (part) return part[name]
      // Lazy calls let mounts refer to a service that is installed afterwards.
      if (['draft', 'activeThread', 'growDraft', 'syncDraftHeight', 'composer', 'copyButton', 'foldCard', 'toolNode', 'itemNode', 'turnFacts', 'keyOf', 'openBlocks', 'fileFieldFor', 'applyTool', 'embedFor', 'fileDictation', 'filesHome', 'openSheet', 'closeSheet', 'closeMenus'].includes(name))
        return (...args) => host[name](...args)
      return base[name]
    },
    set: (target, name, value) => { target[name] = value; return true },
  })
  // Plugin renderers receive the mount that owns their field, rather than a
  // closure over the first composer on the page. The player is drawn once.
  own.registry = new Proxy(base.registry, { get: (target, name) => name === 'draw'
    ? (place, context) => place === 'app.overlay' && context.slot === 'player' ? [] : target.draw(place, { ...context, host })
    : typeof target[name] === 'function' ? target[name].bind(target) : target[name] })
  own.fieldActivity = target => own.registry.draw('composer.tool', { slot: 'state', target }).at(-1) ?? null
  own.activeThread = () => state.screen === 'threads' ? own.threads.st.open : null
  own.saveDraft = () => { if (own.activeThread()) own.threads.saveCompose() }
  own.goHome = own.goChats = () => base.panels.close()
  own.goProfile = id => base.panels.openSide({ kind: 'profile', id })
  own.goFiles = (...args) => modules[0].goFiles(...args)
  own.goApps = () => base.panels.close()
  own.chooseFiles = input => { host.closeMenus(); input.value = ''; input.click() }
  own.picked = input => { const entries = [...(input.files ?? [])].map(file => ({ file, name: file.name })); input.value = ''; return own.intake(entries) }
  own.intake = entries => base.intakeFor(host, entries)
  own.dragProps = () => ({
    ondragover: event => { if (!carriesFiles(event.dataTransfer)) return; event.preventDefault(); state.dragging = true; base.schedule() },
    ondragleave: event => { if (!event.currentTarget.contains(event.relatedTarget)) { state.dragging = false; base.schedule() } },
    ondrop: event => { if (!carriesFiles(event.dataTransfer)) return; event.preventDefault(); event.stopPropagation(); state.dragging = false; own.intake(filesFrom(event.dataTransfer)) },
  })
  own.provide = (group, service) => {
    const entry = service; modules.push(entry); base.schedule()
    return { remove: () => { const at = modules.indexOf(entry); if (at >= 0) modules.splice(at, 1); base.schedule() } }
  }
  modules.push(mountFiles(host, { navigation: false }))
  // goFiles above is a lazy reference to this mount.
  own.goFiles = modules[0].goFiles
  modules.push(mountComposer(host), mountTranscript(host), mountSheets(host))
  own.threads = mountConversation(host, {
    messageState, dom: own.root, sidePanel: true, side: () => base.panels,
    navigate: item => base.panels.openSide(item), visible: () => base.panels.visible(),
    address: id => {
      if (!id) return
      state.mainItem = { kind: 'thread', id }
      base.panels.st.side = item()
      base.recordSide(item())
    },
    missing: () => base.panels.close(),
    viewAddress: () => base.recordSide(item()),
    enter: item => { state.mainItem = item; host.files.closeFile(); state.screen = 'threads'; state.sheet = null; base.schedule() },
    leave: () => base.panels.close(),
  })
  own.apps = createApps({ registry: own.registry, api: base.api, redraw: base.schedule, wide: () => true,
    isCurrent: () => state.screen === 'apps',
    panel: 'side', historyButton: () => base.backButton('side'), panelControls: closeMenu => base.panels.controls({ closeMenu }),
    avatar: id => blob(agentLook(id, state.agents), { size: 40, font: 18 }), agentName: id => state.agents.list.find(a => a.id === id)?.name ?? id,
    newThread: () => buildAppThread(base.threads, base.state.agents.list), copy: copyText, leave: () => base.panels.close(), navigate: item => base.panels.openSide(item), side: () => base.panels,
  })
  own.profiles = createProfiles({ api: base.api, redraw: base.schedule, changedAgent: base.changedAgent })
  own.profileThreads = base.threads
  own.profileActivity = createActivity({ ...activityOptions, scoped: true,
    openChat: row => own.threads.open(row.id), openThread: id => own.threads.open(id),
    openRef: ref => host.openFileRef(ref) })
  own.schedules = createSchedules({ api: base.api, redraw: base.schedule, openFile: file => host.goFiles(file.root, file.path, { isFile: true }) })
  const profile = mountProfile(host)
  own.profilePane = () => h('div', { class: 'pane-body' }, h('div', { class: 'profile-body' }, ...profile.body(state.profileAgent)))
  let request = 0
  function item() {
    const at = state.mainItem
    if (at?.kind === 'file' && host.files.st.file) return { ...at, mode: host.files.st.file.mode }
    if (at?.kind === 'app' && own.apps.st.selected) return { kind: 'app', app: own.apps.st.selected, url: at.url }
    return at?.kind === 'thread' ? { ...at, view: own.threads.currentView() } : at
  }
  function clear() {
    request++; state.mainItem = null
    host.registry.emit('field.reset', { host }); own.threads.close({ navigate: false }); host.files.closeFile(); own.apps.st.selected = null
    state.screen = 'home'; state.editor = false; state.pop = null; state.sheet = null
  }
  function open(item) {
    const ticket = ++request
    state.mainItem = itemDescriptor(item)
    own.apps.st.selected = null
    if (item.kind === 'thread') {
      const pending = own.threads.open(item.id, { routed: true, push: false, message: item.message, focusMessage: item.focusMessage })
      if (item.view) own.threads.setView(item.view)
      return pending
    }
    own.threads.close({ navigate: false })
    host.files.closeFile()
    if (item.kind === 'file') return host.goFiles(item.root, item.path, { isFile: true, row: item.row, fragment: item.fragment, mode: item.mode, push: false, routed: true })
    if (item.kind === 'profile') {
      state.screen = 'profile'; state.profileAgent = item.id
      own.profiles.load('agent', item.id, { tab: item.profileTab, skills: item.profileSkills })
      own.profileActivity.filter('agent', item.id)
      return
    }
    state.screen = item.kind === 'app' ? 'apps' : 'item'
    if (item.kind !== 'app') { base.schedule(); return }
    if (item.app && item.app.kind !== 'plugin') return own.apps.open(item.app, null, { routed: true, recordOpen: Boolean(item.recordOpen) })
    const url = appURL(item.url ?? item.app?.url)
    own.apps.st.selected = null; own.apps.st.frameError = ''
    own.apps.load().then(() => {
      if (request !== ticket) return
      if (own.apps.st.error) return
      const app = findAppByURL(own.apps.st.apps, url)
      if (app && canFrame(app)) own.apps.open(app, null, { routed: true, recordOpen: Boolean(item.recordOpen) })
      else if (app) { own.apps.st.frameError = 'This app opens in a browser.'; base.schedule() }
      else { own.apps.st.frameError = missingAppMessage(url); base.schedule() }
    })
  }
  function guard(retry) {
    if (!host.files.dirty()) return true
    host.files.guard(null); host.files.st.sheet.proceed = host.proceedThen(retry); return false
  }
  function transfer(to, id) {
    own.threads.transferTo(to.threads, id)
  }
  function sideLabel(f, at) {
    // A plugin root's file is named by its row and placed by its `place`
    // (a doc on another Loam has no folder here, 2026-11-17).
    const ownRoot = f?.plugin ? host.files.pluginRoot?.(f.root) : null
    const label = f ? (f.plugin ? f.row?.name ?? nameOf(f.path) : nameOf(f.path)) : at?.id ?? 'Files'
    const location = f ? (f.plugin ? f.row?.place ?? ownRoot?.name ?? f.root : [ROOT_LOOK[f.root]?.name ?? f.root, ...splitPath(parentOf(f.path))].join(' / ')) : ''
    return { label, location }
  }
  function renderSideHeader({ label: customLabel, location: customLocation, actions = [], includeMenu = true } = {}) {
    const at = item(), f = host.files.st.file
    const fallback = sideLabel(f, at)
    const label = customLabel ?? fallback.label
    const location = customLocation ?? fallback.location
    const controls = base.panels.controls()
    const extra = Array.isArray(actions) ? actions.filter(Boolean) : [actions].filter(Boolean)
    const back = at?.kind === 'profile' && own.profiles.st.skillsOpen && Array.isArray(own.profiles.st.data?.files?.skills?.items)
      ? historyBackButton({ title: `Back to ${own.profiles.st.data?.identity?.display || 'profile'}`, label: 'Back', go: () => profile.closeSkills() })
      : base.backButton('side')
    return h('header', { class: 'side-head' },
      back, h('span', { class: 'side-face', 'aria-hidden': 'true' }, icon.file(20)),
      h('div', { class: 'side-heading' }, h('strong', { text: label }), h('span', { text: location, title: location })),
      ...extra, controls[0], controls[1], includeMenu && f ? h('button', { class: 'iconbtn ghost', title: 'Item actions', 'aria-label': 'Item actions', onclick: () => openFileMenu(host.files, f, host.filesHome(), { side: true }) }, icon.dots(18)) : null, controls[2])
  }
  function header(fileActions) {
    return renderSideHeader({ actions: fileActions })
  }
  function view() {
    const f = host.files.st.file
    const fileTools = f ? host.fileDictation() : null
    const home = f ? host.filesHome() : null
    const at = item()
    const customViewer = f && !f.error
      ? hasCustomFileViewer(host.files, f.loading ? { ...f, loading: false } : f, { wide: true, side: true, go: host.goFiles, home })
      : false
    const headerParts = f && !customViewer
      ? fileHeaderParts(host.files, f, { wide: true, side: true, go: host.goFiles, home, readAloud: fileTools?.readAloud })
      : null
    const panelHeader = f && !customViewer ? host.registry.reduce('files.action', { slot: 'toolbar', file: f, files: host.files,
      defaultView: () => header(headerParts.actions),
    }, null) : (customViewer || ['thread', 'app'].includes(at?.kind)) ? null : header()
    return renderPanel({ host, item: at, header: panelHeader, context: { fileTools, headerParts },
      after: [...(at?.kind === 'profile' ? own.profileActivity.dialogNodes() : []), host.editorNodes(), ...host.sheetNodes()] })
  }
  own.filePanelView = (fileTools, headerParts = null) => {
    const f = host.files.st.file
    if (!f) return folderView(host.files, { wide: true, go: host.goFiles, home: host.filesHome() })
    const { label, location } = sideLabel(f, item())
    const sideChrome = {
      label,
      location,
      back: () => base.backButton('side'),
      actions: () => base.panels.panelActions(),
      controls: () => base.panels.controls(),
      closeButton: () => base.panels.controls().at(-1),
      header: (opts = {}) => renderSideHeader(opts),
    }
    const sideFallbackHeader = () => {
      const parts = fileHeaderParts(host.files, f, { wide: true, side: true, go: host.goFiles, home: host.filesHome(), readAloud: fileTools?.readAloud })
      return header(parts.actions)
    }
    return fileView(host.files, { wide: true, side: true, sideChrome, sideFallbackHeader, headerParts, field: host.fileFieldFor, home: host.filesHome(), go: host.goFiles, onLink: host.openFileRef,
      onTool: host.applyTool, embed: host.embedFor, ...fileTools })
  }

  function afterRender() {
    if (state.screen === 'threads') own.threads.afterRender()
    if (state.screen === 'profile') { profile.syncFocus(); own.profileActivity.syncDialog() }
    host.fitToolOutputs(); host.fitMine()
    const f = host.files.st.file
    if (f?.fragment && !f.loading) {
      const heading = [...(own.root.querySelectorAll('.anchored') ?? [])].find(node => node.getAttribute('data-anchor') === anchorOf(f.fragment.replace(/^\^/, '')))
      heading?.scrollIntoView({ block: 'start' }); f.fragment = null
      f.landed = heading?.getAttribute('data-anchor') ?? null
    }
  }
  function onAgentRenamed(prevId, nextId) {
    if (!prevId || !nextId || prevId === nextId) return
    if (state.profileAgent === prevId) {
      state.profileAgent = nextId
      if (state.mainItem?.kind === 'profile' && state.mainItem.id === prevId) {
        state.mainItem = { ...state.mainItem, id: nextId }
        const cur = base.workspaceHistory.current('side')
        if (cur?.data?.item?.kind === 'profile' && cur.data.item.id === prevId) {
          cur.data.item = { ...cur.data.item, id: nextId }
          cur.href = itemHref(cur.data.item)
          base.workspaceHistory.save()
        }
      }
      if (own.profiles.st.target?.kind === 'agent' && own.profiles.st.target.id === prevId) {
        own.profiles.st.target = { ...own.profiles.st.target, id: nextId }
      }
      own.profileActivity.filter('agent', nextId)
      if (own.profiles.st.manageSchedules || own.schedules.st.agent === prevId) own.schedules.load(nextId)
    }
  }
  return { host, threads: own.threads, setView: own.threads.setView, item, open, clear, guard, transfer, view, afterRender, onAgentRenamed,
    pending: () => Boolean(own.threads.st.open?.creating || own.threads.st.open?.createFailed), empty: () => state.screen === 'threads' && !own.threads.st.open }
}
