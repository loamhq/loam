import test from 'node:test'
import assert from 'node:assert/strict'
import { once } from 'node:events'
import { createProfiles, mountProfile, profileStatus } from '../public/agent-profile.js'
import { createAgents } from '../public/sessions.js'
import { buildAppThread } from '../public/apps.js'
import { createApp } from '../src/server.js'
import { readConfig } from '../src/config.js'
import { fakeBroker, appAgainst, closing, TOKEN } from './harness.js'
import { listedManifest } from './audio-plugins.mjs'
import { readAloudApp } from './audio-servers.mjs'
import { readAloudConfig } from './key-fixture.js'
import { agentVoiceFrom } from '../../plugins/_listed/read-aloud/server/app.js'
import { PREBUILT_VOICES } from '../../plugins/_listed/read-aloud/page/document-speech.js'
import { createActivity } from '../public/activity.js'
import { mount as mountSettings } from '../public/page/settings.js'
import { installDom } from './fakedom.js'
import { h } from '../public/ui.js'
import { text, all } from './browser.js'

test('the Nightly reviewer row labels the effective provider', () => {
  installDom()
  const reviewer = { name: 'Nightly reviewer', provider: 'antigravity', effective: { provider: 'antigravity' } }
  const settings = mountSettings({
    state: { agents: { list: [] }, providers: [{ id: 'antigravity', name: 'Antigravity' }, { id: 'codex', name: 'Codex' }] },
    settingsProfiles: { st: { reviewer } },
  })
  const value = () => {
    const page = h('div', {}, settings.settingsAgents())
    const row = all(page, 'setrow').find(row => text(all(row, 'setrow-title')[0]) === reviewer.name)
    return all(row, 'setrow-value').map(text)
  }
  assert.deepEqual(value(), ['Antigravity'])
  reviewer.provider = null
  reviewer.effective.provider = 'codex'
  assert.deepEqual(value(), ['Codex'])
  reviewer.provider = 'antigravity'
  assert.deepEqual(value(), ['Codex'])
  reviewer.effective.provider = null
  assert.deepEqual(value(), [])
})

test('all profile relays preserve bearer, by, encoded ids, error sentences and no-store', async t => {
  const paths=['/agents/test agent','/engineers','/engineers/Project name','/system/reviewer','/plugins/test-plugin/agents','/plugins/test-plugin/agents/test-agent']
  const broker=await fakeBroker(new Proxy({}, {get:()=> (req,res,url,raw)=>{res.writeHead(req.method==='PATCH'?409:200,{'content-type':'application/json'});res.end(raw||'{"ok":true}')}}))
  const app=await appAgainst(broker);t.after(closing(app,broker))
  for (const path of paths) for (const method of ['GET','PATCH']) {
    const body={display:'Taken',by:'test-agent'}
    const response=await fetch(app.url+'/api'+path,{method,headers:{'content-type':'application/json'},...(method==='PATCH'?{body:JSON.stringify(body)}:{})})
    assert.equal(response.status,method==='PATCH'?409:200)
    assert.equal(response.headers.get('cache-control'),'no-store')
    const seen=broker.seen.at(-1);assert.equal(seen.path,'/v1'+path);assert.equal(seen.auth,`Bearer ${TOKEN}`)
    if(method==='PATCH') assert.deepEqual(JSON.parse(seen.body),body)
  }
})

test('reviewer instructions open in Settings even though the System folder is hidden', async t => {
  let present = true
  const broker = await fakeBroker({ 'GET /v1/files/read': (req, res, url) => {
    assert.equal(url.searchParams.get('root'), 'system')
    assert.equal(url.searchParams.get('path'), 'Reviewer/CLAUDE.md')
    res.writeHead(present ? 200 : 404, { 'content-type': 'application/json' })
    res.end(JSON.stringify(present ? { text: 'Read one workspace.' } : { error: 'missing' }))
  } })
  const app = await appAgainst(broker)
  t.after(closing(app, broker))
  const read = () => fetch(app.url + '/api/system/reviewer/instructions?path=elsewhere')
  assert.equal((await fetch(app.url + '/api/files/stat?root=system&path=Reviewer%2FCLAUDE.md')).status, 404)
  assert.deepEqual(await (await read()).json(), { text: 'Read one workspace.' })
  present = false
  const gone = await read()
  assert.equal(gone.status, 200)
  assert.deepEqual(await gone.json(), { text: null })
})

