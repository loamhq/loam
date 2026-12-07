import test from 'node:test'
import assert from 'node:assert/strict'
import {
  parseUnifiedDiff,
  describeFileChange,
  describeFileHeaderMeta,
  describeEmptyHunkNote,
  significantCommits,
  splitSignoffLine,
} from '../public/report-diff.js'

test('parseUnifiedDiff summarizes modified files, multiple hunks, and strips raw git headers', () => {
  const diff = [
    'diff --git a/CONTRIBUTING.md b/CONTRIBUTING.md',
    'index 93bce256..0ae33a35 100644',
    '--- a/CONTRIBUTING.md',
    '+++ b/CONTRIBUTING.md',
    '@@ -24,3 +24,5 @@',
    ' Run the checks before opening a pull request.',
    '+The full suite takes about two minutes on a small server.',
    '+The web app suite takes about one minute.',
    ' Keep changes focused on one purpose.',
    'diff --git a/lib/x.py b/lib/x.py',
    'index 18a4c2d..9b30f1e 100644',
    '--- a/lib/x.py',
    '+++ b/lib/x.py',
    '@@ -10,4 +10,5 @@ def drain():',
    '     buf = pop()',
    '-    if buf:',
    '-        write(buf)',
    '+    if buf or pending:',
    '+        write(buf, fsync=True)',
    '+        notify()',
    '@@ -40,2 +41,2 @@ def close():',
    '     return True',
    ' ',
  ].join('\n')

  const files = parseUnifiedDiff(diff)
  assert.equal(files.length, 2)

  assert.equal(files[0].path, 'CONTRIBUTING.md')
  assert.equal(files[0].added, 2)
  assert.equal(files[0].removed, 0)
  assert.equal(describeFileChange(files[0]), '2 lines added')
  assert.equal(describeFileHeaderMeta(files[0]), '')
  assert.equal(files[0].hunks.length, 1)

  assert.equal(files[1].path, 'lib/x.py')
  assert.equal(files[1].added, 3)
  assert.equal(files[1].removed, 2)
  assert.equal(describeFileChange(files[1]), '3 added, 2 removed')
  assert.equal(files[1].hunks.length, 2)

  const allText = files.flatMap((f) => f.hunks.flatMap((h) => h.lines.map((l) => l.text))).join('\n')
  assert.equal(allText.includes('diff --git'), false)
  assert.equal(allText.includes('index 93bce256'), false)
  assert.equal(allText.includes('@@'), false)
  assert.ok(allText.includes('write(buf, fsync=True)'))
})

