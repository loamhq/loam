// Unit tests for `public/compose.js`: plain `<textarea>` auto-lists and
// pasted-file intake.
//
// Browser-level checks (real native undo stack, 390px touch and 1440px desktop,
// Shift+Enter with Enter-sends, Android beforeinput) live in
// `test/compose-browser.mjs`.

import test from 'node:test'
import assert from 'node:assert/strict'

import { installDom } from './fakedom.js'
import { sends } from '../public/keys.js'

installDom()
const { listContinuation, applyEdit, composeField } = await import('../public/compose.js')
const { mount: mountComposer } = await import('../public/page/composer.js')
const { markdown } = await import('../public/markdown.js')

const applyPure = (text, start, end = start) => {
  const edit = listContinuation(text, start, end)
  if (!edit) return null
  return {
    text: text.slice(0, edit.from) + edit.insert + text.slice(edit.to),
    caret: edit.caret,
    edit,
  }
}

// ------------------------------------------------------ pure listContinuation

test('bullet items continue with the same mark and leading indentation', () => {
  assert.deepEqual(applyPure('- milk', 6), {
    text: '- milk\n- ',
    caret: 9,
    edit: { from: 6, to: 6, insert: '\n- ', caret: 9 },
  })
  assert.deepEqual(applyPure('* milk', 6), {
    text: '* milk\n* ',
    caret: 9,
    edit: { from: 6, to: 6, insert: '\n* ', caret: 9 },
  })
  assert.deepEqual(applyPure('  - nested', 10), {
    text: '  - nested\n  - ',
    caret: 15,
    edit: { from: 10, to: 10, insert: '\n  - ', caret: 15 },
  })
  assert.deepEqual(applyPure('\t* tabbed', 9), {
    text: '\t* tabbed\n\t* ',
    caret: 13,
    edit: { from: 9, to: 9, insert: '\n\t* ', caret: 13 },
  })
})

test('numbered items increment the number and preserve punctuation and indentation', () => {
  assert.deepEqual(applyPure('1. first', 8), {
    text: '1. first\n2. ',
    caret: 12,
    edit: { from: 8, to: 8, insert: '\n2. ', caret: 12 },
  })
  assert.deepEqual(applyPure('1) first', 8), {
    text: '1) first\n2) ',
    caret: 12,
    edit: { from: 8, to: 8, insert: '\n2) ', caret: 12 },
  })
  assert.deepEqual(applyPure('1. a\n9. ninth', 13), {
    text: '1. a\n9. ninth\n10. ',
    caret: 18,
    edit: { from: 13, to: 13, insert: '\n10. ', caret: 18 },
  })
  assert.deepEqual(applyPure('  3) third', 10), {
    text: '  3) third\n  4) ',
    caret: 16,
    edit: { from: 10, to: 10, insert: '\n  4) ', caret: 16 },
  })
})

test('empty list items remove their marker and leave a blank line after preceding items', () => {
  assert.deepEqual(applyPure('- milk\n- ', 9), {
    text: '- milk\n\n',
    caret: 8,
    edit: { from: 7, to: 9, insert: '\n', caret: 8, exit: true },
  })
  assert.deepEqual(applyPure('- milk\n- eggs\n- ', 16), {
    text: '- milk\n- eggs\n\n',
    caret: 15,
    edit: { from: 14, to: 16, insert: '\n', caret: 15, exit: true },
  })
  assert.deepEqual(applyPure('* milk\n* ', 9), {
    text: '* milk\n\n',
    caret: 8,
    edit: { from: 7, to: 9, insert: '\n', caret: 8, exit: true },
  })
  assert.deepEqual(applyPure('1. a\n2. ', 8), {
    text: '1. a\n\n',
    caret: 6,
    edit: { from: 5, to: 8, insert: '\n', caret: 6, exit: true },
  })
  assert.deepEqual(applyPure('1) a\n2) ', 8), {
    text: '1) a\n\n',
    caret: 6,
    edit: { from: 5, to: 8, insert: '\n', caret: 6, exit: true },
  })
  // Follow-on text typed after leaving a list renders as its own paragraph,
  // not lazy-continued inside the last list item.
  const exited = applyPure('- milk\n- eggs\n- ', 16)
  const blocks = markdown(`${exited.text}thanks`)
  assert.deepEqual(blocks.map((n) => n.tag), ['ul', 'p'])
  assert.equal(blocks[0].childNodes.length, 2)
  assert.equal(blocks[1].textContent, 'thanks')

  // On line one or after an already-blank line, no extra blank line is added.
  assert.deepEqual(applyPure('  -   ', 6), {
    text: '',
    caret: 0,
    edit: { from: 0, to: 6, insert: '', caret: 0, exit: true },
  })
  assert.deepEqual(applyPure('- \n- next', 2), {
    text: '\n- next',
    caret: 0,
    edit: { from: 0, to: 2, insert: '', caret: 0, exit: true },
  })
  assert.deepEqual(applyPure('hello\n\n- ', 9), {
    text: 'hello\n\n',
    caret: 7,
    edit: { from: 7, to: 9, insert: '', caret: 7, exit: true },
  })
  assert.deepEqual(applyPure('\n- ', 3), {
    text: '\n',
    caret: 1,
    edit: { from: 1, to: 3, insert: '', caret: 1, exit: true },
  })
})