test('late profile loads and writes never replace a newly opened profile; conflicts preserve edit', async () => {
  let answerLoad,answerWrite,fail=false
  const changes=[]
  const api=async(method,path)=>{
    if(method==='GET'&&path==='/agents/first?part=core') return new Promise(resolve=>answerLoad=resolve)
    if(method==='PATCH') {
      if(fail) throw Object.assign(new Error('That name belongs to another agent.'),{status:409})
      return new Promise(resolve=>answerWrite=resolve)
    }
    return {agent:{id:'second'},identity:{display:'Second'}}
  }
  const c=createProfiles({api,redraw(){},changedAgent:a=>changes.push(a)})
  const first=c.load('agent','first');await c.load('agent','second');answerLoad({agent:{id:'first'}});await first
  assert.equal(c.st.data.agent.id,'second')
  c.st.edit={field:'display',value:'Taken'};fail=true
  assert.equal(await c.patch({display:'Taken'}),false)
  assert.equal(c.st.edit.value,'Taken');assert.equal(c.st.error,'That name belongs to another agent.')
  fail=false;const write=c.patch({display:'Renamed'});await c.load('agent','third');answerWrite({agent:{id:'second',name:'Renamed'}});await write
  assert.equal(c.st.target.id,'third');assert.equal(c.st.data.identity.display,'Second');assert.equal(changes[0].name,'Renamed')
})

test('a schedule refresh that settles after navigation cannot overwrite the new profile', async () => {
  let finishRefresh, schedReads = 0
  const c = createProfiles({ redraw() {}, api: async (method, path) => {
    if (method === 'PATCH') return { schedule: {} }
    if (path === '/agents/first?part=schedule' && ++schedReads === 2) return new Promise(resolve => { finishRefresh = resolve })
    const id = path.split('?')[0].split('/').at(-1)
    return { agent: { id }, schedule: [] }
  } })
  await c.load('agent', 'first')
  const pending = c.patch({ enabled: false }, '/schedules/first/reflection')
  await new Promise(resolve => setImmediate(resolve))
  await c.load('agent', 'second')
  finishRefresh({ agent: { id: 'first' }, schedule: [{ name: 'stale' }] }); await pending
  assert.equal(c.st.data.agent.id, 'second')
  assert.deepEqual(c.st.data.schedule, [])
  assert.equal(c.st.busy, false)
})

test('plugin fields and engineer patch responses update from their authoritative answer', async () => {
  const c=createProfiles({redraw(){},api:async(method,path,body)=>{
    if(method==='GET') return {plugins:[{id:'voice-plugin',values:{voice:'Kore'}}]}
    if(path.startsWith('/plugins')) return {plugin:'voice-plugin',values:{voice:'Puck'}}
    return {engineers:[{project:'Notebook',effective:{provider:'codex'}}],default:{},applies:'From the next job.'}
  }})
  await c.load('agent','test');await c.patch({values:{voice:'Puck'}},'/plugins/voice-plugin/agents/test')
  assert.equal(c.st.data.plugins[0].values.voice,'Puck')
  await c.load('engineer','Notebook');await c.patch({provider:'codex'})
  assert.equal(c.st.data.effective.provider,'codex');assert.equal(c.st.data.applies,'From the next job.')
})

test('speech requests and lookups use stored plugin voice, with legacy and document fallbacks', async t => {
  let stored={voice:'Puck'},on=true
  const broker=await fakeBroker({'GET /v1/plugins/read-aloud/agents/test-agent':(req,res)=>{res.writeHead(200,{'content-type':'application/json'});res.end(JSON.stringify({on,stored,values:{voice:'Charon'}}))}})
  const fs=await import('node:fs/promises'),os=await import('node:os'),path=await import('node:path')
  const dir=await fs.mkdtemp(path.join(os.tmpdir(),'voice-token-')),tokenFile=path.join(dir,'token');await fs.writeFile(tokenFile,TOKEN+'\n')
  t.after(()=>fs.rm(dir,{recursive:true,force:true}))
  // Read aloud's own server asks the broker, as the page reads it (1.1.0).
  const calls=[],speech={request:async body=>(calls.push(body),{status:200,body}),peek:async body=>(calls.push(body),{status:200,body}),stop(){}}
  const app=await readAloudApp({config:readAloudConfig({}),speech,agentVoice:agentVoiceFrom({brokerUrl:broker.url,brokerTokenFile:tokenFile})})
  t.after(closing(app,broker))
  const call=async(route,body)=>{const r=await fetch(`${app.url}${route}`,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(body)});assert.equal(r.status,200);return r.json()}
  for(const route of ['/speech','/speech/lookup']) assert.equal((await call(route,{agent:'test-agent',voice:'Kore'})).voice,'Puck')
  stored={};assert.equal((await call('/speech',{agent:'test-agent'})).voice,undefined)
  on=false;stored={voice:'Puck'};assert.equal((await call('/speech',{agent:'test-agent',voice:'Kore'})).voice,'Kore')
  assert.equal((await call('/speech',{source:'document',agent:'test-agent',voice:'Aoede'})).voice,'Aoede')
  assert.equal(calls.length,5)
  assert.ok(broker.seen.every(r=>r.auth===`Bearer ${TOKEN}`))
})

