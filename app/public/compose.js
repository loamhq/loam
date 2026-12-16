import { composing } from './keys.js'
import { mediaFrom } from './attach.js'

// The composer's field: a plain `<textarea>` with auto-lists and paste intake.
//
// Row one used to be a `contenteditable` rich field that rendered bullets,
// `**bold**` and `` `code` `` while typing (from 2026-09-22). Rebuilding the
// DOM from a markdown string and placing the caret by arithmetic broke native
// undo, fought Android IME composition (causing greyed-out Send, missed
// mentions and unsaved drafts), needed manual RTL handling, and left no way
// to continue a list when Enter sends.
//
// The owner, 2026-12-15: "the bold doesn't matter as much, but being able to
// have a bullet list and then to newline into another bullet is very useful.
// Same with numbered list. It is more about the auto listing than about the
// design."
//
// So both the composer and the expanded editor are plain `<textarea>`s again —
// undo, IME, RTL, spellcheck and autocorrect come from the browser — and
// formatting still renders in the sent message (`markdown.js`). Do not rebuild
// a `contenteditable` rich field here.

// A line that starts a bullet or numbered list item. The whitespace after the
// mark is required so `-5` or `1.5` stays plain text.
const LIST_LINE = /^([ \t]*)(?:([-*])|(\d+)([.)]))[ \t](.*)$/

// Compute the edit for pressing the newline key inside a textarea, or `null`
// when the browser's own newline should stand.
//
// Returns `{ from, to, insert, caret, exit? }`:
//   - on a non-empty list item (with the caret at or after the marker): insert
//     `\n` plus the next list marker, keeping leading indentation and marker
//     punctuation, and carrying any text after the caret into the new item;
//   - on a list item with nothing after its marker: remove the marker and leave
//     a blank line after any non-blank preceding line (so follow-on text starts
//     a new paragraph in `markdown.js` instead of lazy-continuing the last item),
//     or leave it empty on line one / after an existing blank line;
//   - anywhere else (plain line, caret before the marker, or multi-line
//     selection): `null`.
export function listContinuation(text, start, end = start) {
  const value = String(text ?? '')
  const from = Math.max(0, Math.min(Number(start) || 0, value.length))
  const to = Math.max(from, Math.min(Number(end) || 0, value.length))
  if (value.slice(from, to).includes('\n')) return null

  const lineStart = value.slice(0, from).lastIndexOf('\n') + 1
  const nl = value.indexOf('\n', to)
  const lineEnd = nl === -1 ? value.length : nl
  const line = value.slice(lineStart, lineEnd)

  const match = LIST_LINE.exec(line)
  if (!match) return null

  const [, indent, bullet, digits, punct, body] = match
  const markerEnd = lineStart + indent.length + (bullet ? 1 : digits.length + 1) + 1
  if (from < markerEnd) return null

  if (body.trim() === '' && from === to) {
    const needsBlank = lineStart >= 2 && value[lineStart - 1] === '\n' && value[lineStart - 2] !== '\n'
    const insert = needsBlank ? '\n' : ''
    return { from: lineStart, to: lineEnd, insert, caret: lineStart + insert.length, exit: true }
  }

  let nextMarker
  if (bullet) {
    nextMarker = `${indent}${bullet} `
  } else {
    const n = Number(digits)
    if (!Number.isSafeInteger(n)) return null
    nextMarker = `${indent}${n + 1}${punct} `
  }
  const insert = `\n${nextMarker}`
  return { from, to, insert, caret: from + insert.length }
}

