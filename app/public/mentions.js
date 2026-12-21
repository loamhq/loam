// Shared @mention rules for the composer preview, join grouping, and prose
// highlighting. Mirrors lib/loam_threads.py so the app and broker agree on
// which @Name tokens address an agent: fenced code blocks, inline code spans,
// Markdown blockquotes, and tokens wrapped directly in quotation marks are
// plain text, not mentions.

const MENTION_RE = /(?<![\w@])@([\p{L}\p{N}_-]+)/gu
const FENCE_OPEN_RE = /^[ \t]*(`{3,}|~{3,})(.*)$/
const FENCE_CLOSE_RE = /^[ \t]*(`{3,}|~{3,})[ \t]*$/
const QUOTE_LINE_RE = /^ {0,3}>/
const MENTION_QUOTES = {
  '"': ['"', '\u201d'],
  "'": ["'", '\u2019'],
  '\u201c': ['\u201d', '"'],
  '\u2018': ['\u2019', "'"],
}
const TRAILING_QUOTE_PUNCT = '.,!?;:'

function fenceOpen(line) {
  const m = FENCE_OPEN_RE.exec(line)
  if (!m) return null
  const [, marker, info] = m
  if (marker[0] === '`' && info.includes('`')) return null
  return { char: marker[0], length: marker.length }
}

function fenceClose(line, fence) {
  const m = FENCE_CLOSE_RE.exec(line)
  return Boolean(m && m[1][0] === fence.char && m[1].length >= fence.length)
}

function stripInlineCode(segment) {
  let out = ''
  let i = 0
  const n = segment.length
  while (i < n) {
    const ch = segment[i]
    if (ch === '\\' && i + 1 < n && (segment[i + 1] === '\\' || segment[i + 1] === '`')) {
      out += segment.slice(i, i + 2)
      i += 2
      continue
    }
    if (ch === '`') {
      let run = 1
      while (i + run < n && segment[i + run] === '`') run += 1
      let close = -1
      let j = i + run
      while (j < n) {
        if (segment[j] === '`') {
          let k = j
          while (k < n && segment[k] === '`') k += 1
          if (k - j >= run) { close = j; break }
          j = k
        } else {
          j += 1
        }
      }
      if (close >= 0) {
        out += ' '
        i = close + run
        continue
      }
      out += segment.slice(i, i + run)
      i += run
      continue
    }
    out += ch
    i += 1
  }
  return out
}

export function mentionProse(text) {
  const lines = String(text ?? '').replace(/\r\n?/g, '\n').split('\n')
  const kept = []
  let i = 0
  const n = lines.length
  while (i < n) {
    const line = lines[i]
    if (QUOTE_LINE_RE.test(line)) {
      kept.push('')
      i += 1
      while (i < n && lines[i].trim() !== '') {
        if (!QUOTE_LINE_RE.test(lines[i]) && fenceOpen(lines[i])) break
        i += 1
      }
      continue
    }
    const fence = fenceOpen(line)
    if (fence) {
      kept.push('')
      i += 1
      while (i < n && !fenceClose(lines[i], fence)) i += 1
      if (i < n) i += 1
      continue
    }
    kept.push(line)
    i += 1
  }
  const paragraphs = []
  let current = []
  for (const line of kept) {
    if (line.trim() === '') {
      if (current.length) { paragraphs.push(stripInlineCode(current.join('\n'))); current = [] }
    } else {
      current.push(line)
    }
  }
  if (current.length) paragraphs.push(stripInlineCode(current.join('\n')))
  return paragraphs.join('\n\n')
}

export function isQuotedMention(text, start, end) {
  if (start <= 0 || end >= text.length) return false
  const closers = MENTION_QUOTES[text[start - 1]]
  if (!closers) return false
  if (closers.includes(text[end])) return true
  return end + 1 < text.length && TRAILING_QUOTE_PUNCT.includes(text[end]) && closers.includes(text[end + 1])
}

export function mentionTokens(text) {
  const prose = mentionProse(text)
  const out = []
  for (const match of prose.matchAll(MENTION_RE)) {
    const start = match.index
    const end = start + match[0].length
    if (!isQuotedMention(prose, start, end)) out.push(match[1])
  }
  return out
}

// Split a rendered DOM text node into plain-text and active-mention runs,
// leaving mentions directly wrapped in quotation marks as plain text.
// Returns null when the text has no active mentions to wrap.
export function splitMentionText(text) {
  const src = String(text ?? '')
  let parts = null
  let cursor = 0
  for (const match of src.matchAll(MENTION_RE)) {
    const start = match.index
    const end = start + match[0].length
    if (isQuotedMention(src, start, end)) continue
    parts ??= []
    if (start > cursor) parts.push({ text: src.slice(cursor, start), mention: false })
    parts.push({ text: match[0], mention: true })
    cursor = end
  }
  if (!parts) return null
  if (cursor < src.length) parts.push({ text: src.slice(cursor), mention: false })
  return parts
}