test('read-aloud manifest declares precisely the supported voices through the ordinary profile place', async () => {
  const p=await listedManifest('read-aloud')
  assert.ok(p.places.includes('agent.profile'))
  assert.deepEqual(p.agent_settings[0].choices.map(c=>c.id),PREBUILT_VOICES)
  assert.equal(p.agent_settings[0].default,'Charon')
})

test('Recent limits the combined feed and engineer jobs remain filtered by project', async () => {
  installDom()
  const c=createActivity({redraw(){},agents:()=>[],avatar:()=>h('span'),api:async()=>({items:[{id:'a',kind:'job',project:'A',title:'First job',ts:'2026-11-13T00:00:00Z'},{id:'b',kind:'job',project:'B',title:'Other job',ts:'2026-11-12T00:00:00Z'}],jobs:{slots:[],queue:[],landing:[]},next_offset:null})})
  await c.load()
  assert.equal(all(c.view({embedded:true,limit:1}),'activity-item').length,1)
  const view=c.view({embedded:true,project:'B'});assert.match(text(view),/Other job/);assert.doesNotMatch(text(view),/First job/)
  assert.match(profileStatus({threads:[{},{}],box_read:false}),/Working in 2 threads · Jobs unavailable/)
})

test('compact Recent caps a mixed feed at four consistent rows and preserves chat, receipt and detail actions', async () => {
  installDom()
  const opened = [], receipt = { root: 'vault', path: 'Receipts/compact-job.md' }
  const jobs = Array.from({ length: 5 }, (_, i) => ({ id: `job-${i}`, kind: 'job', project: 'Notebook', title: `A useful job ${i}`, outcome: 'completed', landing: 'landed',
    ts: `2026-11-13T12:0${5 - i}:00Z`, ...(i === 0 ? { receipt } : {}) }))
  const c = createActivity({ redraw() {}, agents: () => [], avatar: () => h('span'), openRef: ref => opened.push(ref), openChat: chat => opened.push(chat.id),
    chats: () => ({ pinned: [], recent: [{ id: 'thread-a', title: 'The next step', last: { at: '2026-11-13T12:10:00Z' } }] }),
    chatFace: () => h('span'), chatInfo: () => ({ status: 'Working', secondary: 'Full activity preview' }),
    api: async () => ({ items: jobs, jobs: { slots: [], queue: [], landing: [] }, next_offset: null }) })
  await c.load()
  const compact = c.view({ compact: true, limit: 20 }), rows = all(compact, 'profile-recent-row')
  assert.equal(rows.length, 4)
  assert.equal(all(compact, 'activity-day-title').length, 0)
  assert.equal(all(compact, 'activity-job-context').length, 0)
  assert.equal(all(compact, 'profile-recent-time').length, 4)
  assert.match(text(rows[0]), /The next stepWorking/)
  assert.match(text(rows[1]), /Engineer job · landed/)
  rows[0].fire('click', { currentTarget: rows[0] })
  rows[1].fire('click', { currentTarget: rows[1] })
  rows[2].fire('click', { currentTarget: rows[2] })
  assert.deepEqual(opened, ['thread-a', receipt])
  assert.equal(c.st.detail.item.id, 'job-1')
  const full = c.view({ embedded: true })
  assert.equal(all(full, 'activity-item').length, 6)
  assert.ok(all(full, 'activity-day-title').length > 0)
  assert.ok(all(full, 'activity-job-context').length > 0)
})

