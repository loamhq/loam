import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import {
  browserTestConcurrency,
  discoverBrowserTests,
  loadSkipList,
} from './run-browser-tests.mjs'

test('browserTestConcurrency respects env override and caps default at 4', () => {
  assert.equal(browserTestConcurrency({ cpus: 1, env: {} }), 1)
  assert.equal(browserTestConcurrency({ cpus: 2, env: {} }), 2)
  assert.equal(browserTestConcurrency({ cpus: 4, env: {} }), 4)
  assert.equal(browserTestConcurrency({ cpus: 16, env: {} }), 4)
  assert.equal(browserTestConcurrency({ cpus: 4, env: { APP_BROWSER_TEST_CONCURRENCY: '2' } }), 2)
  assert.equal(browserTestConcurrency({ cpus: 4, env: { APP_BROWSER_TEST_CONCURRENCY: 'bad' } }), 4)
})

test('discoverBrowserTests auto-includes new *-browser.mjs files and skips listed legacy ones', () => {
  const dir = mkdtempSync(path.join(tmpdir(), 'run-browser-tests-'))
  try {
    writeFileSync(path.join(dir, 'steady-browser.mjs'), '')
    writeFileSync(path.join(dir, 'newly-contributed-browser.mjs'), '')
    writeFileSync(path.join(dir, 'legacy-evidence-browser.mjs'), '')
    writeFileSync(path.join(dir, 'unit.test.js'), '')
    const skipFile = path.join(dir, 'browser-tests-skip.json')
    writeFileSync(skipFile, JSON.stringify({
      'legacy-evidence-browser.mjs': 'requires manual EVIDENCE dir',
    }))

    const found = discoverBrowserTests({ testDir: dir, skipFile })
    assert.deepEqual(found.active, [
      'test/newly-contributed-browser.mjs',
      'test/steady-browser.mjs',
    ])
    assert.deepEqual(found.skipped, [
      { name: 'legacy-evidence-browser.mjs', reason: 'requires manual EVIDENCE dir' },
    ])
    assert.equal(found.total, 3)
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('loadSkipList returns empty object when skip file is absent', () => {
  const dir = mkdtempSync(path.join(tmpdir(), 'run-browser-tests-missing-'))
  try {
    assert.deepEqual(loadSkipList(path.join(dir, 'missing.json')), {})
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})
