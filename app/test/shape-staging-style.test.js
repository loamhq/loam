import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'

test('Apps explicitly resets native button surfaces and gives anchors the same pill layout', async () => {
  const css = await readFile('public/apps.css', 'utf8')
  const row = /\.apps-row\s*\{([^}]+)\}/.exec(css)[1]
  assert.match(row, /background:(?:transparent|var\(--paper-pane\))/)
  assert.match(row, /border:0;/)
  assert.ok(Number(/min-height:(\d+)px/.exec(row)[1]) >= 44)
  assert.match(css, /\.apps-details \.pillbtn[^}]+text-decoration:none/)
})