test('mid-line Enter carries the rest of the line into the new list item', () => {
  assert.deepEqual(applyPure('- milk and eggs', 6), {
    text: '- milk\n-  and eggs',
    caret: 9,
    edit: { from: 6, to: 6, insert: '\n- ', caret: 9 },
  })
  assert.deepEqual(applyPure('1. first second', 9), {
    text: '1. first \n2. second',
    caret: 13,
    edit: { from: 9, to: 9, insert: '\n2. ', caret: 13 },
  })
  // Replacing a same-line selection inside the body continues the list.
  assert.deepEqual(applyPure('- milk and eggs', 6, 11), {
    text: '- milk\n- eggs',
    caret: 9,
    edit: { from: 6, to: 11, insert: '\n- ', caret: 9 },
  })
})

test('non-list lines, caret before the marker, and multi-line selections return null', () => {
  assert.equal(listContinuation('plain text', 10), null)
  assert.equal(listContinuation('-5 degrees', 10), null)
  assert.equal(listContinuation('1.5 liters', 10), null)
  assert.equal(listContinuation('---', 3), null)
  // Caret before or inside the marker lets the browser insert a plain newline.
  assert.equal(listContinuation('- milk', 0), null)
  assert.equal(listContinuation('- milk', 1), null)
  assert.equal(listContinuation('  - milk', 2), null)
  assert.equal(listContinuation('1. first', 2), null)
  // Selecting the whole item line or across lines lets the browser replace natively.
  assert.equal(listContinuation('- milk', 0, 6), null)
  assert.equal(listContinuation('- a\n- b', 2, 6), null)
  // Oversized digit strings do not overflow into Infinity.
  assert.equal(listContinuation('999999999999999999999. huge', 27), null)
})

// --------------------------------------------------- composeField key routing

test('when Enter makes a line, Enter continues lists and Shift+Enter leaves a plain newline', () => {
  const changes = []
  let sent = 0
  const el = composeField(document.createElement('textarea'), {
    sends: (e) => sends(e, 'modifier', false),
    send: () => (sent += 1),
    changed: () => changes.push(el.value),
  })

  el.value = '- milk'
  let prevented = 0
  el.fire('keydown', { key: 'Enter', preventDefault: () => (prevented += 1) })
  assert.equal(prevented, 1)
  assert.equal(el.value, '- milk\n- ')
  assert.equal(el.selectionStart, 9)
  assert.equal(changes.at(-1), '- milk\n- ')

  // Pressing Enter on the empty bullet removes the marker and leaves a blank line.
  prevented = 0
  el.fire('keydown', { key: 'Enter', preventDefault: () => (prevented += 1) })
  assert.equal(prevented, 1)
  assert.equal(el.value, '- milk\n\n')
  assert.equal(el.selectionStart, 8)

  // Shift+Enter when Enter already makes a line does not continue a list, even
  // if beforeinput follows keydown.
  el.value = '- milk'
  prevented = 0
  el.fire('keydown', { key: 'Enter', shiftKey: true, preventDefault: () => (prevented += 1) })
  el.fire('beforeinput', { inputType: 'insertLineBreak', preventDefault: () => (prevented += 1) })
  assert.equal(prevented, 0)
  assert.equal(el.value, '- milk')

  // Cmd/Ctrl+Enter still sends.
  el.fire('keydown', { key: 'Enter', ctrlKey: true, preventDefault: () => (prevented += 1) })
  assert.equal(prevented, 1)
  assert.equal(sent, 1)
})

