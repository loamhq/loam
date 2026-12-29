// Real Chromium check of agent profile Skills: own skills, Shared with every
// agent, Loam's own, same-name shadowing, empty-group omission, zero-own-skills
// agent, opening a shared skill in Files, and Back returning to the Skills list
// at 390 and 1440 in light and dark.
import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { profileHost } from './agent-profile-host.mjs'
import { createFakeSchedules } from '../tools/fake-schedules.js'
import { auditControls, assertControls } from './control-style-guard.mjs'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const out = process.env.AGENT_SKILLS_EVIDENCE || path.join(process.env.TMPDIR || '/tmp', 'agent-skills-browser')
await mkdir(out, { recursive: true })

const app = await profileHost()
const json = (res, body, status = 200) => {
  res.writeHead(status, { 'content-type': 'application/json' })
  res.end(JSON.stringify(body))
}
const schedules = createFakeSchedules(app.f.agents.map(a => a.id))
app.routes['GET /v1/schedules'] = (req, res, url) => json(res, schedules.handleAnswer('GET', '/v1/schedules', url).body)
app.routes['GET /v1/activity'] = (req, res) => json(res, { items: [], jobs: { slots: [], queue: [], landing: [] }, total: 0, next_offset: null })

const SKILL_DOCS = {
  'spaces:sprout/skills/essay-craft/SKILL.md': '---\nname: essay-craft\ndescription: Sprout personal craft.\n---\n\n# Essay craft (Sprout)\n\nPersonal instructions.\n',
  'spaces:sprout/skills/morning-brief/SKILL.md': '---\nname: morning-brief\ndescription: Daily check-in routine.\n---\n\n# Morning brief\n\nCheck the day.\n',
  'vault:System/skills/essay-craft/SKILL.md': '---\nname: essay-craft\ndescription: Shared essay craft (shadowed on Sprout).\n---\n\n# Essay craft (Shared)\n\nShared instructions.\n',
  'vault:System/skills/team-playbook/SKILL.md': '---\nname: team-playbook\ndescription: Shared house conventions for writing, reviews, and handoffs across every agent.\n---\n\n# Team playbook\n\nEvery agent follows this shared playbook.\n',
  'vault:System/skills/release-check/SKILL.md': '---\nname: release-check\ndescription: Pre-release checks shared by the whole team.\n---\n\n# Release check\n\nCheck before shipping.\n',
  'vault:System/Loam/skills/loam-skills/SKILL.md': '---\nname: loam-skills\ndescription: How skills work in Loam - your own skills, the shared skills, and which one wins on a name.\n---\n\n# Skills in Loam\n\nBuilt-in guide to skills.\n',
  'vault:System/Loam/skills/loam-how-it-works/SKILL.md': '---\nname: loam-how-it-works\ndescription: How Loam works across agents, threads, wakes, providers, and plugins.\n---\n\n# How Loam works\n\nSystem guide.\n',
}

const sproutItems = [
  { name: 'essay-craft', description: 'Sprout personal craft for long-form essays and drafts.', scope: 'personal', file: { root: 'spaces', path: 'sprout/skills/essay-craft/SKILL.md', exists: true } },
  { name: 'morning-brief', description: 'Daily check-in routine for open threads and priorities.', scope: 'personal', file: { root: 'spaces', path: 'sprout/skills/morning-brief/SKILL.md', exists: true } },
  { name: 'release-check', description: 'Pre-release checks shared by the whole team.', scope: 'shared', file: { root: 'vault', path: 'System/skills/release-check/SKILL.md', exists: true } },
  { name: 'team-playbook', description: 'Shared house conventions for writing, reviews, and handoffs across every agent.', scope: 'shared', file: { root: 'vault', path: 'System/skills/team-playbook/SKILL.md', exists: true } },
  { name: 'loam-how-it-works', description: 'How Loam works across agents, threads, wakes, providers, and plugins.', scope: 'loam', file: { root: 'vault', path: 'System/Loam/skills/loam-how-it-works/SKILL.md', exists: true } },
  { name: 'loam-skills', description: 'How skills work in Loam - your own skills, the shared skills, and which one wins on a name.', scope: 'loam', file: { root: 'vault', path: 'System/Loam/skills/loam-skills/SKILL.md', exists: true } },
]
const quillItems = [
  { name: 'essay-craft', description: 'Shared essay craft (shadowed on Sprout).', scope: 'shared', file: { root: 'vault', path: 'System/skills/essay-craft/SKILL.md', exists: true } },
  { name: 'release-check', description: 'Pre-release checks shared by the whole team.', scope: 'shared', file: { root: 'vault', path: 'System/skills/release-check/SKILL.md', exists: true } },
  { name: 'team-playbook', description: 'Shared house conventions for writing, reviews, and handoffs across every agent.', scope: 'shared', file: { root: 'vault', path: 'System/skills/team-playbook/SKILL.md', exists: true } },
  { name: 'loam-how-it-works', description: 'How Loam works across agents, threads, wakes, providers, and plugins.', scope: 'loam', file: { root: 'vault', path: 'System/Loam/skills/loam-how-it-works/SKILL.md', exists: true } },
  { name: 'loam-skills', description: 'How skills work in Loam - your own skills, the shared skills, and which one wins on a name.', scope: 'loam', file: { root: 'vault', path: 'System/Loam/skills/loam-skills/SKILL.md', exists: true } },
]

