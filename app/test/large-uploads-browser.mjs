import assert from 'node:assert/strict'
import { mkdir, writeFile, rm } from 'node:fs/promises'
import path from 'node:path'

import { oneProductFixture } from './one-product-fixture.mjs'
import { filesHost } from './files-host.js'
import { row, rootsAnswer } from './fixtures/files-contract.js'
import { auditControls, assertControls } from './control-style-guard.mjs'

const watchdog = setTimeout(() => {
  console.error('large-uploads-browser timed out after 120s')
  process.exit(1)
}, 120_000)
watchdog.unref()

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const out = process.env.LARGE_UPLOAD_EVIDENCE || path.join(process.env.TMPDIR || '/tmp', 'large-uploads-evidence')
await mkdir(out, { recursive: true })
const tmpFiles = path.join(out, '_tmp_inputs')
await mkdir(tmpFiles, { recursive: true })

// Create a 2 MiB valid ZIP header test file (small enough for instant browser input,
// over our fixture's 512 KiB single-shot threshold so the real resumable flow runs).
const zipPath = path.join(tmpFiles, 'chatgpt-export-2026.zip')
const zipBuf = Buffer.alloc(2 * 1024 * 1024, 0x41)
Buffer.from([0x50, 0x4b, 0x03, 0x04]).copy(zipBuf, 0)
await writeFile(zipPath, zipBuf)

const diskFullPath = path.join(tmpFiles, 'too-big-for-disk.zip')
const fullBuf = Buffer.alloc(1536 * 1024, 0x42)
Buffer.from([0x50, 0x4b, 0x03, 0x04]).copy(fullBuf, 0)
await writeFile(diskFullPath, fullBuf)

const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

const json = (res, body, status = 200) => {
  res.writeHead(status, { 'content-type': 'application/json', 'cache-control': 'no-store' })
  res.end(JSON.stringify(body))
}