test('when Enter sends, Enter sends and Shift+Enter continues and ends lists', () => {
  const changes = []
  let sent = 0
  const el = composeField(document.createElement('textarea'), {
    sends: (e) => sends(e, 'enter', false),
    send: () => (sent += 1),
    changed: () => changes.push(el.value),
  })

  el.value = '1. first'
  let prevented = 0
  el.fire('keydown', { key: 'Enter', shiftKey: true, preventDefault: () => (prevented += 1) })
  assert.equal(prevented, 1)
  assert.equal(el.value, '1. first\n2. ')
  assert.equal(el.selectionStart, 12)
  assert.equal(sent, 0)

  // Shift+Enter again on the empty `2. ` removes it and leaves a blank line.
  prevented = 0
  el.fire('keydown', { key: 'Enter', shiftKey: true, preventDefault: () => (prevented += 1) })
  assert.equal(prevented, 1)
  assert.equal(el.value, '1. first\n\n')
  assert.equal(el.selectionStart, 10)

  // Plain Enter sends.
  prevented = 0
  el.fire('keydown', { key: 'Enter', preventDefault: () => (prevented += 1) })
  assert.equal(prevented, 1)
  assert.equal(sent, 1)
})

test('beforeinput insertLineBreak and insertParagraph continue lists for Android IME', () => {
  const changes = []
  const el = composeField(document.createElement('textarea'), {
    sends: (e) => sends(e, 'enter', true), // mobile: Enter makes a line
    changed: () => changes.push(el.value),
  })

  // Android IME sends keyCode 229 on keydown, commits the word, then fires beforeinput.
  el.value = '- milk'
  let prevented = 0
  el.fire('keydown', { key: 'Unidentified', keyCode: 229, isComposing: true, preventDefault: () => (prevented += 1) })
  assert.equal(prevented, 0)
  el.fire('beforeinput', { inputType: 'insertLineBreak', isComposing: false, preventDefault: () => (prevented += 1) })
  assert.equal(prevented, 1)
  assert.equal(el.value, '- milk\n- ')
  assert.equal(el.selectionStart, 9)
  assert.equal(changes.at(-1), '- milk\n- ')

  // insertParagraph on empty marker ends the list with a blank line.
  prevented = 0
  el.fire('beforeinput', { inputType: 'insertParagraph', isComposing: false, preventDefault: () => (prevented += 1) })
  assert.equal(prevented, 1)
  assert.equal(el.value, '- milk\n\n')

  // Non-cancelable or still-composing beforeinput events are left alone.
  el.value = '- milk'
  prevented = 0
  el.fire('beforeinput', { inputType: 'insertLineBreak', isComposing: true, preventDefault: () => (prevented += 1) })
  el.fire('beforeinput', { inputType: 'insertLineBreak', cancelable: false, preventDefault: () => (prevented += 1) })
  assert.equal(prevented, 0)
  assert.equal(el.value, '- milk')
})

test('mention picker key handler and readOnly/disabled states take precedence', () => {
  let sent = 0
  const el = composeField(document.createElement('textarea'), {
    sends: (e) => sends(e, 'enter', false),
    send: () => (sent += 1),
    key: (e) => e.key === 'Enter',
  })
  el.value = '- @qu'
  let prevented = 0
  el.fire('keydown', { key: 'Enter', preventDefault: () => (prevented += 1) })
  assert.equal(sent, 0)
  assert.equal(prevented, 0)

  const ro = composeField(document.createElement('textarea'), { sends: () => false })
  ro.value = '- milk'
  ro.readOnly = true
  ro.fire('keydown', { key: 'Enter', preventDefault: () => (prevented += 1) })
  assert.equal(prevented, 0)
  assert.equal(ro.value, '- milk')
})