test('agent profile Files tab shows Understanding when present and omits absent legacy Config', () => {
  installDom()
  const ref = (path, exists = true) => ({ root: 'spaces', path, exists })
  const titlesFor = (files) => {
    const profiles = {
      st: {
        target: { kind: 'agent', id: 'iris' },
        tab: 'Files',
        page: 1,
        data: {
          identity: { display: 'Iris', face: null, archived: false },
          status: {},
          files: {
            workspace: ref('iris'),
            soul: ref('iris/soul.md'),
            memory: { map: ref('iris/map.md'), folder: ref('iris/memory') },
            skills: { ...ref('iris/skills'), count: 1 },
            ...files,
          },
          schedule: [],
          plugins: [],
        },
      },
    }
    const host = {
      profiles,
      profileActivity: { view: () => h('div') },
      state: { agents: { list: [{ id: 'iris', name: 'Iris' }] }, providers: [] },
      threads: { st: { threads: [] }, create() {}, row: () => h('div') },
      registry: { entries: () => [] },
      schedule() {},
      goFiles() {},
    }
    const root = h('div', {}, mountProfile(host).body('iris'))
    return all(root, 'setrow-title').map(text)
  }
  assert.deepEqual(
    titlesFor({ understanding: ref('iris/understanding.md', true), config: ref('iris/config.md', false) }),
    ['Open workspace', 'Soul', 'Understanding', 'Every run', 'Memory folder', 'Skills'],
  )
  assert.deepEqual(
    titlesFor({ understanding: ref('iris/understanding.md', false), config: ref('iris/config.md', true) }),
    ['Open workspace', 'Soul', 'Config', 'Every run', 'Memory folder', 'Skills'],
  )
  assert.deepEqual(
    titlesFor({ understanding: ref('iris/understanding.md', true), config: ref('iris/config.md', true) }),
    ['Open workspace', 'Soul', 'Understanding', 'Config', 'Every run', 'Memory folder', 'Skills'],
  )
})

test('renaming an agent updates profile target id and reports previousId to changedAgent', async () => {
  const seen = []
  const c = createProfiles({
    redraw() {},
    changedAgent(agent, info) { seen.push({ agent, info }) },
    api: async (method, path) => {
      const base = path.split('?')[0]
      if (method === 'GET' && base === '/agents/ines') {
        return { agent: { id: 'ines', name: 'Ines' }, identity: { id: 'ines', display: 'Ines' }, schedule: [], status: {} }
      }
      if (method === 'PATCH' && base === '/agents/ines') {
        return {
          agent: { id: 'astrid', name: 'Astrid' },
          identity: { id: 'astrid', display: 'Astrid', former_ids: ['ines'] },
          renamed_from: 'ines',
        }
      }
      if (method === 'GET' && base === '/agents/old-alias') {
        return {
          agent: { id: 'astrid', name: 'Astrid' },
          identity: { id: 'astrid', display: 'Astrid', former_ids: ['ines', 'old-alias'] },
          schedule: [],
          status: {},
        }
      }
      throw new Error(`unexpected ${method} ${path}`)
    },
  })
  await c.load('agent', 'ines')
  assert.equal(c.st.target.id, 'ines')
  assert.equal(await c.patch({ display: 'Astrid' }), true)
  assert.equal(c.st.target.id, 'astrid')
  assert.equal(c.st.data.identity.display, 'Astrid')
  assert.equal(seen.length, 1)
  assert.equal(seen[0].agent.id, 'astrid')
  assert.deepEqual(seen[0].info, { previousId: 'ines' })

  await c.load('agent', 'old-alias')
  assert.equal(c.st.target.id, 'astrid')
  assert.equal(seen.length, 2)
  assert.deepEqual(seen[1].info, { previousId: 'old-alias' })
})

test('starter flag carries through createAgents and guides buildAppThread after Iris is renamed', () => {
  const agents = createAgents([
    { id: 'cleo', name: 'Cleo' },
    { id: 'lyra', name: 'Lyra', starter: true },
  ])
  assert.equal(agents.byId.get('lyra').starter, true)
  assert.equal(agents.byId.get('cleo').starter, undefined)
  let picked = null
  buildAppThread({ create: (id, opts) => { picked = { id, opts } } }, agents.list)
  assert.equal(picked.id, 'lyra')
  assert.equal(picked.opts.promptTitle, 'Build an app with Lyra')
})

