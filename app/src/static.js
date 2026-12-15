// The shell points at a content-versioned release of its static assets. Other
// URLs revalidate on each use, except for the manifest's icon aliases.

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
const cspHash = text => `'sha256-${createHash('sha256').update(text).digest('base64')}'`
const versionedTypes = new Set(['.js', '.css', '.woff2'])
const bootScripts = ['appearance-state.js', 'sun.js', 'size-local.js', 'theme-fonts.js', 'theme-boot.js']

// WebAPK hashes manifest icons without cookies. Dot-free aliases let an
// operator exempt only these six PNGs from the login with exact edge rules.
const pwaIcons = new Map([
  ['/pwa-icon/192', 'icon-192.png'],
  ['/pwa-icon/512', 'icon-512.png'],
  ['/pwa-icon/1024', 'icon-1024.png'],
  ['/pwa-icon/maskable-192', 'icon-maskable-192.png'],
  ['/pwa-icon/maskable-512', 'icon-maskable-512.png'],
  ['/pwa-icon/maskable-1024', 'icon-maskable-1024.png'],
])

export function staticAsset(bytes, file) {
  return { bytes, etag: `W/"${digest(bytes)}"`, type: TYPES.get(path.extname(file).toLowerCase()) ?? 'application/octet-stream' }
}

export async function sendAsset(req, res, entry, cacheControl = 'private, no-cache') {
  const headers = { 'cache-control': cacheControl, etag: entry.etag, 'content-type': entry.type }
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
  const assets = new Set(dependencies)
  function cacheStyle(name) {
    if (!files.has(name) || assets.has(name)) return
    assets.add(name)
    if (!name.endsWith('.css')) return
    for (const [, ref] of files.get(name).bytes.toString('utf8').matchAll(/url\(['"]?([^'"()]+)['"]?\)/g)) {
      cacheStyle(ref.startsWith('/') ? ref.slice(1) : path.posix.join(path.posix.dirname(name), ref))
    }
  }
  for (const [, name] of html.matchAll(/href="\/([^"?#]+\.(?:css|woff2))"/g)) cacheStyle(name)
  assets.add('threads-fixture.js')
  // Plugins can import a core module by its original absolute URL. Map it to
  // the same instance the shell uses (some modules hold singleton state).
  const imports = Object.fromEntries(manifest.filter(([name]) => name.endsWith('.js'))
    .map(([name]) => [`/${name}`, `${prefix}${name}`]))
  const importMap = JSON.stringify({ imports }).replaceAll('<', '\\u003c')
  const shell = html.replaceAll(/\b(src|href)="\/([^"?#]+)"/g, (ref, attr, name) =>
    files.has(name) ? `${attr}="${prefix}${name}"` : ref)
    .replace('</head>', `<script type="importmap">${importMap}</script>\n    ${links}\n  </head>`)
  const worker = await readFile(path.join(base, 'sw.js'), 'utf8')
  const id = digest(shell + '\0' + worker)
  const release = { id, prefix, assets: [...assets].filter(name => files.has(name)).map(name => prefix + name) }
  return { prefix, files, id, shell: staticAsset(Buffer.from(shell), 'index.html'), scriptHashes: [cspHash(importMap)],
    worker: staticAsset(Buffer.from(`const LOAM_SHELL = ${JSON.stringify(release)};\n${worker}`), 'sw.js') }
}

function localShell(release, { script, css }) {
  const { files, prefix } = release
  const source = name => files.get(name).bytes.toString('utf8')
  const boot = [script, ...bootScripts.slice(1).map(source)].join('\n;\n')
  const launch = source('chat-launch.js')
  const critical = ['tokens.css', 'chat-launch.css'].map(source).join('\n')
  // Installed styles are data in an HTML raw-text element. Escape anything
  // that could close that element, and hash the text the HTML parser will see.
  const theme = css.toString('utf8').replace(/\r\n?/g, '\n').replace(/<(?=\/style)/gi, '\\3c ')
  const shell = release.shell.bytes.toString('utf8')
    .replace(/<script src="[^"]+"><\/script>/g, tag => {
      if (tag.includes('/appearance-state.js"')) return `<script>${boot}</script>`
      if (bootScripts.slice(1).some(name => tag.endsWith(`/${name}"></script>`))) return ''
      return tag
    })
    .replace(/<link rel="(stylesheet|modulepreload|preload)"/g, '<link data-loam-rel="$1"')
    .replace('<link data-loam-rel="stylesheet" href="/themes.css" />', () => `<style id="loam-boot-theme">${theme}</style>`)
    .replace(`<script type="module" src="${prefix}app.js"></script>`, () =>
      `<div hidden data-loam-app="${prefix}app.js"></div>\n    <script>${launch}</script>`)
    .replace('</head>', () => `<style>${critical}</style>\n  </head>`)
  return { asset: staticAsset(Buffer.from(shell), 'index.html'), scriptHashes: [...release.scriptHashes, cspHash(boot), cspHash(launch)],
    styleHashes: [cspHash(theme), cspHash(critical)] }
}

export function createStatic(root) {
  const base = path.resolve(root)
  const release = readRelease(base).catch(() => null)

  return async function serve(req, res, pathname, launchAppearance) {
    if (pathname === '/' || pathname === '/index.html' || pathname === '/sw.js' || pathname.startsWith('/static/')) {
      const current = await release
      if (pathname === '/sw.js' && current) return sendAsset(req, res, current.worker)
      if (pathname.startsWith('/static/')) {
        const entry = current && pathname.startsWith(current.prefix) && current.files.get(decodeURIComponent(pathname.slice(current.prefix.length)))
        return entry ? sendAsset(req, res, entry, 'private, max-age=31536000, immutable') : false
      }
      if (current) {
        res.setHeader('x-loam-shell', current.id)
        const launch = launchAppearance && localShell(current, launchAppearance)
        // Start the cold landing's first broker read while Chromium still
        // has the module graph to load. The app's same-origin GET consumes it.
        if (!launch && req.url === '/') res.setHeader('link', '</api/threads?archived=1>; rel=preload; as=fetch; crossorigin=anonymous')
        const csp = res.getHeader('content-security-policy')
        if (csp) res.setHeader('content-security-policy', `${csp}; script-src-elem 'self' ${(launch?.scriptHashes ?? current.scriptHashes).join(' ')}` +
          (launch ? `; style-src 'self' ${launch.styleHashes.join(' ')}` : ''))
        return sendAsset(req, res, launch?.asset ?? current.shell)
      }
    }
    const icon = pwaIcons.get(pathname)
    const rel = icon ?? (pathname === '/' ? 'index.html' : decodeURIComponent(pathname).replace(/^\/+/, ''))
    const file = path.resolve(base, rel)
    if (file !== base && !file.startsWith(base + path.sep)) return false
    let bytes
    try { bytes = await readFile(file) } catch { return false }
    return sendAsset(req, res, staticAsset(bytes, file), icon ? 'private, max-age=604800' : undefined)
  }
}