test('applyEdit uses execCommand when available and falls back cleanly when it fails', (t) => {
  const prevExec = document.execCommand
  t.after(() => {
    if (prevExec === undefined) delete document.execCommand
    else document.execCommand = prevExec
  })

  const calls = []
  const el = document.createElement('textarea')
  el.value = '- milk'
  document.execCommand = (cmd, ui, arg) => {
    calls.push([cmd, arg])
    if (cmd === 'insertText') {
      el.setRangeText(arg, el.selectionStart, el.selectionEnd, 'end')
      return true
    }
    if (cmd === 'delete') {
      const from = el.selectionStart === el.selectionEnd ? Math.max(0, el.selectionStart - 1) : el.selectionStart
      el.setRangeText('', from, el.selectionEnd, 'end')
      return true
    }
    return false
  }

  assert.equal(applyEdit(el, listContinuation(el.value, 6)), true)
  assert.equal(el.value, '- milk\n- ')
  assert.deepEqual(calls.at(-1), ['insertText', '\n- '])

  assert.equal(applyEdit(el, listContinuation(el.value, 9)), true)
  assert.equal(el.value, '- milk\n\n')
  assert.deepEqual(calls.slice(-3), [['delete', undefined], ['delete', undefined], ['insertText', '\n']])

  // Fallback when execCommand returns false.
  document.execCommand = () => false
  el.value = '1. a'
  assert.equal(applyEdit(el, listContinuation(el.value, 4)), false)
  assert.equal(el.value, '1. a\n2. ')
  assert.equal(el.selectionStart, 8)
})

// ------------------------------------------------------------ pasted files

test('paste hands out clipboard images and leaves plain text pasting to the textarea', () => {
  const taken = []
  const el = composeField(document.createElement('textarea'), { files: (entries) => taken.push(...entries) })
  const shot = { name: '', size: 900, type: 'image/png' }

  // Image only: handed out and default prevented.
  let prevented = 0
  el.fire('paste', {
    preventDefault: () => (prevented += 1),
    clipboardData: {
      getData: () => '',
      items: [{ kind: 'file', type: 'image/png', getAsFile: () => shot }],
    },
  })
  assert.equal(taken.length, 1)
  assert.equal(taken[0].file, shot)
  assert.match(taken[0].name, /^pasted-\d{8}T\d{6}Z\.png$/)
  assert.equal(prevented, 1)

  // Image + text: image handed out and default NOT prevented so the textarea
  // pastes the plain text natively and keeps its undo stack.
  prevented = 0
  el.fire('paste', {
    preventDefault: () => (prevented += 1),
    clipboardData: {
      getData: (type) => (type === 'text/plain' ? 'like this:' : ''),
      items: [{ kind: 'file', type: 'image/png', getAsFile: () => shot }],
    },
  })
  assert.equal(taken.length, 2)
  assert.equal(prevented, 0)

  // Plain text / HTML without files: untouched so the textarea handles it natively.
  prevented = 0
  el.fire('paste', {
    preventDefault: () => (prevented += 1),
    clipboardData: {
      getData: (type) => (type === 'text/plain' ? '- milk' : '<ul><li>milk</li></ul>'),
      items: [],
    },
  })
  assert.equal(taken.length, 2)
  assert.equal(prevented, 0)
})

test('beforeinput insertFromPaste / insertFromDrop hands out files and ignores file-less pastes', () => {
  const taken = []
  const el = composeField(document.createElement('textarea'), { files: (entries) => taken.push(...entries) })
  const shot = { name: 'screenshot.png', size: 900, type: 'image/png' }
  let prevented = 0

  el.fire('beforeinput', {
    inputType: 'insertFromPaste',
    preventDefault: () => (prevented += 1),
    dataTransfer: { files: [shot] },
  })
  assert.equal(taken.length, 1)
  assert.equal(taken[0].file, shot)
  assert.equal(taken[0].name, 'screenshot.png')
  assert.equal(prevented, 1)

  el.fire('beforeinput', { inputType: 'insertFromPaste', preventDefault: () => (prevented += 1), dataTransfer: { files: [], items: [] } })
  el.fire('beforeinput', { inputType: 'insertText', preventDefault: () => (prevented += 1), data: 'a' })
  el.fire('beforeinput', { inputType: 'insertFromPaste', preventDefault: () => (prevented += 1) })
  assert.equal(prevented, 1)
  assert.equal(taken.length, 1)
})

// --------------------------------------------------- composer auto-grow sync

function fakeComposerHost(panelId = 'main') {
  return {
    panelId,
    state: { screen: 'threads', draftFocused: false, editor: false, wide: true, pop: null, sheet: null, attach: { items: [] }, providers: [] },
    sendKeys: { sends: () => false, hint: '' },
    registry: { emit() {}, draw: () => [], component: (_, { defaultView }) => defaultView() },
    threads: { st: { open: null }, mention() {}, mentionKey: () => false, send() {}, catalog: () => [], defaultName: () => '' },
    fieldActivity: () => null,
    schedule() {},
    fitViewport() {},
    saveDraft() {},
    intake() {},
    picked() {},
  }
}

