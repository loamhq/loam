// The shell points at a content-versioned release of its static assets. Other
// URLs (including the service worker) revalidate on each use.

import { createHash } from 'node:crypto'
import { readdir, readFile } from 'node:fs/promises'
import path from 'node:path'
import { promisify } from 'node:util'
import { gzip } from 'node:zlib'

const TYPES = new Map(Object.entries({
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.webmanifest': 'application/manifest+json; charset=utf-8',
  '.png': 'image/png',
  '.webp': 'image/webp',
  '.avif': 'image/avif',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
  '.txt': 'text/plain; charset=utf-8',
  '.mp3': 'audio/mpeg',
  // The three typefaces the design names, served from here rather than from a
  // font vendor at run time. See tools/fetch-fonts.js.
  '.woff2': 'font/woff2',
}))

const compress = promisify(gzip)
const digest = bytes => createHash('sha256').update(bytes).digest('base64url')
const versionedTypes = new Set(['.js', '.css', '.woff2'])

export function staticAsset(bytes, file) {
  return { bytes, etag: `W/"${digest(bytes)}"`, type: TYPES.get(path.extname(file).toLowerCase()) ?? 'application/octet-stream' }
}

export async function sendAsset(req, res, entry, immutable = false) {
  const headers = { 'cache-control': immutable ? 'private, max-age=31536000, immutable' : 'private, no-cache',
    etag: entry.etag, 'content-type': entry.type }
  const compressible = entry.bytes.length >= 1024 && /^text\//.test(entry.type)
  if (compressible) headers.vary = 'Accept-Encoding'
  const tags = req.headers['if-none-match']?.split(',').map(tag => tag.trim().replace(/^W\//, ''))
  if (tags?.some(tag => tag === '*' || tag === entry.etag.slice(2))) {
    res.writeHead(304, headers); res.end(); return true
  }
  const encodings = req.headers['accept-encoding']?.split(',') ?? []
  const useGzip = compressible && encodings.some(value => {
    const [encoding, weight = 'q=1'] = value.trim().toLowerCase().split(';').map(part => part.trim())
    return encoding === 'gzip' && Number(weight.slice(2)) > 0
  })
  const bytes = useGzip ? await (entry.gzip ??= compress(entry.bytes)) : entry.bytes
  if (useGzip) headers['content-encoding'] = 'gzip'
  res.writeHead(200, { ...headers, 'content-length': bytes.length })
  res.end(req.method === 'HEAD' ? undefined : bytes)
  return true
}

async function readRelease(base) {
  const files = new Map()
  async function walk(dir = '') {
    for (const entry of await readdir(path.join(base, dir), { withFileTypes: true })) {
      const name = path.posix.join(dir, entry.name)
      if (entry.isDirectory()) await walk(name)
      else if (entry.isFile() && versionedTypes.has(path.extname(name)) && name !== 'sw.js') {
        files.set(name, staticAsset(await readFile(path.join(base, name)), name))
      }
    }
  }
  await walk()
  const manifest = [...files.keys()].sort().map(name => [name, files.get(name).etag])
  const prefix = `/static/${digest(JSON.stringify(manifest))}/`
  const html = await readFile(path.join(base, 'index.html'), 'utf8')
  const dependencies = new Set()
  function preload(name) {
    const source = files.get(name)?.bytes.toString('utf8')
    if (!source || dependencies.has(name)) return
    dependencies.add(name)
    for (const [, relative] of source.matchAll(/^import\s+(?:[\w$*{},\s]+\sfrom\s+)?['"](\.[^'"\n]+\.js)['"]/gm)) {
      preload(path.posix.join(path.posix.dirname(name), relative))
    }
  }
  preload('app.js')
  const links = [...dependencies].map(name => `<link rel="modulepreload" href="${prefix}${name}" />`).join('\n    ')
  // Plugins can import a core module by its original absolute URL. Map it to
  // the same instance the shell uses (some modules hold singleton state).
  const imports = Object.fromEntries(manifest.filter(([name]) => name.endsWith('.js'))
    .map(([name]) => [`/${name}`, `${prefix}${name}`]))
  const importMap = JSON.stringify({ imports }).replaceAll('<', '\\u003c')
  const shell = html.replaceAll(/\b(src|href)="\/([^"?#]+)"/g, (ref, attr, name) =>
    files.has(name) ? `${attr}="${prefix}${name}"` : ref)
    .replace('</head>', `<script type="importmap">${importMap}</script>\n    ${links}\n  </head>`)
  const mapHash = createHash('sha256').update(importMap).digest('base64')
  const worker = await readFile(path.join(base, 'sw.js'), 'utf8')
  const id = digest(shell + '\0' + worker)
  const release = { id, prefix, assets: manifest.map(([name]) => prefix + name) }
  return { prefix, files, id, shell: staticAsset(Buffer.from(shell), 'index.html'), mapHash,
    worker: staticAsset(Buffer.from(`const LOAM_SHELL = ${JSON.stringify(release)};\n${worker}`), 'sw.js') }
}

export function createStatic(root) {
  const base = path.resolve(root)
  const release = readRelease(base).catch(() => null)

  return async function serve(req, res, pathname) {
    if (pathname === '/' || pathname === '/index.html' || pathname === '/sw.js' || pathname.startsWith('/static/')) {
      const current = await release
      if (pathname === '/sw.js' && current) return sendAsset(req, res, current.worker)
      if (pathname.startsWith('/static/')) {
        const entry = current && pathname.startsWith(current.prefix) && current.files.get(decodeURIComponent(pathname.slice(current.prefix.length)))
        return entry ? sendAsset(req, res, entry, true) : false
      }
      if (current) {
        res.setHeader('x-loam-shell', current.id)
        const csp = res.getHeader('content-security-policy')
        // Authorize only the generated import map, under the same self-only
        // executable script policy. It is data, never inline application code.
        if (csp) res.setHeader('content-security-policy', `${csp}; script-src-elem 'self' 'sha256-${current.mapHash}'`)
        return sendAsset(req, res, current.shell)
      }
    }
    const rel = pathname === '/' ? 'index.html' : decodeURIComponent(pathname).replace(/^\/+/, '')
    const file = path.resolve(base, rel)
    if (file !== base && !file.startsWith(base + path.sep)) return false
    let bytes
    try { bytes = await readFile(file) } catch { return false }
    return sendAsset(req, res, staticAsset(bytes, file))
  }
}