test('agent profile Skills row opens grouped list, omits empty groups, and opens skills in Files with return state', () => {
  installDom()
  const opened = [], replaced = []
  const prevHistory = globalThis.history
  globalThis.history = {
    state: { panelIndex: 1 },
    replaceState(next) { this.state = next; replaced.push(next) },
  }
  try {
    const makeHost = (skillsData, { surface = 'page' } = {}) => {
      const profiles = {
        st: {
          target: { kind: 'agent', id: 'iris' },
          tab: 'Files',
          skillsOpen: false,
          page: 1,
          data: {
            identity: { display: 'Iris', face: null, archived: false },
            status: {},
            files: {
              workspace: { root: 'spaces', path: 'iris', exists: true },
              soul: { root: 'spaces', path: 'iris/soul.md', exists: true },
              memory: { map: { root: 'spaces', path: 'iris/map.md', exists: true }, folder: { root: 'spaces', path: 'iris/memory', exists: true } },
              skills: skillsData,
            },
            schedule: [],
            plugins: [],
          },
        },
      }
      const host = {
        profiles: surface === 'page' ? profiles : { st: {} },
        profileActivity: { view: () => h('div') },
        state: { agents: { list: [{ id: 'iris', name: 'Iris' }] }, providers: [] },
        threads: { st: { threads: [] }, create() {}, row: () => h('div') },
        registry: { entries: () => [] },
        schedule() {},
        goFiles(root, path, opts) { opened.push({ root, path, opts }) },
      }
      return { profiles, host, ui: mountProfile(host, { controller: profiles }) }
    }

    // 1. Agent with own + shared + Loam skills
    const full = makeHost({
      root: 'spaces', path: 'iris/skills', exists: true, count: 3,
      items: [
        { name: 'deep-research', description: 'Own research workflow.', scope: 'personal', file: { root: 'spaces', path: 'iris/skills/deep-research/SKILL.md', exists: true } },
        { name: 'team-notes', description: 'Shared house style.', scope: 'shared', file: { root: 'vault', path: 'System/skills/team-notes/SKILL.md', exists: true } },
        { name: 'loam-skills', description: 'How skills work in Loam.', scope: 'loam', file: { root: 'vault', path: 'System/Loam/skills/loam-skills/SKILL.md', exists: true } },
      ],
    })
    let root = h('div', {}, full.ui.body('iris'))
    const skillsRow = all(root, 'setrow').find(r => text(all(r, 'setrow-title')[0]) === 'Skills')
    assert.equal(text(all(skillsRow, 'setrow-value')[0]), '3')
    skillsRow.fire('click', { currentTarget: skillsRow })
    assert.equal(full.profiles.st.skillsOpen, true)

    root = h('div', {}, full.ui.body('iris'))
    assert.deepEqual(all(root, 'kicker').map(text), ['Iris’s skills', 'Shared with every agent', 'Loam’s own'])
    assert.deepEqual(all(root, 'setrow-title').map(text), ['deep-research', 'team-notes', 'loam-skills'])
    assert.deepEqual(all(root, 'setrow-sub').map(text), ['Own research workflow.', 'Shared house style.', 'How skills work in Loam.'])

    // Tapping a shared skill opens it in Files and remembers skills: true for Back
    const sharedBtn = all(root, 'profile-skill-row')[1]
    sharedBtn.fire('click', { currentTarget: sharedBtn })
    assert.deepEqual(opened.at(-1), { root: 'vault', path: 'System/skills/team-notes/SKILL.md', opts: { isFile: true } })
    assert.deepEqual(replaced.at(-1).profileReturn, { id: 'iris', tab: 'Files', skills: true })

    // closeSkills returns to Files tab and clears skills return flag
    full.ui.closeSkills()
    assert.equal(full.profiles.st.skillsOpen, false)
    assert.equal(globalThis.history.state.profileReturn.skills, false)

    // 2. Agent with NO personal skills (exists: false) still shows shared skills and omits empty groups
    const sharedOnly = makeHost({
      root: 'spaces', path: 'iris/skills', exists: false, count: 1,
      items: [
        { name: 'loam-skills', description: 'How skills work in Loam.', scope: 'loam', file: { root: 'vault', path: 'System/Loam/skills/loam-skills/SKILL.md', exists: true } },
      ],
    }, { surface: 'settings' })
    root = h('div', {}, sharedOnly.ui.body('iris'))
    const row2 = all(root, 'setrow').find(r => text(all(r, 'setrow-title')[0]) === 'Skills')
    assert.equal(text(all(row2, 'setrow-value')[0]), '1')
    row2.fire('click', { currentTarget: row2 })
    root = h('div', {}, sharedOnly.ui.body('iris'))
    assert.deepEqual(all(root, 'kicker').map(text), ['Loam’s own'])
    const loamBtn = all(root, 'profile-skill-row')[0]
    loamBtn.fire('click', { currentTarget: loamBtn })
    assert.deepEqual(opened.at(-1), {
      root: 'vault',
      path: 'System/Loam/skills/loam-skills/SKILL.md',
      opts: { isFile: true, returnToSettings: true, returnProfile: { tab: 'Files', skills: true } },
    })
  } finally {
    globalThis.history = prevHistory
  }
})