const sproutProfile = app.profiles.get('sprout')
sproutProfile.files.skills = {
  root: 'spaces', path: 'sprout/skills', exists: true,
  count: sproutItems.length, names: sproutItems.map(i => i.name), items: sproutItems,
}
const quillProfile = app.profiles.get('quill')
quillProfile.files.skills = {
  root: 'spaces', path: 'quill/skills', exists: false,
  count: quillItems.length, names: quillItems.map(i => i.name), items: quillItems,
}

app.routes['GET /v1/files/read'] = (req, res, url) => {
  const root = url.searchParams.get('root') || ''
  const rel = url.searchParams.get('path') || ''
  const text = SKILL_DOCS[`${root}:${rel}`]
  if (text != null) {
    return json(res, {
      root, path: rel, name: rel.split('/').at(-1), kind: 'file', media_type: 'text/markdown',
      text, revision: 'rev-1', authority: 'user', capabilities: { read: true, write: true },
    })
  }
  return json(res, { text: '# Soul\n\nMake space for thoughtful work. Keep the next step clear.' })
}
app.routes['GET /v1/files/stat'] = (req, res, url) => {
  const root = url.searchParams.get('root') || ''
  const rel = url.searchParams.get('path') || ''
  if (`${root}:${rel}` in SKILL_DOCS) {
    return json(res, { root, path: rel, name: rel.split('/').at(-1), kind: 'file', media_type: 'text/markdown' })
  }
  return json(res, { root, path: rel, name: rel.split('/').at(-1), kind: 'folder' })
}

const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

