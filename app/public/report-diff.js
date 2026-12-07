// Plain-words parser and formatter for unified git diffs shown on the
// offer-to-Loam card (`report-card.js`). Nothing here alters the underlying
// patch: Copy still hands out the exact raw diff byte-for-byte.

export const COLLAPSED_FILE_LIMIT = 5

const DECODER = typeof TextDecoder === 'function' ? new TextDecoder('utf-8') : null

function unquoteGitPath(raw) {
  const s = String(raw ?? '').trim()
  if (!(s.startsWith('"') && s.endsWith('"') && s.length >= 2)) return s
  const inner = s.slice(1, -1)
  const bytes = []
  for (let i = 0; i < inner.length; i++) {
    const ch = inner[i]
    if (ch !== '\\' || i + 1 >= inner.length) {
      const cp = inner.codePointAt(i)
      if (cp > 0xffff) i++
      const encoded = encodeUtf8(String.fromCodePoint(cp))
      for (const byte of encoded) bytes.push(byte)
      continue
    }
    const next = inner[++i]
    if (next >= '0' && next <= '7') {
      let oct = next
      if (i + 1 < inner.length && inner[i + 1] >= '0' && inner[i + 1] <= '7') oct += inner[++i]
      if (i + 1 < inner.length && inner[i + 1] >= '0' && inner[i + 1] <= '7') oct += inner[++i]
      bytes.push(parseInt(oct, 8) & 0xff)
    } else {
      const map = { a: 7, b: 8, f: 12, n: 10, r: 13, t: 9, v: 11, '\\': 92, '"': 34 }
      bytes.push(map[next] ?? next.charCodeAt(0))
    }
  }
  const u8 = new Uint8Array(bytes)
  if (DECODER) return DECODER.decode(u8)
  return String.fromCharCode(...u8)
}

function encodeUtf8(str) {
  if (typeof TextEncoder === 'function') return new TextEncoder().encode(str)
  const out = []
  for (let i = 0; i < str.length; i++) out.push(str.charCodeAt(i) & 0xff)
  return out
}

function stripDiffPrefix(raw, prefix) {
  const p = unquoteGitPath(raw)
  if (p === '/dev/null') return '/dev/null'
  return p.startsWith(prefix) ? p.slice(prefix.length) : p
}

function parseDiffGitLine(line) {
  const rest = line.slice('diff --git '.length)
  // Quoted form: "a/..." "b/..." or mixed quoted/unquoted
  const tokens = []
  let i = 0
  while (i < rest.length && tokens.length < 2) {
    while (i < rest.length && rest[i] === ' ') i++
    if (i >= rest.length) break
    if (rest[i] === '"') {
      let j = i + 1
      while (j < rest.length) {
        if (rest[j] === '\\' && j + 1 < rest.length) { j += 2; continue }
        if (rest[j] === '"') { j++; break }
        j++
      }
      tokens.push(rest.slice(i, j))
      i = j
    } else {
      // Unquoted: if first token starts with a/, look for ' b/' or ' "b/' boundary
      if (tokens.length === 0 && rest.startsWith('a/', i)) {
        // Try exact half-split first (identical path with spaces: `a/foo bar b/foo bar`)
        const rem = rest.slice(i)
        const mid = Math.floor(rem.length / 2)
        if (rem.length % 2 === 1 && rem[mid] === ' ' && rem.slice(mid + 1).startsWith('b/') && rem.slice(2, mid) === rem.slice(mid + 3)) {
          tokens.push(rem.slice(0, mid), rem.slice(mid + 1))
          break
        }
        const splitIdx = rem.indexOf(' b/')
        const qSplitIdx = rem.indexOf(' "b/')
        const cut = splitIdx >= 0 && (qSplitIdx < 0 || splitIdx < qSplitIdx) ? splitIdx : qSplitIdx
        if (cut >= 0) {
          tokens.push(rem.slice(0, cut))
          i += cut + 1
          continue
        }
      }
      tokens.push(rest.slice(i))
      break
    }
  }
  const oldPath = tokens[0] ? stripDiffPrefix(tokens[0], 'a/') : ''
  const newPath = tokens[1] ? stripDiffPrefix(tokens[1], 'b/') : oldPath
  return { oldPath, newPath }
}

function newFileEntry(oldPath = '', newPath = '') {
  return {
    oldPath,
    newPath,
    path: newPath || oldPath,
    isNew: false,
    isDeleted: false,
    isRenamed: false,
    isCopied: false,
    isBinary: false,
    oldMode: '',
    newMode: '',
    added: 0,
    removed: 0,
    hunks: [],
  }
}

function finalizeFile(file) {
  file.path = file.isDeleted
    ? (file.oldPath || file.newPath)
    : (file.newPath || file.oldPath)
  return file
}