async function makeFixture({ mode = 'light', theme = 'latte' }) {
  const app = await oneProductFixture()
  const files = filesHost()
  for (const [k, v] of Object.entries(files.routes)) {
    if (k.includes('/v1/files/')) app.routes[k] = v
  }
  const roots = rootsAnswer()
  roots.roots = roots.roots.filter(r => r.root !== 'system')
  let largeCreated = false

  app.routes['GET /v1/files/roots'] = (req, res) => {
    const list = largeCreated
      ? [...roots.roots, {
          root: 'large', name: 'Large files',
          description: 'Big uploads. Kept on this server only: not backed up, not synced to your devices.',
          link: '/files/large',
          capabilities: { read: true, download: false, write: false, create: true, rename: false },
        }]
      : roots.roots
    json(res, { ...roots, roots: list })
  }
  app.routes['GET /v1/files/list'] = (req, res, url) => {
    const r = url.searchParams.get('root')
    const p = url.searchParams.get('path') ?? ''
    if (r === 'large') {
      return json(res, {
        folder: row('large', p, { kind: 'folder', capabilities: { read: true, download: false, write: false, create: true, rename: false } }),
        entries: largeCreated ? [row('large', 'chatgpt-export-2026.zip', { size: zipBuf.length })] : [],
        total: largeCreated ? 1 : 0, cursor: null, next_cursor: null, truncated: false,
      })
    }
    return json(res, {
      folder: row('vault', p, { kind: 'folder', capabilities: { read: true, download: false, write: false, create: true, rename: false } }),
      entries: [row('vault', 'Notes/plan.md', { size: 42 })],
      total: 1, cursor: null, next_cursor: null, truncated: false,
    })
  }
  app.routes['GET /v1/settings/appearance'] = (req, res) => json(res, {
    phone: { theme, mode, size: 100, options: {} },
    desktop: { theme, mode, size: 100, options: {} },
  })
  app.routes['GET /v1/limits'] = (req, res) => json(res, {
    attachment_max_bytes: 512 * 1024,
    video_attachment_max_bytes: 512 * 1024 * 1024,
    inline_image_max_bytes: 5 * 1024 * 1024,
    attachment_types: ['application/zip', 'image/png', 'text/plain'],
    attachment_extensions: ['zip', 'png', 'txt'],
    files_upload_max_bytes: 512 * 1024,
    files_upload_extensions: ['zip', 'png', 'txt', 'md'],
    large_file_threshold_bytes: 1024 * 1024,
    resumable_upload_max_bytes: 10 * 1024 ** 3,
    resumable_upload_chunk_bytes: 512 * 1024,
    resumable_upload_available_bytes: 40 * 1024 ** 3,
  })

  // Stateful mock resumable upload broker with pause gate after chunk 1 (50%)
  const sessions = new Map()
  let seq = 0
  let holdGate = null
  let hitHold = null
  const armHold = () => {
    let release
    let arrived
    const waitArrived = new Promise(r => { arrived = r })
    holdGate = new Promise(r => { release = r })
    hitHold = arrived
    return { waitArrived, release: () => { holdGate = null; release() } }
  }

  app.routes['POST /v1/uploads'] = (req, res, url, raw) => {
    const body = JSON.parse(raw || '{}')
    if (body.filename === 'too-big-for-disk.zip') {
      return json(res, {
        error: 'Not enough room on your server for this file (1.5 MB). Only 500 KB is free right now. Free up some space in Files and try again.',
        code: 'disk_full',
      }, 507)
    }
    const id = `${(++seq).toString(16).padStart(32, 'a')}`
    const relocated = body.target === 'files' && body.root === 'vault' && body.size > 1024 * 1024
    const s = {
      id,
      status: 'uploading',
      target: body.target,
      filename: body.filename,
      size: body.size,
      offset: 0,
      chunk_bytes: 512 * 1024,
      dest_root: 'large',
      dest_folder: body.target === 'attachment' ? 'Chats/2026-12-02' : (body.folder || ''),
      relocated,
      large: true,
      thread_id: body.thread_id || null,
      result: null,
    }
    sessions.set(id, s)
    app.routes[`GET /v1/uploads/${id}`] = (r2, res2) => json(res2, s)
    app.routes[`DELETE /v1/uploads/${id}`] = (r2, res2) => { sessions.delete(id); json(res2, { ok: true, id }) }
    app.routes[`PATCH /v1/uploads/${id}`] = async (r2, res2, u2, body2) => {
      const off = Number(r2.headers['upload-offset'])
      const len = Buffer.byteLength(body2)
      if (off === 1024 * 1024 && holdGate) {
        hitHold?.()
        await holdGate
      }
      s.offset = Math.min(s.size, off + len)
      if (s.offset >= s.size) {
        s.status = 'completed'
        largeCreated = true
        s.result = body.target === 'attachment'
          ? {
              kind: 'attachment',
              path: `/home/sam/large-files/Chats/2026-12-02/${s.filename}`,
              name: s.filename,
              type: 'application/zip',
              size: s.size,
              root: 'large',
              rel_path: `Chats/2026-12-02/${s.filename}`,
              link: `/files/large/Chats/2026-12-02/${encodeURIComponent(s.filename)}`,
              large: true,
            }
          : {
              ...row('large', s.filename, { size: s.size }),
              requested_name: s.filename,
              renamed: false,
              relocated: s.relocated,
              large: true,
            }
      }
      json(res2, s)
    }
    json(res, s, 201)
  }
  app.routes['GET /v1/uploads'] = (req, res) => json(res, { uploads: [...sessions.values()].filter(s => s.status === 'uploading') })

  return { app, armHold }
}