const results = []
try {
  for (const width of [390, 1440]) {
    for (const theme of ['light', 'dark']) {
      const context = await browser.newContext({
        viewport: { width, height: 900 },
        colorScheme: theme,
        isMobile: width === 390,
        hasTouch: width === 390,
      })
      const page = await context.newPage()
      const errors = []
      page.setDefaultTimeout(10000)
      page.on('pageerror', e => errors.push(e.message))
      const tap = locator => width === 390 ? locator.tap() : locator.click()
      const shot = async name => {
        await page.evaluate(() => document.fonts.ready)
        await page.waitForTimeout(200)
        await page.screenshot({ path: path.join(out, `${name}-${width}-${theme}.png`) })
      }
      const openAgentProfile = async (agentName) => {
        await page.goto(app.url)
        await page.locator('.tt-row').first().waitFor()
        const face = page.getByRole('button', { name: `${agentName} menu`, exact: true })
        await tap(face)
        const dialog = page.getByRole('dialog', { name: agentName, exact: true })
        await dialog.waitFor()
        await tap(dialog.getByRole('button', { name: 'Profile', exact: true }))
        await page.locator('.profile-hero').waitFor()
        assert.equal(await page.locator('.profile-hero .profile-name').textContent(), agentName)
      }

      // 1. Agent with own + shared + Loam skills (Sprout)
      await openAgentProfile('Sprout')
      await tap(page.getByRole('tab', { name: 'Files', exact: true }))
      const sproutSkillsRow = page.locator('.profile-tab-content .setrow', { hasText: 'Skills' })
      await sproutSkillsRow.waitFor()
      assert.equal((await sproutSkillsRow.locator('.setrow-value').textContent()).trim(), '6')
      await tap(sproutSkillsRow)
      await page.locator('.profile-skills-view').waitFor()

      const sproutHeadings = await page.locator('.profile-skills-view .kicker').allTextContents()
      assert.deepEqual(sproutHeadings, ['Sprout’s skills', 'Shared with every agent', 'Loam’s own'])
      const sproutSkillNames = await page.locator('.profile-skills-view .profile-skill-row .setrow-title').allTextContents()
      assert.deepEqual(sproutSkillNames, [
        'essay-craft', 'morning-brief',
        'release-check', 'team-playbook',
        'loam-how-it-works', 'loam-skills',
      ])
      // No folder paths, no "shelf" in visible text
      const viewText = await page.locator('.profile-skills-view').textContent()
      assert.doesNotMatch(viewText, /\bshelf\b|System\/|SKILL\.md|spaces\//i)
      // Verify single-line description clamp and zero horizontal overflow
      const layoutCheck = await page.evaluate(() => {
        const view = document.querySelector('.profile-skills-view')
        const subs = [...view.querySelectorAll('.profile-skill-row .setrow-sub')]
        const overflow = document.documentElement.scrollWidth > document.documentElement.clientWidth + 1
        const maxSubHeight = Math.max(...subs.map(el => el.getBoundingClientRect().height))
        return { overflow, subCount: subs.length, maxSubHeight }
      })
      assert.equal(layoutCheck.overflow, false, 'no horizontal overflow')
      assert.equal(layoutCheck.subCount, 6)
      assert.ok(layoutCheck.maxSubHeight <= 26, `expected single-line description, got ${layoutCheck.maxSubHeight}px`)

      const audit = await auditControls(page, '.profile-skills-view button')
      assertControls(audit, `sprout skills ${width} ${theme}`)
      await shot('sprout-skills')

      // Tap a shared skill -> opens in Files
      await tap(page.locator('.profile-skill-row', { hasText: 'team-playbook' }))
      const fileViewer = page.locator('.fs-preview, .fs-custom-view').first()
      await fileViewer.waitFor()
      const docText = await fileViewer.textContent()
      assert.match(docText, /Every agent follows this shared playbook\./)
      await shot('shared-skill-in-files')

      // Tap Back -> lands directly on Sprout's Skills list
      await tap(page.locator('.panel-history-back').first())
      await page.locator('.profile-skills-view').waitFor()
      assert.deepEqual(await page.locator('.profile-skills-view .kicker').allTextContents(), [
        'Sprout’s skills', 'Shared with every agent', 'Loam’s own',
      ])

      // Tap Back again -> lands on Sprout's profile Files tab
      await tap(page.locator('.panel-history-back').first())
      await page.locator('.profile-hero').waitFor()
      assert.equal(await page.getByRole('tab', { name: 'Files', exact: true }).getAttribute('aria-selected'), 'true')

      // 2. Agent with NO own skills (Quill, skills.exists === false)
      await openAgentProfile('Quill')
      await tap(page.getByRole('tab', { name: 'Files', exact: true }))
      const quillSkillsRow = page.locator('.profile-tab-content .setrow', { hasText: 'Skills' })
      await quillSkillsRow.waitFor()
      assert.equal((await quillSkillsRow.locator('.setrow-value').textContent()).trim(), '5')
      await tap(quillSkillsRow)
      await page.locator('.profile-skills-view').waitFor()

      const quillHeadings = await page.locator('.profile-skills-view .kicker').allTextContents()
      assert.deepEqual(quillHeadings, ['Shared with every agent', 'Loam’s own'])
      const quillNames = await page.locator('.profile-skills-view .profile-skill-row .setrow-title').allTextContents()
      assert.deepEqual(quillNames, ['essay-craft', 'release-check', 'team-playbook', 'loam-how-it-works', 'loam-skills'])
      await shot('quill-skills')

      // Tap a Loam skill -> opens in Files -> Back lands on Quill's Skills list
      await tap(page.locator('.profile-skill-row', { hasText: 'loam-skills' }))
      await fileViewer.waitFor()
      assert.match(await fileViewer.textContent(), /Built-in guide to skills\./)
      await tap(page.locator('.panel-history-back').first())
      await page.locator('.profile-skills-view').waitFor()
      assert.deepEqual(await page.locator('.profile-skills-view .kicker').allTextContents(), [
        'Shared with every agent', 'Loam’s own',
      ])

      // 3. Settings -> Agents -> Quill -> Files -> Skills -> tap shared skill -> Back
      await page.goto(app.url)
      await page.locator('.tt-row').first().waitFor()
      await tap(page.locator('.settings-utility').first())
      const settingsRoot = page.locator('.sheet.settings')
      await settingsRoot.waitFor()
      await tap(settingsRoot.locator('button', { hasText: 'Agents' }).first())
      await tap(settingsRoot.locator('.setrow', { hasText: 'Quill' }).first())
      await settingsRoot.locator('.profile-hero').waitFor()
      await tap(settingsRoot.getByRole('tab', { name: 'Files', exact: true }))
      await tap(settingsRoot.locator('.profile-tab-content .setrow', { hasText: 'Skills' }))
      await settingsRoot.locator('.profile-skills-view').waitFor()
      assert.deepEqual(await settingsRoot.locator('.profile-skills-view .kicker').allTextContents(), [
        'Shared with every agent', 'Loam’s own',
      ])
      await tap(settingsRoot.locator('.profile-skill-row', { hasText: 'team-playbook' }))
      await fileViewer.waitFor()
      assert.match(await fileViewer.textContent(), /Every agent follows this shared playbook\./)
      await tap(page.locator('.panel-history-back').first())
      await settingsRoot.locator('.profile-skills-view').waitFor()
      assert.deepEqual(await settingsRoot.locator('.profile-skills-view .kicker').allTextContents(), [
        'Shared with every agent', 'Loam’s own',
      ])

      assert.deepEqual(errors, [])
      results.push({ width, theme, sproutCount: 6, quillCount: 5, layoutCheck, errors })
      console.log(`PASS ${width} ${theme}: Sprout (6, own+shared+loam, shadowed once), Quill (5, no empty personal group), Files open + Back to list (main & Settings), zero errors`)
      await context.close()
    }
  }
  await writeFile(path.join(out, 'browser.json'), JSON.stringify({ browser: browser.version(), results }, null, 2) + '\n')
} finally {
  await browser.close()
  await app.close()
}