test('agent profile relay forwards ?part= on GET /api/agents/<id>', async t => {
  const broker = await fakeBroker({
    'GET /v1/agents/ada': (req, res, url) => {
      res.writeHead(200, { 'content-type': 'application/json' })
      res.end(JSON.stringify({ part: url.searchParams.get('part') }))
    },
  })
  const app = await appAgainst(broker)
  t.after(closing(app, broker))
  for (const part of [null, 'core', 'schedule', 'status']) {
    const res = await fetch(`${app.url}/api/agents/ada${part ? `?part=${part}` : ''}`)
    assert.equal(res.status, 200)
    assert.deepEqual(await res.json(), { part })
    const seen = broker.seen.at(-1)
    assert.equal(seen.path, '/v1/agents/ada')
    assert.equal(seen.search, part ? `?part=${part}` : '')
  }
})

test('agent profile renders header and Threads while schedule and status are held open, then lands them cleanly', async () => {
  installDom()
  const ref = (path, exists = true) => ({ root: 'spaces', path, exists })
  let releaseSchedule, releaseStatus
  const corePayload = {
    agent: { id: 'iris', name: 'Iris', face: null },
    identity: { id: 'iris', display: 'Iris', face: null, archived: null },
    defaults: { provider: null, model: null, effort: null, effective: { provider: 'claude-code', model: 'fable', effort: null }, not_honoured: [] },
    files: { workspace: ref('iris'), soul: ref('iris/soul.md', false), memory: { map: ref('iris/map.md'), folder: ref('iris/memory') }, skills: { ...ref('iris/skills'), count: 0, items: [] } },
    plugins: [],
  }
  const api = (method, path) => {
    if (path === '/agents/iris?part=core') return Promise.resolve(corePayload)
    if (path === '/agents/iris?part=schedule') return new Promise(resolve => { releaseSchedule = resolve })
    if (path === '/agents/iris?part=status') return new Promise(resolve => { releaseStatus = resolve })
    throw new Error(`unexpected ${method} ${path}`)
  }
  const c = createProfiles({ api, redraw() {} })
  const host = {
    profiles: c,
    profileActivity: { view: () => h('div') },
    state: { agents: { list: [{ id: 'iris', name: 'Iris' }] }, providers: [] },
    threads: { st: { threads: [{ id: 't-1', default: 'iris', title: 'Morning walk', members: [{ persona: 'iris' }] }], checked: true, loading: false }, create() {}, row: t => h('button', { class: 'srow tt-row', text: t.title }) },
    registry: { entries: () => [] },
    schedule() {},
    goFiles() {},
  }
  const ui = mountProfile(host)

  await c.load('agent', 'iris')
  assert.equal(c.st.loading, false)
  assert.equal(c.st.scheduleLoading, true)
  assert.equal(c.st.statusLoading, true)

  // Header and Threads tab render immediately; status line is honest, never idle.
  let root = h('div', {}, ui.body('iris'))
  assert.equal(text(all(root, 'profile-name')[0]), 'Iris')
  assert.equal(text(all(root, 'profile-status')[0]), 'Checking status…')
  assert.doesNotMatch(text(root), /Ready for a new thread/)
  assert.match(text(all(root, 'profile-threads')[0]), /Morning walk/)

  // Schedules tab says Loading schedules… and never claims No schedules yet.
  c.st.tab = 'Schedules'
  root = h('div', {}, ui.body('iris'))
  assert.match(text(root), /Loading schedules…/)
  assert.doesNotMatch(text(root), /No schedules yet/)

  // Status arrives idle while schedule is still pending -> still not "Ready for a new thread".
  releaseStatus({ agent: corePayload.agent, status: { threads: [], jobs: [], queued: [], run: null, next_wake: null, box_read: true } })
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(c.st.statusLoading, false)
  assert.equal(c.st.scheduleLoading, true)
  root = h('div', {}, ui.body('iris'))
  assert.equal(text(all(root, 'profile-status')[0]), 'Checking status…')
  assert.doesNotMatch(text(root), /Ready for a new thread/)

  // Schedule arrives -> next_wake lands in status line and rows land in Schedules tab; chosen tab survives.
  releaseSchedule({
    agent: corePayload.agent,
    schedule: [{ agent: 'iris', name: 'reflection', kind: 'reflection', label: 'Nightly wake', plain: 'Every day at 3:20 AM', schedule: 'daily at 03:20 PT', enabled: true, next_fire: '2026-11-14T11:20:00Z' }],
  })
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(c.st.scheduleLoading, false)
  assert.equal(c.st.tab, 'Schedules')
  root = h('div', {}, ui.body('iris'))
  assert.match(text(all(root, 'profile-status')[0]), /Next wake/)
  assert.match(text(root), /Nightly wake/)
})

