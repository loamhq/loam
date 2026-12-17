import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import {
  browserTestConcurrency,
  discoverBrowserTests,
  loadSkipList,
} from './run-browser-tests.mjs'

const APP_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')

test('browserTestConcurrency respects env override and caps default at 4', () => {
  assert.equal(browserTestConcurrency({ cpus: 1, env: {} }), 1)
  assert.equal(browserTestConcurrency({ cpus: 2, env: {} }), 2)
  assert.equal(browserTestConcurrency({ cpus: 4, env: {} }), 4)
  assert.equal(browserTestConcurrency({ cpus: 16, env: {} }), 4)
  assert.equal(browserTestConcurrency({ cpus: 4, env: { APP_BROWSER_TEST_CONCURRENCY: '2' } }), 2)
  assert.equal(browserTestConcurrency({ cpus: 4, env: { APP_BROWSER_TEST_CONCURRENCY: 'bad' } }), 4)
})

test('discoverBrowserTests auto-includes new *-browser.mjs files and splits capture scripts from skipped tests', () => {
  const dir = mkdtempSync(path.join(tmpdir(), 'run-browser-tests-'))
  try {
    writeFileSync(path.join(dir, 'steady-browser.mjs'), '')
    writeFileSync(path.join(dir, 'newly-contributed-browser.mjs'), '')
    writeFileSync(path.join(dir, 'capture-only-browser.mjs'), '')
    writeFileSync(path.join(dir, 'temporarily-skipped-browser.mjs'), '')
    writeFileSync(path.join(dir, 'unit.test.js'), '')
    const skipFile = path.join(dir, 'browser-tests-skip.json')
    writeFileSync(skipFile, JSON.stringify({
      _note: 'split format',
      capture_scripts: {
        'capture-only-browser.mjs': 'evidence capture script (requires CAPTURE_EVIDENCE env var)',
      },
      skipped_tests: {
        'temporarily-skipped-browser.mjs': 'known upstream issue #123',
      },
    }))

    const found = discoverBrowserTests({ testDir: dir, skipFile })
    assert.deepEqual(found.active, [
      'test/newly-contributed-browser.mjs',
      'test/steady-browser.mjs',
    ])
    assert.deepEqual(found.captures, [
      {
        name: 'capture-only-browser.mjs',
        reason: 'evidence capture script (requires CAPTURE_EVIDENCE env var)',
        category: 'capture_scripts',
      },
    ])
    assert.deepEqual(found.skippedTests, [
      {
        name: 'temporarily-skipped-browser.mjs',
        reason: 'known upstream issue #123',
        category: 'skipped_tests',
      },
    ])
    assert.equal(found.skipped.length, 2)
    assert.equal(found.total, 4)
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('loadSkipList returns empty structure when skip file is absent', () => {
  const dir = mkdtempSync(path.join(tmpdir(), 'run-browser-tests-missing-'))
  try {
    assert.deepEqual(loadSkipList(path.join(dir, 'missing.json')), { entries: {}, categories: {} })
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('every entry in app/test/browser-tests-skip.json exists in app/test/', () => {
  const testDir = path.join(APP_ROOT, 'test')
  const { entries } = loadSkipList(path.join(testDir, 'browser-tests-skip.json'))
  const missing = Object.keys(entries).filter((name) => !existsSync(path.join(testDir, name)))
  assert.deepEqual(missing, [], `Stale entries in browser-tests-skip.json: ${missing.join(', ')}`)
})