test('syncDraftHeight recovers after hidden growDraft, memoizes unrelated redraws, preserves scrollTop, and reacts to ResizeObserver', (t) => {
  const prevRO = globalThis.ResizeObserver
  const observers = []
  globalThis.ResizeObserver = class {
    constructor(cb) { this.cb = cb; this.targets = []; observers.push(this) }
    observe(node) { this.targets.push(node) }
    disconnect() { this.targets = [] }
    trigger() { this.cb() }
  }
  t.after(() => {
    if (prevRO === undefined) delete globalThis.ResizeObserver
    else globalThis.ResizeObserver = prevRO
  })

  const root = document.createElement('div')
  root.__document = true
  const comp = mountComposer(fakeComposerHost('main'))
  const el = comp.draft
  root.appendChild(el)
  t.after(() => { if (el.parentNode) el.parentNode.removeChild(el) })

  // Model a real browser layout: scrollHeight depends on clientWidth and lines.
  let layoutWidth = 0
  let scrollReads = 0
  Object.defineProperty(el, 'clientWidth', { configurable: true, get: () => layoutWidth })
  Object.defineProperty(el, 'scrollHeight', {
    configurable: true,
    get() {
      scrollReads += 1
      if (!el.isConnected || layoutWidth <= 0) return 0
      const lines = el.value.split('\n').reduce((sum, line) => sum + Math.max(1, Math.ceil((line.length || 1) / Math.max(10, Math.floor(layoutWidth / 9)))), 0)
      return Math.max(36, 8 + lines * 22)
    },
  })

  // 1. Dictation race: field hidden (`clientWidth === 0`), text lands, growDraft runs while hidden.
  el.value = 'Line 1\nLine 2\nLine 3\nLine 4'
  comp.growDraft()
  assert.equal(el.style.height, '', 'hidden growDraft leaves no stale pixel height')

  // First visible render reveals the field at 360px -> syncDraftHeight grows immediately.
  layoutWidth = 360
  comp.syncDraftHeight()
  assert.equal(el.style.height, '96px', 'first visible sync grows to fit all 4 lines')

  // 2. Unrelated redraws are a no-op (no scrollHeight reads, no style writes, scrollTop untouched).
  el.value = 'L1\nL2\nL3\nL4\nL5\nL6\nL7\nL8\nL9'
  comp.syncDraftHeight()
  assert.equal(el.style.height, `${comp.DRAFT_MAX_PX}px`)
  el.scrollTop = 48
  const readsBefore = scrollReads
  comp.syncDraftHeight()
  comp.syncDraftHeight()
  assert.equal(scrollReads, readsBefore, 'unrelated redraws do not re-measure scrollHeight')
  assert.equal(el.scrollTop, 48, 'unrelated redraws preserve scrollTop')

  // Height-only ResizeObserver notification with unchanged width is also a no-op.
  assert.equal(observers.length, 1)
  observers[0].trigger()
  assert.equal(scrollReads, readsBefore, 'height-only resize does not re-measure or loop')

  // 3. Re-measuring a scrolled >6-line draft (e.g. typing a character) preserves scrollTop.
  el.value += '\nL10'
  comp.growDraft()
  assert.equal(el.style.height, `${comp.DRAFT_MAX_PX}px`)
  assert.equal(el.scrollTop, 48, 're-measuring an overflowing draft preserves scrollTop')

  // 4. Viewport/panel width narrowing wraps a single long paragraph onto more lines via ResizeObserver.
  el.value = 'A '.repeat(45).trim()
  layoutWidth = 700
  comp.syncDraftHeight()
  const wideHeight = parseInt(el.style.height, 10)
  layoutWidth = 220
  observers[0].trigger()
  const narrowHeight = parseInt(el.style.height, 10)
  assert.ok(narrowHeight > wideHeight, `narrowing width grows wrapped draft (${wideHeight}px -> ${narrowHeight}px)`)

  // 5. Hiding and revealing without changing text still re-measures if width changed while hidden.
  layoutWidth = 0
  comp.syncDraftHeight()
  layoutWidth = 700
  comp.syncDraftHeight()
  assert.equal(parseInt(el.style.height, 10), wideHeight)

  // 6. Clearing the draft shrinks it back to compact CSS default (`''`).
  el.value = ''
  comp.syncDraftHeight()
  assert.equal(el.style.height, '')
})