test('Threads tab waits honestly when chat list is not loaded yet and retries on chat list failure', () => {
  installDom()
  const ref = (path, exists = true) => ({ root: 'spaces', path, exists })
  let loaded = 0
  const makeRoot = (threadsSt) => {
    const c = {
      st: {
        target: { kind: 'agent', id: 'iris' }, tab: 'Threads', page: 1,
        scheduleLoading: false, statusLoading: false,
        data: {
          identity: { display: 'Iris', face: null, archived: false },
          status: { threads: [], jobs: [], queued: [], run: null, next_wake: null, box_read: true },
          files: { workspace: ref('iris'), soul: ref('iris/soul.md'), memory: { map: ref('iris/map.md'), folder: ref('iris/memory') }, skills: { ...ref('iris/skills'), count: 0, items: [] } },
          schedule: [], plugins: [],
        },
      },
    }
    const host = {
      profiles: c,
      profileActivity: { view: () => h('div') },
      state: { agents: { list: [{ id: 'iris', name: 'Iris' }] }, providers: [] },
      threads: { st: threadsSt, load() { loaded++ }, create() {}, row: () => h('div') },
      registry: { entries: () => [] },
      schedule() {}, goFiles() {},
    }
    return h('div', {}, mountProfile(host).body('iris'))
  }
  const waiting = makeRoot({ threads: [], checked: false, loading: true, available: false, error: '' })
  assert.match(text(waiting), /Loading threads…/)
  assert.doesNotMatch(text(waiting), /No threads yet/)

  const failed = makeRoot({ threads: [], checked: true, loading: false, available: false, error: 'Could not reach threads.' })
  assert.match(text(failed), /Could not reach threads\./)
  assert.doesNotMatch(text(failed), /No threads yet/)
  const retryBtn = all(failed, 'pillbtn').find(b => text(b) === 'Try again')
  assert.ok(retryBtn)
  retryBtn.fire('click', { currentTarget: retryBtn })
  assert.equal(loaded, 1)

  const empty = makeRoot({ threads: [], checked: true, loading: false, available: true, error: '' })
  assert.match(text(empty), /No threads yet/)
})