export function parseUnifiedDiff(diffText) {
  const raw = String(diffText ?? '').replace(/\r\n/g, '\n')
  if (!raw.trim()) return []
  const trimmed = raw.endsWith('\n') ? raw.slice(0, -1) : raw
  const lines = trimmed.split('\n')

  const files = []
  let cur = null
  let curHunk = null
  let inBinaryPatch = false

  for (const line of lines) {
    if (line.startsWith('diff --git ')) {
      if (cur) files.push(finalizeFile(cur))
      const { oldPath, newPath } = parseDiffGitLine(line)
      cur = newFileEntry(oldPath, newPath)
      curHunk = null
      inBinaryPatch = false
      continue
    }

    if (inBinaryPatch) continue

    // Fallback for plain unified diffs without `diff --git` headers
    if (!cur) {
      if (line.startsWith('--- ')) {
        const p = stripDiffPrefix(line.slice(4).split('\t')[0], 'a/')
        cur = newFileEntry(p === '/dev/null' ? '' : p, '')
        if (p === '/dev/null') cur.isNew = true
        curHunk = null
        continue
      }
      if (line.startsWith('@@ ')) {
        cur = newFileEntry('', '')
        curHunk = { lines: [] }
        cur.hunks.push(curHunk)
        continue
      }
      continue
    }

    if (line.startsWith('@@ ')) {
      curHunk = { lines: [] }
      cur.hunks.push(curHunk)
      continue
    }

    if (curHunk) {
      if (line.startsWith('+')) {
        curHunk.lines.push({ kind: 'add', text: line.slice(1) })
        cur.added += 1
      } else if (line.startsWith('-')) {
        curHunk.lines.push({ kind: 'del', text: line.slice(1) })
        cur.removed += 1
      } else if (line.startsWith(' ')) {
        curHunk.lines.push({ kind: 'ctx', text: line.slice(1) })
      } else if (line === '') {
        curHunk.lines.push({ kind: 'ctx', text: '' })
      } else if (line.startsWith('\\ ')) {
        curHunk.lines.push({ kind: 'note', text: 'No trailing newline' })
      }
      continue
    }

    // Header metadata lines before the first hunk
    if (line.startsWith('new file mode ')) {
      cur.isNew = true
      cur.newMode = line.slice('new file mode '.length).trim()
    } else if (line.startsWith('deleted file mode ')) {
      cur.isDeleted = true
      cur.oldMode = line.slice('deleted file mode '.length).trim()
    } else if (line.startsWith('old mode ')) {
      cur.oldMode = line.slice('old mode '.length).trim()
    } else if (line.startsWith('new mode ')) {
      cur.newMode = line.slice('new mode '.length).trim()
    } else if (line.startsWith('rename from ')) {
      cur.isRenamed = true
      cur.oldPath = unquoteGitPath(line.slice('rename from '.length))
    } else if (line.startsWith('rename to ')) {
      cur.isRenamed = true
      cur.newPath = unquoteGitPath(line.slice('rename to '.length))
    } else if (line.startsWith('copy from ')) {
      cur.isCopied = true
      cur.oldPath = unquoteGitPath(line.slice('copy from '.length))
    } else if (line.startsWith('copy to ')) {
      cur.isCopied = true
      cur.newPath = unquoteGitPath(line.slice('copy to '.length))
    } else if (line.startsWith('--- ')) {
      const p = stripDiffPrefix(line.slice(4).split('\t')[0], 'a/')
      if (p === '/dev/null') cur.isNew = true
      else if (p && !cur.oldPath) cur.oldPath = p
    } else if (line.startsWith('+++ ')) {
      const p = stripDiffPrefix(line.slice(4).split('\t')[0], 'b/')
      if (p === '/dev/null') cur.isDeleted = true
      else if (p && !cur.newPath) cur.newPath = p
    } else if (line.startsWith('Binary files ') && line.endsWith(' differ')) {
      cur.isBinary = true
      if (line.startsWith('Binary files /dev/null and ')) cur.isNew = true
      if (line.endsWith(' and /dev/null differ')) cur.isDeleted = true
    } else if (line === 'GIT binary patch') {
      cur.isBinary = true
      inBinaryPatch = true
    }
    // `index ...`, `similarity index ...`, `dissimilarity index ...` carry no
    // extra meaning beyond what the file heading and flags already state.
  }

  if (cur) files.push(finalizeFile(cur))
  return files
}

export function describeModeChange(file) {
  const { oldMode, newMode, isNew, isDeleted } = file || {}
  if (!isNew && !isDeleted && oldMode && newMode && oldMode !== newMode) {
    if (oldMode === '100644' && newMode === '100755') return 'made executable'
    if (oldMode === '100755' && newMode === '100644') return 'no longer executable'
    if (newMode === '120000') return 'changed to symbolic link'
    if (oldMode === '120000') return 'changed from symbolic link'
    return `permissions changed (${oldMode} → ${newMode})`
  }
  return ''
}

