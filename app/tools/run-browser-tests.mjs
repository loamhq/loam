// Run all active headless-Chromium browser tests in app/test/*-browser.mjs.
//
// Auto-discovers every `*-browser.mjs` file in `app/test/` so newly contributed
// browser tests run automatically in CI. Files listed in
// `app/test/browser-tests-skip.json` are excluded in two explicit groups:
//   - `capture_scripts`: non-test evidence/live/baseline capture scripts
//   - `skipped_tests`: tests temporarily set aside with a specific reason
//
// Run (from app/):
//   LOAM_PLAYWRIGHT=/path/to/playwright-core/index.mjs \
//   LOAM_CHROME=/path/to/chrome-headless-shell \
//   node tools/run-browser-tests.mjs
//
// Run specific files (bypasses skip list):
//   node tools/run-browser-tests.mjs test/account-browser.mjs
//
// Overrides:
//   APP_BROWSER_TEST_CONCURRENCY=<positive integer>
//   APP_BROWSER_TEST_TIMEOUT_MS=<positive integer> (default 180000)
import { spawn } from 'node:child_process'
import { mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs'
import { availableParallelism, tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const APP_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const TEST_DIR = path.join(APP_ROOT, 'test')
const SKIP_FILE = path.join(TEST_DIR, 'browser-tests-skip.json')

export function browserTestConcurrency({ cpus = availableParallelism(), env = process.env } = {}) {
  const raw = env?.APP_BROWSER_TEST_CONCURRENCY
  if (raw !== undefined && raw !== '') {
    const parsed = Number.parseInt(String(raw), 10)
    if (Number.isFinite(parsed) && parsed >= 1) return parsed
  }
  const n = Math.max(1, Number.isFinite(cpus) ? Math.floor(cpus) : 1)
  return Math.max(1, Math.min(4, n))
}

export function loadSkipList(skipFile = SKIP_FILE) {
  let raw
  try {
    raw = readFileSync(skipFile, 'utf8')
  } catch (err) {
    if (err && err.code === 'ENOENT') return { entries: {}, categories: {} }
    throw err
  }
  const parsed = JSON.parse(raw)
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error(`${skipFile} must be a JSON object`)
  }
  const isStructured =
    Object.prototype.hasOwnProperty.call(parsed, 'capture_scripts') ||
    Object.prototype.hasOwnProperty.call(parsed, 'skipped_tests')
  const entries = {}
  const categories = {}
  if (isStructured) {
    for (const group of ['capture_scripts', 'skipped_tests']) {
      const section = parsed[group]
      if (section === undefined) continue
      if (!section || typeof section !== 'object' || Array.isArray(section)) {
        throw new Error(`${skipFile} "${group}" must be a JSON object mapping filename -> reason`)
      }
      for (const [name, reason] of Object.entries(section)) {
        entries[name] = String(reason || '')
        categories[name] = group
      }
    }
    return { entries, categories }
  }
  for (const [name, reason] of Object.entries(parsed)) {
    if (name.startsWith('_')) continue
    entries[name] = String(reason || '')
    categories[name] = 'skipped_tests'
  }
  return { entries, categories }
}

export function discoverBrowserTests({ testDir = TEST_DIR, skipFile = SKIP_FILE } = {}) {
  const { entries: skip, categories } = loadSkipList(skipFile)
  const all = readdirSync(testDir)
    .filter((name) => name.endsWith('-browser.mjs'))
    .sort()
  const active = []
  const skipped = []
  const captures = []
  for (const name of all) {
    if (Object.prototype.hasOwnProperty.call(skip, name)) {
      const item = { name, reason: String(skip[name] || ''), category: categories[name] || 'skipped_tests' }
      skipped.push(item)
      if (item.category === 'capture_scripts') captures.push(item)
    } else {
      active.push(path.join('test', name))
    }
  }
  return {
    active,
    skipped,
    captures,
    skippedTests: skipped.filter((s) => s.category !== 'capture_scripts'),
    total: all.length,
  }
}

function runOne(relFile, { timeoutMs, scratchRoot }) {
  return new Promise((resolve) => {
    const started = Date.now()
    const base = path.basename(relFile, '.mjs')
    const workTmp = mkdtempSync(path.join(scratchRoot, `${base}-`))
    const env = { ...process.env, TMPDIR: workTmp }
    let stdout = ''
    let stderr = ''
    let timedOut = false

    const child = spawn(process.execPath, [relFile], {
      cwd: APP_ROOT,
      env,
      detached: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    })

    child.stdout.setEncoding('utf8')
    child.stderr.setEncoding('utf8')
    child.stdout.on('data', (chunk) => {
      stdout += chunk
      if (stdout.length > 65536) stdout = stdout.slice(-65536)
    })
    child.stderr.on('data', (chunk) => {
      stderr += chunk
      if (stderr.length > 65536) stderr = stderr.slice(-65536)
    })

    const timer = setTimeout(() => {
      timedOut = true
      try {
        process.kill(-child.pid, 'SIGKILL')
      } catch {}
    }, timeoutMs)

    child.on('close', (code, signal) => {
      clearTimeout(timer)
      try {
        process.kill(-child.pid, 'SIGKILL')
      } catch {}
      try {
        rmSync(workTmp, { recursive: true, force: true })
      } catch {}
      const elapsedMs = Date.now() - started
      resolve({
        file: relFile,
        ok: code === 0 && !timedOut,
        code,
        signal,
        timedOut,
        elapsedMs,
        stdout,
        stderr,
      })
    })
  })
}

async function main(argv = process.argv.slice(2)) {
  const startedAll = Date.now()
  const concurrency = browserTestConcurrency()
  const rawTimeout = Number.parseInt(String(process.env.APP_BROWSER_TEST_TIMEOUT_MS || ''), 10)
  const timeoutMs = Number.isFinite(rawTimeout) && rawTimeout > 0 ? rawTimeout : 180000

  let files
  let captureCount = 0
  let skippedTestCount = 0
  if (argv.length > 0) {
    files = argv
  } else {
    const found = discoverBrowserTests()
    files = found.active
    captureCount = found.captures.length
    skippedTestCount = found.skippedTests.length
  }

  if (files.length === 0) {
    console.error('No browser tests to run.')
    return 1
  }

  const baseTmp = process.env.TMPDIR || tmpdir()
  const scratchRoot = mkdtempSync(path.join(baseTmp, 'loam-browser-tests-'))
  const excludedParts = []
  if (captureCount) excludedParts.push(`${captureCount} capture scripts`)
  if (skippedTestCount) excludedParts.push(`${skippedTestCount} skipped tests`)
  console.log(
    `Running ${files.length} browser test(s), ${concurrency} at a time` +
      (excludedParts.length ? ` (${excludedParts.join(', ')} in test/browser-tests-skip.json)` : ''),
  )

  const results = []
  let nextIdx = 0

  async function worker() {
    while (true) {
      const idx = nextIdx++
      if (idx >= files.length) return
      const rel = files[idx]
      const res = await runOne(rel, { timeoutMs, scratchRoot })
      results.push(res)
      const secs = (res.elapsedMs / 1000).toFixed(1)
      if (res.ok) {
        console.log(`ok   ${path.basename(rel)} (${secs} s)`)
      } else {
        const why = res.timedOut ? `timeout after ${timeoutMs / 1000}s` : `exit ${res.code ?? res.signal}`
        console.error(`FAIL ${path.basename(rel)} (${secs} s, ${why})`)
        const combined = [res.stderr.trim(), res.stdout.trim()].filter(Boolean).join('\n')
        if (combined) {
          const tail = combined.split('\n').slice(-40).join('\n')
          console.error(`--- ${path.basename(rel)} ---\n${tail}\n---`)
        }
      }
    }
  }

  try {
    const workers = Array.from({ length: Math.min(concurrency, files.length) }, () => worker())
    await Promise.all(workers)
  } finally {
    try {
      rmSync(scratchRoot, { recursive: true, force: true })
    } catch {}
  }

  const failed = results.filter((r) => !r.ok)
  const totalSecs = ((Date.now() - startedAll) / 1000).toFixed(1)
  if (failed.length > 0) {
    console.error(
      `${failed.length} failed out of ${files.length} in ${totalSecs} s: ` +
        failed.map((r) => path.basename(r.file)).join(', '),
    )
    return 1
  }
  console.log(`0 failed (${files.length} passed) in ${totalSecs} s`)
  return 0
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  const code = await main()
  process.exit(code)
}