// Apply `{ from, to, insert, caret }` through `document.execCommand` when
// available so one Cmd/Ctrl+Z undoes the list continuation cleanly. Falls back
// to `setRangeText` (or direct `.value` assignment in fake DOMs) only when
// `execCommand` is unavailable or does not produce the expected text.
export function applyEdit(el, edit) {
  const { from, to, insert, caret } = edit
  const before = String(el.value ?? '')
  const expected = before.slice(0, from) + insert + before.slice(to)

  let applied = false
  if (typeof document !== 'undefined' && typeof document.execCommand === 'function') {
    try {
      if ((edit.exit || insert === '') && to > from) {
        // Delete backward from a collapsed caret (and insert any separating
        // blank line) so one native undo restores the marker with a collapsed
        // caret at its end (ready to keep typing) rather than selected.
        el.setSelectionRange?.(to, to)
        let ok = true
        for (let i = 0; i < to - from; i++) {
          if (!document.execCommand('delete', false)) { ok = false; break }
        }
        if (ok && insert !== '') ok = Boolean(document.execCommand('insertText', false, insert))
        applied = ok && el.value === expected
      } else {
        el.setSelectionRange?.(from, to)
        const ok = document.execCommand('insertText', false, insert)
        applied = Boolean(ok) && el.value === expected
      }
    } catch {
      applied = false
    }
  }

  if (!applied) {
    if (el.value === before && typeof el.setRangeText === 'function') el.setRangeText(insert, from, to, 'end')
    else el.value = expected
    el.setSelectionRange?.(caret, caret)
    return false
  }
  return true
}

// Wire a `<textarea>` with send-key handling, auto-lists, and pasted-file
// intake (both `paste` and Android's `beforeinput` `insertFromPaste` path).
export function composeField(el, { sends = () => false, changed = () => {}, send = () => {}, files = () => {}, key = () => false } = {}) {
  let inputSeen = false
  let skipNextBreak = false

  const continueList = (event) => {
    if (el.readOnly || el.disabled) return false
    const start = el.selectionStart
    const end = el.selectionEnd ?? start
    if (typeof start !== 'number') return false
    const edit = listContinuation(el.value, start, end)
    if (!edit) return false
    event.preventDefault?.()
    inputSeen = false
    applyEdit(el, edit)
    if (!inputSeen) changed()
    return true
  }

  el.addEventListener('input', () => {
    inputSeen = true
    changed()
  })

  el.addEventListener('keydown', (event) => {
    skipNextBreak = false
    if (composing(event) || key(event)) return
    if (sends(event)) {
      event.preventDefault?.()
      send()
      return
    }
    if (event.key === 'Enter' && !event.ctrlKey && !event.metaKey && !event.altKey) {
      const enterSends = Boolean(sends({ key: 'Enter' }))
      const wantsList = enterSends ? Boolean(event.shiftKey) : !event.shiftKey
      if (!wantsList) {
        // An explicit Shift+Enter when Enter already makes a line inserts a
        // plain break without continuing a list; tell `beforeinput` to stand aside.
        skipNextBreak = true
        return
      }
      continueList(event)
    }
  })

  el.addEventListener('paste', (event) => {
    const images = mediaFrom(event.clipboardData)
    if (images.length === 0) return
    files(images)
    const said = event.clipboardData?.getData?.('text/plain') ?? ''
    if (said === '') event.preventDefault?.()
  })

  // Two things arrive on `beforeinput`:
  // 1. Android keyboards (Gboard et al.) often paste an image via `beforeinput`
  //    with `inputType: 'insertFromPaste'` and `dataTransfer` carrying the file,
  //    without firing `paste`.
  // 2. Android keyboards under composition often send `keydown` with
  //    `key: 'Unidentified'` / `keyCode: 229`, then commit the word and emit
  //    `beforeinput` (`insertLineBreak` / `insertParagraph`). Handling that here
  //    keeps auto-lists working on phone keyboards too.
  el.addEventListener('beforeinput', (event) => {
    const type = String(event.inputType ?? '')
    if (type === 'insertFromPaste' || type === 'insertFromDrop') {
      const images = mediaFrom(event.dataTransfer)
      if (images.length === 0) return
      event.preventDefault?.()
      files(images)
      return
    }
    if (type === 'insertLineBreak' || type === 'insertParagraph') {
      if (skipNextBreak) {
        skipNextBreak = false
        return
      }
      if (event.isComposing || event.cancelable === false) return
      if (sends({ key: 'Enter' })) return
      continueList(event)
    }
  })

  return el
}