export function describeLineCounts(added, removed) {
  const a = Number(added) || 0
  const r = Number(removed) || 0
  if (a > 0 && r > 0) return `${a} added, ${r} removed`
  if (a > 0) return `${a} ${a === 1 ? 'line' : 'lines'} added`
  if (r > 0) return `${r} ${r === 1 ? 'line' : 'lines'} removed`
  return ''
}

export function describeFileChange(file) {
  if (!file) return 'changed'
  const counts = describeLineCounts(file.added, file.removed)
  const modeNote = describeModeChange(file)

  if (file.isBinary) {
    const parts = []
    if (file.isNew) parts.push('new binary file')
    else if (file.isDeleted) parts.push('deleted binary file')
    else if (file.isRenamed && file.oldPath) parts.push(`binary file, renamed from ${file.oldPath}`)
    else if (file.isCopied && file.oldPath) parts.push(`binary file, copied from ${file.oldPath}`)
    else parts.push('binary file changed')
    if (modeNote) parts.push(modeNote)
    return parts.join(', ')
  }

  if (file.isNew) {
    const base = file.newMode === '100755'
      ? 'new executable file'
      : (file.newMode === '120000' ? 'new symbolic link' : 'new file')
    return counts ? `${base}, ${counts}` : base
  }

  if (file.isDeleted) {
    const base = file.oldMode === '120000' ? 'deleted symbolic link' : 'deleted'
    return counts ? `${base}, ${counts}` : base
  }

  const parts = []
  if (file.isRenamed && file.oldPath) parts.push(`renamed from ${file.oldPath}`)
  else if (file.isCopied && file.oldPath) parts.push(`copied from ${file.oldPath}`)
  if (counts) parts.push(counts)
  if (modeNote) parts.push(modeNote)
  return parts.length ? parts.join(', ') : 'changed'
}

export function describeFileHeaderMeta(file) {
  if (!file) return ''
  const parts = []
  if (file.isNew) {
    if (file.isBinary) parts.push('New binary file')
    else if (file.newMode === '100755') parts.push('New executable file')
    else if (file.newMode === '120000') parts.push('New symbolic link')
    else parts.push('New file')
  } else if (file.isDeleted) {
    if (file.isBinary) parts.push('Deleted binary file')
    else if (file.oldMode === '120000') parts.push('Deleted symbolic link')
    else parts.push('Deleted')
  } else {
    if (file.isRenamed && file.oldPath) parts.push(`Renamed from ${file.oldPath}`)
    else if (file.isCopied && file.oldPath) parts.push(`Copied from ${file.oldPath}`)
    if (file.isBinary) parts.push('Binary file')
    const modeNote = describeModeChange(file)
    if (modeNote) parts.push(modeNote[0].toUpperCase() + modeNote.slice(1))
  }
  return parts.join(' · ')
}

export function describeEmptyHunkNote(file) {
  if (!file) return ''
  if (file.isBinary) {
    if (file.isDeleted) return 'Binary file removed.'
    return 'Binary contents are not shown as text.'
  }
  const modeNote = describeModeChange(file)
  if (file.isRenamed || file.isCopied) {
    return 'No text changes.'
  }
  if (modeNote) {
    return 'No text changes.'
  }
  if (file.isNew) return 'Empty file.'
  if (file.isDeleted) return 'Empty file removed.'
  return ''
}

function normalizeHeading(s) {
  return String(s ?? '').trim().replace(/\s+/g, ' ').replace(/[.!?]+$/, '').toLowerCase()
}

export function significantCommits(commits, reportTitle) {
  const list = Array.isArray(commits)
    ? commits.filter((c) => c && (String(c.subject || '').trim() || String(c.sha || '').trim()))
    : []
  if (!list.length) return []
  if (list.length > 1) return list
  const subj = String(list[0].subject || '').trim()
  if (!subj) return []
  if (normalizeHeading(subj) === normalizeHeading(reportTitle)) return []
  return list
}

export function splitSignoffLine(signoffLine) {
  const line = String(signoffLine ?? '')
  const m = /^(.*?\s)(<[^<>\s]+)(@[^<>\s]+>)$/.exec(line)
  if (!m) return { prefix: line, local: '', domainParts: [] }
  const [, prefix, local, domain] = m
  if (domain.length <= 30) {
    return { prefix, local, domainParts: [domain] }
  }
  // Break overly long domains at dot boundaries while keeping the final `.tld>` intact.
  const segs = domain.split('.')
  if (segs.length <= 2) return { prefix, local, domainParts: [domain] }
  const tail = `.${segs[segs.length - 2]}.${segs[segs.length - 1]}`
  const head = [segs[0], ...segs.slice(1, -2).map((s) => `.${s}`), tail]
  return { prefix, local, domainParts: head }
}