test('parseUnifiedDiff describes new, deleted, renamed, binary, mode-changed, and quoted files in plain words', () => {
  const diff = [
    'diff --git a/docs/new-guide.md b/docs/new-guide.md',
    'new file mode 100644',
    'index 0000000..1111111',
    '--- /dev/null',
    '+++ b/docs/new-guide.md',
    '@@ -0,0 +1,2 @@',
    '+---',
    '+Hello world',
    'diff --git a/old.txt b/old.txt',
    'deleted file mode 100644',
    'index 2222222..0000000',
    '--- a/old.txt',
    '+++ /dev/null',
    '@@ -1,1 +0,0 @@',
    '-goodbye',
    'diff --git a/lib/old_name.py b/lib/new_name.py',
    'similarity index 92%',
    'rename from lib/old_name.py',
    'rename to lib/new_name.py',
    'index 3333333..4444444 100644',
    '--- a/lib/old_name.py',
    '+++ b/lib/new_name.py',
    '@@ -1,2 +1,2 @@',
    '-x = 1',
    '+x = 2',
    'diff --git a/bin/tool b/bin/tool',
    'old mode 100644',
    'new mode 100755',
    'diff --git a/assets/logo.png b/assets/logo.png',
    'new file mode 100644',
    'index 0000000..5555555',
    'Binary files /dev/null and b/assets/logo.png differ',
    'diff --git "a/docs/my notes.md" "b/docs/my notes.md"',
    'index 6666666..7777777 100644',
    '--- "a/docs/my notes.md"',
    '+++ "b/docs/my notes.md"',
    '@@ -1 +1 @@',
    '-old line',
    '+new line',
    '\\ No newline at end of file',
  ].join('\n')

  const files = parseUnifiedDiff(diff)
  assert.equal(files.length, 6)

  // New file, including a line starting with `---` preserved inside the hunk
  assert.equal(files[0].path, 'docs/new-guide.md')
  assert.equal(describeFileChange(files[0]), 'new file, 2 lines added')
  assert.equal(describeFileHeaderMeta(files[0]), 'New file')
  assert.equal(files[0].hunks[0].lines[0].text, '---')

  // Deleted file
  assert.equal(files[1].path, 'old.txt')
  assert.equal(describeFileChange(files[1]), 'deleted, 1 line removed')
  assert.equal(describeFileHeaderMeta(files[1]), 'Deleted')

  // Renamed file with edits
  assert.equal(files[2].path, 'lib/new_name.py')
  assert.equal(describeFileChange(files[2]), 'renamed from lib/old_name.py, 1 added, 1 removed')
  assert.equal(describeFileHeaderMeta(files[2]), 'Renamed from lib/old_name.py')

  // Mode-only change
  assert.equal(files[3].path, 'bin/tool')
  assert.equal(describeFileChange(files[3]), 'made executable')
  assert.equal(describeFileHeaderMeta(files[3]), 'Made executable')
  assert.equal(describeEmptyHunkNote(files[3]), 'No text changes.')

  // Binary file
  assert.equal(files[4].path, 'assets/logo.png')
  assert.equal(describeFileChange(files[4]), 'new binary file')
  assert.equal(describeFileHeaderMeta(files[4]), 'New binary file')
  assert.equal(describeEmptyHunkNote(files[4]), 'Binary contents are not shown as text.')

  // Quoted path with space & no trailing newline note
  assert.equal(files[5].path, 'docs/my notes.md')
  assert.equal(describeFileChange(files[5]), '1 added, 1 removed')
  assert.equal(files[5].hunks[0].lines.at(-1).kind, 'note')
  assert.equal(files[5].hunks[0].lines.at(-1).text, 'No trailing newline')
})

test('significantCommits hides a single commit matching the title and keeps distinct or multiple commits', () => {
  assert.deepEqual(
    significantCommits([{ sha: 'abc', subject: 'Say how long the checks take' }], 'Say how long the checks take'),
    [],
  )
  assert.deepEqual(
    significantCommits([{ sha: 'abc', subject: 'Say how long the checks take.' }], 'say how long the checks take'),
    [],
  )
  assert.equal(
    significantCommits([{ sha: 'abc', subject: 'Add timing note to contributing guide' }], 'Say how long the checks take').length,
    1,
  )
  assert.equal(
    significantCommits([
      { sha: 'abc', subject: 'Say how long the checks take' },
      { sha: 'def', subject: 'Update test fixture' },
    ], 'Say how long the checks take').length,
    2,
  )
})

test('splitSignoffLine keeps exact text and gives clean break points before @', () => {
  const email = `${1048576}+ada-sample@users.` + 'noreply.github.com'
  const line = `Signed-off-by: Ada Sample <${email}>`
  const parts = splitSignoffLine(line)
  assert.equal(parts.prefix, 'Signed-off-by: Ada Sample ')
  assert.equal(parts.local, '<1048576+ada-sample')
  assert.deepEqual(parts.domainParts, ['@users.noreply.github.com>'])
  assert.equal(parts.prefix + parts.local + parts.domainParts.join(''), line)

  const longEmail = `ada@very-long-subdomain.engineering.example.org`
  const longLine = `Signed-off-by: Ada Sample <${longEmail}>`
  const longParts = splitSignoffLine(longLine)
  assert.equal(longParts.prefix + longParts.local + longParts.domainParts.join(''), longLine)
  assert.equal(longParts.domainParts.at(-1), '.example.org>')

  const claLine = `Contributor-agreement: CLA-1.0 Ada Sample <${email}>`
  const claParts = splitSignoffLine(claLine)
  assert.equal(claParts.prefix, 'Contributor-agreement: CLA-1.0 Ada Sample ')
  assert.equal(claParts.local, '<1048576+ada-sample')
  assert.deepEqual(claParts.domainParts, ['@users.noreply.github.com>'])
  assert.equal(claParts.prefix + claParts.local + claParts.domainParts.join(''), claLine)
})