test('one failing late read only errors that part, offers retry, and leaves the rest standing', async () => {
  installDom()
  const ref = (path, exists = true) => ({ root: 'spaces', path, exists })
  let failSchedule = true, failStatus = false
  const calls = []
  const corePayload = {
    agent: { id: 'iris', name: 'Iris', face: null },
    identity: { id: 'iris', display: 'Iris', face: null, archived: null },
    defaults: { provider: null, model: null, effort: null, effective: { provider: 'claude-code', model: 'fable', effort: null }, not_honoured: [] },
    files: { workspace: ref('iris'), soul: ref('iris/soul.md', false), memory: { map: ref('iris/map.md'), folder: ref('iris/memory') }, skills: { ...ref('iris/skills'), count: 0, items: [] } },
    plugins: [],
  }
  const api = async (method, path) => {
    calls.push(path)
    if (path === '/agents/iris?part=core') return corePayload
    if (path === '/agents/iris?part=schedule') {
      if (failSchedule) throw new Error('Timers timed out.')
      return { agent: corePayload.agent, schedule: [{ agent: 'iris', name: 'reflection', kind: 'reflection', label: 'Nightly wake', plain: 'Every day at 3:20 AM', schedule: 'daily at 03:20 PT', enabled: true, next_fire: '2026-11-14T11:20:00Z' }] }
    }
    if (path === '/agents/iris?part=status') {
      if (failStatus) throw new Error('Job status unavailable.')
      return { agent: corePayload.agent, status: { threads: [{ thread: 't-1' }], jobs: [], queued: [], run: null, next_wake: null, box_read: true } }
    }
    throw new Error(`unexpected ${method} ${path}`)
  }
  const c = createProfiles({ api, redraw() {} })
  const host = {
    profiles: c,
    profileActivity: { view: () => h('div') },
    state: { agents: { list: [{ id: 'iris', name: 'Iris' }] }, providers: [] },
    threads: { st: { threads: [{ id: 't-1', default: 'iris', title: 'Keep working', members: [{ persona: 'iris' }] }], checked: true, loading: false }, create() {}, row: t => h('button', { class: 'srow tt-row', text: t.title }) },
    registry: { entries: () => [] },
    schedule() {}, goFiles() {},
  }
  const ui = mountProfile(host)
  await c.load('agent', 'iris')
  await new Promise(resolve => setImmediate(resolve))

  // Schedule failed, status succeeded: Threads and status still stand.
  let root = h('div', {}, ui.body('iris'))
  assert.match(text(all(root, 'profile-status')[0]), /Working in 1 thread/)
  assert.match(text(all(root, 'profile-threads')[0]), /Keep working/)
  c.st.tab = 'Schedules'
  root = h('div', {}, ui.body('iris'))
  assert.match(text(root), /Timers timed out\./)
  assert.doesNotMatch(text(root), /No schedules yet/)

  // Retrying schedules only fetches ?part=schedule and recovers cleanly.
  failSchedule = false
  const retrySched = all(root, 'pillbtn').find(b => text(b) === 'Try again')
  assert.ok(retrySched)
  calls.length = 0
  retrySched.fire('click', { currentTarget: retrySched })
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(calls, ['/agents/iris?part=schedule'])
  root = h('div', {}, ui.body('iris'))
  assert.match(text(root), /Nightly wake/)

  // Now fail status alone on a fresh load: Schedules still stands, status offers Try again.
  failStatus = true
  await c.load('agent', 'iris', { tab: 'Schedules' })
  await new Promise(resolve => setImmediate(resolve))
  root = h('div', {}, ui.body('iris'))
  assert.match(text(all(root, 'profile-status')[0]), /Job status unavailable\./)
  assert.match(text(root), /Nightly wake/)
  const retryStatus = all(root, 'profile-status-retry')[0]
  assert.ok(retryStatus)
  failStatus = false
  calls.length = 0
  retryStatus.fire('click', { currentTarget: retryStatus })
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(calls, ['/agents/iris?part=status'])
  root = h('div', {}, ui.body('iris'))
  assert.match(text(all(root, 'profile-status')[0]), /Working in 1 thread/)
})

test('switching agents ignores late schedule and status arrivals (both success and error) from the first agent', async () => {
  let resolveFirstSched, rejectFirstStatus
  const makeCore = (id, name) => ({ agent: { id, name }, identity: { id, display: name }, files: {}, plugins: [] })
  const api = (method, path) => {
    if (path === '/agents/first?part=core') return Promise.resolve(makeCore('first', 'First'))
    if (path === '/agents/first?part=schedule') return new Promise(resolve => { resolveFirstSched = resolve })
    if (path === '/agents/first?part=status') return new Promise((_, reject) => { rejectFirstStatus = reject })
    if (path === '/agents/second?part=core') return Promise.resolve(makeCore('second', 'Second'))
    if (path === '/agents/second?part=schedule') return Promise.resolve({ agent: { id: 'second' }, schedule: [{ name: 'second-wake', kind: 'reflection', next_fire: '2026-11-15T11:20:00Z' }] })
    if (path === '/agents/second?part=status') return Promise.resolve({ agent: { id: 'second' }, status: { threads: [], jobs: [{ job: 'j-2' }], queued: [], run: null, next_wake: null, box_read: true } })
    throw new Error(`unexpected ${method} ${path}`)
  }
  const c = createProfiles({ api, redraw() {} })
  await c.load('agent', 'first')
  assert.equal(c.st.target.id, 'first')
  assert.equal(c.st.scheduleLoading, true)
  assert.equal(c.st.statusLoading, true)

  await c.load('agent', 'second')
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(c.st.target.id, 'second')
  assert.equal(c.st.data.schedule[0].name, 'second-wake')
  assert.equal(c.st.data.status.jobs[0].job, 'j-2')
  assert.equal(c.st.statusError, '')

  // Now the first agent's stale late parts arrive — they must not touch the second agent.
  resolveFirstSched({ agent: { id: 'first' }, schedule: [{ name: 'first-wake', kind: 'reflection', next_fire: '2026-11-14T11:20:00Z' }] })
  rejectFirstStatus(new Error('first status failed'))
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(c.st.target.id, 'second')
  assert.equal(c.st.data.schedule[0].name, 'second-wake')
  assert.equal(c.st.data.status.jobs[0].job, 'j-2')
  assert.equal(c.st.statusError, '')
  assert.equal(c.st.scheduleError, '')
})