try {
  for (const width of [390, 1440]) {
    for (const mode of ['light', 'dark']) {
      const { app, armHold } = await makeFixture({ mode })
      const context = await browser.newContext({
        viewport: { width, height: width === 390 ? 844 : 900 },
        colorScheme: mode,
        isMobile: width === 390,
        hasTouch: width === 390,
        reducedMotion: 'reduce',
        extraHTTPHeaders: { 'Remote-User': 'sam', 'Remote-Name': 'Sam Rivera' },
      })
      const page = await context.newPage()
      const errors = []
      page.on('pageerror', e => errors.push(e.message))

      try {
        // --- 1. Thread composer: in progress, finished ("It’s here"), and disk-full 507 ---
        await page.goto(`${app.url}/threads/a-quieter-week`)
        await page.locator('#draft').waitFor()
        await page.evaluate(() => document.fonts.ready)

        const threadHold = armHold()
        await page.locator('#pick-file').setInputFiles(zipPath)
        await threadHold.waitArrived
        await page.locator('.attachment-chip.resumable.going').waitFor()
        await page.locator('.attachment-chip.resumable .upload-track').waitFor()

        const progText = await page.locator('.attachment-chip.resumable').textContent()
        assert.match(progText, /chatgpt-export-2026\.zip/)
        assert.match(progText, /%/)
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, 'no overflow during thread upload')
        await page.screenshot({ path: path.join(out, `thread-progress-${width}-${mode}.png`), animations: 'disabled' })

        threadHold.release()
        await page.locator('.attachment-chip.resumable.done').waitFor()
        const doneText = await page.locator('.attachment-chip.resumable.done').textContent()
        assert.match(doneText, /It’s here/)
        assert.match(doneText, /Ready to send/)
        await page.screenshot({ path: path.join(out, `thread-done-${width}-${mode}.png`), animations: 'disabled' })

        // Verify disk-full 507 refusal plainly in composer
        await page.locator('#pick-file').setInputFiles(diskFullPath)
        await page.locator('.attachment-chip.bad').waitFor()
        const fullText = await page.locator('.attachment-chip.bad').textContent()
        assert.match(fullText, /Not enough room on your server/)
        if (width === 390 && mode === 'light') {
          await page.screenshot({ path: path.join(out, `thread-diskfull-${width}-${mode}.png`), animations: 'disabled' })
        }

        // Control audit on thread composer
        const threadAudit = await auditControls(page, '.composer')
        assertControls(threadAudit, `thread ${width} ${mode}`)

        // --- 2. Files: in progress and finished ("It’s here") ---
        await page.goto(`${app.url}/files/vault`)
        await page.locator('.fs-add').waitFor()
        await page.locator('.fs-add').click()
        await page.locator('.fs-upload').waitFor()

        const filesHold = armHold()
        await page.locator('#pick-upload').setInputFiles(zipPath)
        await filesHold.waitArrived
        await page.locator('.fs-uploading.resumable').waitFor()
        await page.locator('.fs-sheet .fs-progress').waitFor()

        const fProgText = await page.locator('.fs-sheet').textContent()
        assert.match(fProgText, /Uploading/)
        assert.match(fProgText, /Large files/)
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, 'no overflow during files upload')
        await page.screenshot({ path: path.join(out, `files-progress-${width}-${mode}.png`), animations: 'disabled' })

        filesHold.release()
        await page.locator('.fs-uploaded.resumable').waitFor()
        const fDoneText = await page.locator('.fs-sheet').textContent()
        assert.match(fDoneText, /It’s here/)
        assert.match(fDoneText, /Stored in Large files\. It is kept on this server only: not backed up, not synced to your devices\./)
        assert.doesNotMatch(fDoneText, /git history|device sync|—/)
        assert.match(fDoneText, /Open file/)
        await page.screenshot({ path: path.join(out, `files-done-${width}-${mode}.png`), animations: 'disabled' })

        const filesAudit = await auditControls(page, '.fs-sheet')
        assertControls(filesAudit, `files ${width} ${mode}`)

        // --- 3. Files home: Large files card ---
        await page.goto(`${app.url}/files`)
        await page.locator('.fs-place').first().waitFor()
        const homeText = (await page.locator('.fs-place').allTextContents()).join('\n')
        assert.match(homeText, /Large files/)
        assert.match(homeText, /Big uploads\. Kept on this server only: not backed up, not synced to your devices\./)
        assert.doesNotMatch(homeText, /git history|device sync|—/)
        await page.screenshot({ path: path.join(out, `files-home-${width}-${mode}.png`), animations: 'disabled' })

        assert.deepEqual(errors, [], `page errors in ${width} ${mode}: ${errors.join('; ')}`)
        console.log(`PASS large-uploads ${width} ${mode}`)
      } finally {
        await context.close()
        await app.close()
      }
    }
  }
} finally {
  await browser.close()
  await rm(tmpFiles, { recursive: true, force: true })
}
