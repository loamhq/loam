// Real-Chromium end-to-end browser verification for the Shared-with-me viewer:
// - Hosted whole-file Comments panel on Shared-with-me HTML/PDF/non-Markdown files
//   (desktop main panel, desktop split side panel, and phone 390x844; light & dark)
// - Posting, replying, resolving, reopening comments against the REAL Sharing &
//   Comments servers (`share.remote` v1 -> Share Door -> `share.collaboration` v1)
// - View-only Shared-with-me files stay cleanly read-only in Comments
// - Direct URL loads (`/files/@sharing/with-me/...`) before list hydration
// - Top bar geometry: zero Back button overlap (bounding-box asserted), no stray
//   underline on Download, clean phone header with no tab bar, Back returns to Shared
// - Side panel chrome (`sideChrome`): title, location, Comments, Download, panel
//   actions, and Close (`×`) across ready, loading (`Opening…`), and error states
//   (for both `sharing.withme` and `comments.editor`)
// - Core regression check: regular vault HTML and Markdown files in main & side panel
//
// Run:
//   LOAM_PLAYWRIGHT=<path>/playwright-core/index.mjs \
//   LOAM_CHROME=/usr/bin/chromium-headless-shell \
//   WITHME_SHOTS=<optional-out-dir> node tests/test_sharing_withme_browser.mjs

import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdir, readFile, readdir } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const SHOT_DIR = process.env.WITHME_SHOTS || ''
const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const { oneProductFixture } = await import('../app/test/one-product-fixture.mjs')
const { filesHost } = await import('../app/test/files-host.js')

if (SHOT_DIR) await mkdir(SHOT_DIR, { recursive: true })

// Spawn a real Python backend running Sharing + Comments + Share Door + WithMe
// with synthetic personas/files only.
const pyHarness = `
import http.client, json, os, socket, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
import importlib.util

ROOT = Path(${JSON.stringify(ROOT)})
SHARING = ROOT / "plugins" / "sharing"
COMMENTS = ROOT / "plugins" / "comments"
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(SHARING / "server"))
sys.path.insert(0, str(COMMENTS / "server"))

tmp = Path(tempfile.mkdtemp(prefix="loam-withme-pw-"))
vault = tmp / "vault"
(vault / "Notes").mkdir(parents=True)
cfg_file = tmp / "loam.toml"
cfg_file.write_text(f"""[paths]
home = {json.dumps(str(tmp))}
root = {json.dumps(str(ROOT))}
vault = {json.dumps(str(vault))}
""", encoding="utf-8")
os.environ["LOAM_CONFIG"] = str(cfg_file)
os.environ["LOAM_OFFLINE"] = "1"
os.environ["LOAM_FILES_EVENTS"] = str(tmp / "events.jsonl")

import loam_files as lf
from comments import appear as c_appear, store as c_store
from comments.remote import RemoteClient
from comments.service import Service as CommentService
from sharing import links as s_links, store as s_store
from sharing.collab import CollabClient
from sharing.door import Door
from sharing.tracker import FileTracker
from sharing.withme import WithMe

def load_mod(n, p):
    sp = importlib.util.spec_from_file_location(n, p)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m

c_main = load_mod("c_main", COMMENTS / "server" / "main.py")
s_main = load_mod("s_main", SHARING / "server" / "main.py")

def fport():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

lf.cfg.VAULT = vault
lf.cfg.roster = lambda: ["ada"]
lf.cfg.agent_card = lambda aid: {"id": aid, "name": aid.title()}

HTML_DOC = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Loam becomes yours</title>
<style>
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 48px 28px; box-sizing: border-box;
    background: #f4f0e8; color: #1c1b19; font-family: Georgia, serif; text-align: center; }
  .hero { max-width: 520px; }
  .dot { width: 42px; height: 42px; border-radius: 50%; margin: 0 auto 24px;
    background: linear-gradient(180deg, #b88b5a 0%, #6b4e34 55%, #2d2620 100%); }
  h1 { margin: 0 0 16px; font-size: clamp(36px, 7vw, 56px); line-height: 1.05; letter-spacing: -.02em; }
  p { margin: 0; font-family: system-ui, sans-serif; font-size: 16px; line-height: 1.6; color: #5b554e; }
</style></head><body>
  <main class="hero">
    <div class="dot" aria-hidden="true"></div>
    <h1>Loam becomes yours.</h1>
    <p>Eight months in one person’s workspace, from the first conversation to the shape it takes once it’s worn in.</p>
  </main>
</body></html>
""".encode("utf-8")

VIEW_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Read-only preview</title>
<style>body{margin:0;padding:40px;font-family:system-ui,sans-serif;background:#f4f0e8;color:#1c1b19}</style>
</head><body><h1>Read-only shared page</h1><p>Comments on this link are read-only.</p></body></html>
""".encode("utf-8")

def make_pdf(text="Design Brief"):
    stream = f"BT /F1 18 Tf 54 720 Td ({text}) Tj ET\\n".encode("ascii")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\\nstream\\n" + stream + b"endstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\\n")
    offs = [0]
    for i, obj in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\\n".encode("ascii") + obj + b"\\nendobj\\n"
    xref = len(out)
    out += f"xref\\n0 {len(objs) + 1}\\n0000000000 65535 f \\n".encode("ascii")
    for off in offs[1:]:
        out += f"{off:010d} 00000 n \\n".encode("ascii")
    out += f"trailer\\n<< /Size {len(objs) + 1} /Root 1 0 R >>\\nstartxref\\n{xref}\\n%%EOF\\n".encode("ascii")
    return bytes(out)

(vault / "Notes" / "Loam becomes yours.html").write_bytes(HTML_DOC)
(vault / "Notes" / "Design Brief.pdf").write_bytes(make_pdf("Shared Design Brief"))
(vault / "Notes" / "Readonly.html").write_bytes(VIEW_HTML)
(vault / "Notes" / "Shared Notes.md").write_text("# Shared Notes\\n\\nCollaborative shared markdown.\\n", encoding="utf-8")

b_port, c_port, s_port = fport(), fport(), fport()
tok_file = tmp / "tok"
tok_file.write_text("t\\n")

class BH(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, obj):
        raw = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n)) if n else {}
    def _do(self, m):
        u = urlparse(self.path); q = {k: v[-1] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/v1/owner": return self._send(200, {"id": "sam", "name": "Sam"})
            if u.path == "/v1/agents": return self._send(200, {"agents": [{"id": "ada", "name": "Ada"}]})
            if u.path == "/v1/plugin-services":
                svcs = []
                if q.get("interface") in (None, "share.collaboration"):
                    svcs.append({"plugin": "comments", "interface": "share.collaboration", "version": 1, "url": f"http://127.0.0.1:{c_port}/collab"})
                if q.get("interface") in (None, "share.remote"):
                    svcs.append({"plugin": "sharing", "interface": "share.remote", "version": 1, "url": f"http://127.0.0.1:{s_port}/remote"})
                return self._send(200, {"services": svcs})
            if u.path == "/v1/files/events": return self._send(200, lf.file_events(since=q.get("since")))
            if u.path == "/v1/files/stat": return self._send(200, lf.stat_resource(q["root"], q.get("path", "")))
            if u.path == "/v1/files/list": return self._send(200, lf.listing(q["root"], q.get("path", "")))
            if u.path == "/v1/files/read": return self._send(200, lf.read_text(q["root"], q["path"]))
            if u.path == "/v1/files/fingerprint": return self._send(200, lf.fingerprint(q["root"], q["path"]))
            if u.path == "/v1/files/locate": return self._send(200, lf.locate(q["root"], dev=q.get("dev"), ino=q.get("ino"), sha256=q.get("sha256"), size=q.get("size"), doc_id=q.get("doc_id")))
            if u.path == "/v1/files/download":
                fd, sz, row = lf.download(q["root"], q["path"])
                with os.fdopen(fd, "rb") as fh: data = fh.read()
                self.send_response(200); self.send_header("Content-Type", row.get("media_type") or "application/octet-stream"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data); return
            if u.path == "/v1/files/folder" and m == "POST": return self._send(201, lf.create_folder(self._body()))
            if u.path == "/v1/files/file" and m == "POST": return self._send(201, lf.create_file(self._body()))
            if u.path == "/v1/files/text" and m == "PUT": return self._send(200, lf.save_text(self._body()))
            return self._send(404, {"error": u.path})
        except lf.FilesError as exc:
            return self._send(exc.status, {"error": exc.message, **exc.extra})
    def do_GET(self): self._do("GET")
    def do_POST(self): self._do("POST")
    def do_PUT(self): self._do("PUT")

b_srv = ThreadingHTTPServer(("127.0.0.1", b_port), BH); b_srv.daemon_threads = True
threading.Thread(target=b_srv.serve_forever, daemon=True).start()

c_priv, s_priv = tmp / "c_priv", tmp / "s_priv"
c_st = c_store.BrokerStore(f"http://127.0.0.1:{b_port}", str(tok_file), data_dir="System/Loam/data/comments", private_dir=c_priv)
c_svc = CommentService(c_st)
c_srv = c_main.serve(c_svc, c_port, plugin_dir=COMMENTS, appear_store=c_appear.AppearStore(c_priv), remote=RemoteClient(c_st), reach=lambda: "everywhere")
threading.Thread(target=c_srv.serve_forever, daemon=True).start()

s_st = s_store.BrokerStore(f"http://127.0.0.1:{b_port}", str(tok_file))
s_tr = FileTracker(s_st, s_priv)
s_ln = s_links.Links(s_priv)
s_co = CollabClient(s_st)
s_dr = Door(s_st, s_tr, s_ln, s_co, SHARING, reach=lambda: "everywhere", owner_name=lambda: "Sam", sleep=lambda _: None)
s_wm = WithMe(s_priv, own_tokens=lambda: {l["token"] for l in s_ln.all()}, door=s_dr, owner=s_st.owner, agent=s_st.agent)
s_srv = s_main.serve(s_st, s_tr, s_ln, s_co, s_dr, s_wm, s_port, reach=lambda: "everywhere")
threading.Thread(target=s_srv.serve_forever, daemon=True).start()

# Pre-seed an owner comment on Design Brief.pdf and Readonly.html (leave Loam becomes yours.html empty initially)
c_svc.add({"id": "sam", "name": "Sam", "kind": "owner"}, "vault", "Notes/Design Brief.pdf", {"kind": "comment", "text": "Please check page 1 typography."})
c_svc.add({"id": "sam", "name": "Sam", "kind": "owner"}, "vault", "Notes/Readonly.html", {"kind": "comment", "text": "Owner note visible in View mode."})

items = {}
for key, fname, mode, who_name in [
    ("html", "Loam becomes yours.html", "comment", "Robin"),
    ("pdf", "Design Brief.pdf", "comment", "Robin"),
    ("view_html", "Readonly.html", "view", "Robin"),
    ("md", "Shared Notes.md", "comment", "Robin"),
]:
    fid = s_tr.ensure("vault", f"Notes/{fname}")
    _, tok, pw = s_ln.create(fid, mode, who_name, 30, "amber-river-42")
    added = s_wm.add(f"https://sam.loam.test/s/{tok}", pw)
    items[key] = added

print(json.dumps({"s_port": s_port, "c_port": c_port, "items": items}), flush=True)
threading.Event().wait()
`

async function startBackend() {
  const proc = spawn('python3', ['-c', pyHarness], { stdio: ['ignore', 'pipe', 'inherit'] })
  const ready = await new Promise((resolve, reject) => {
    let buf = ''
    proc.stdout.on('data', (chunk) => {
      buf += chunk.toString()
      const nl = buf.indexOf('\n')
      if (nl >= 0) resolve(JSON.parse(buf.slice(0, nl)))
    })
    proc.on('exit', (code) => reject(new Error(`harness exited ${code}`)))
  })
  return { proc, ...ready }
}

async function mountPluginFiles(app, pid, dir) {
  for (const rel of await readdir(dir, { recursive: true })) {
    if (!/^(page|assets)\/.*\.(js|css|svg|woff2)$/.test(rel)) continue
    app.routes[`GET /v1/plugins/${pid}/files/${rel}`] = async (_, res) => {
      const ct = rel.endsWith('.css') ? 'text/css; charset=utf-8'
        : rel.endsWith('.js') ? 'text/javascript; charset=utf-8'
        : rel.endsWith('.svg') ? 'image/svg+xml' : 'font/woff2'
      res.setHeader('content-type', ct)
      res.end(await readFile(path.join(dir, rel)))
    }
  }
}

async function proxyTo(port, route, prefix) {
  const req = route.request()
  const url = new URL(req.url())
  const target = `http://127.0.0.1:${port}${url.pathname.slice(prefix.length)}${url.search}`
  const method = req.method()
  const headers = {}
  const accept = req.headers()['accept']
  if (accept) headers['Accept'] = accept
  const ctype = req.headers()['content-type']
  if (ctype) headers['Content-Type'] = ctype
  const body = ['POST', 'PATCH', 'PUT'].includes(method) ? req.postDataBuffer() : undefined
  const res = await fetch(target, { method, headers, body })
  const buf = Buffer.from(await res.arrayBuffer())
  const outHeaders = {}
  for (const [k, v] of res.headers.entries()) {
    if (['transfer-encoding', 'connection'].includes(k.toLowerCase())) continue
    outHeaders[k] = v
  }
  return route.fulfill({ status: res.status, headers: outHeaders, body: buf })
}

function boxesOverlap(a, b, tol = 1) {
  if (!a || !b) return false
  return a.x < b.x + b.width - tol && a.x + a.width > b.x + tol
    && a.y < b.y + b.height - tol && a.y + a.height > b.y + tol
}

const LOCAL_HTML = `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Local HTML</title>
<style>body{margin:0;padding:32px;font-family:system-ui,sans-serif;background:#f6f3ee;color:#1c1b19}</style></head>
<body><h1>Local vault HTML</h1><p>Regular vault HTML preview.</p></body></html>`

const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

let passed = 0
function ok(label, cond, detail = '') {
  assert.ok(cond, `${label}${detail ? ` (${detail})` : ''}`)
  passed += 1
  console.log(`  PASS  ${label}`)
}

const sharingDir = path.join(ROOT, 'plugins/sharing')
const commentsDir = path.join(ROOT, 'plugins/comments')

try {
  for (const mode of ['light', 'dark']) {
    for (const width of [1440, 390]) {
      console.log(`\n=== Shared-with-me viewer (${width}px, ${mode}) ===`)
      const backend = await startBackend()
      const app = await oneProductFixture()
      const fh = filesHost({
        texts: {
          'vault:Notes/page.html': LOCAL_HTML,
          'vault:Notes/plan.md': '# Local Note\n\nRegular vault Markdown file.\n',
        },
      })
      Object.assign(app.routes, Object.fromEntries(Object.entries(fh.routes).filter(([k]) => k.includes('/files/'))))
      const origDl = app.routes['GET /v1/files/download']
      app.routes['GET /v1/files/download'] = (req, res, url) => {
        if (url.searchParams.get('path') === 'Notes/page.html') {
          res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' })
          return res.end(LOCAL_HTML)
        }
        return origDl(req, res, url)
      }
      app.routes['GET /v1/settings/appearance'] = (_, res) => {
        const look = { mode, theme: 'latte', size: 100 }
        res.writeHead(200, { 'content-type': 'application/json' })
        res.end(JSON.stringify({ phone: look, desktop: look }))
      }
      app.routes['GET /v1/plugins'] = (_, res) => {
        res.writeHead(200, { 'content-type': 'application/json' })
        res.end(JSON.stringify({
          plugins: [
            { id: 'sharing', version: '1.0.0', api: 0, layer: 'shipped', switch: 'plugin', effective: true, on: true, has: { page_main: true } },
            { id: 'comments', version: '1.0.0', api: 0, layer: 'shipped', switch: 'plugin', effective: true, on: true, has: { page_main: true } },
          ],
        }))
      }
      await mountPluginFiles(app, 'sharing', sharingDir)
      await mountPluginFiles(app, 'comments', commentsDir)

      const ctx = await browser.newContext({
        viewport: { width, height: width === 390 ? 844 : 900 },
        colorScheme: mode,
        reducedMotion: 'reduce',
        isMobile: width === 390,
        hasTouch: width === 390,
      })
      const page = await ctx.newPage()
      page.setDefaultTimeout(12000)
      const errors = []
      page.on('pageerror', e => errors.push(e.message))

      let holdWithMeFile = null
      let holdLocalMdDoc = null

      await page.route('**/x/sharing/**', async (route) => {
        const u = new URL(route.request().url())
        if (holdWithMeFile && u.pathname.endsWith('/file')) {
          await holdWithMeFile
        }
        return proxyTo(backend.s_port, route, '/x/sharing')
      })
      await page.route('**/x/comments/**', async (route) => {
        const u = new URL(route.request().url())
        if (holdLocalMdDoc && u.pathname.endsWith('/doc') && u.searchParams.get('path') === 'Notes/plan.md') {
          await holdLocalMdDoc
        }
        // Local vault Notes/page.html & Notes/plan.md are served from mock fixture store,
        // while remote/ & config & appear go straight to the real Python Comments server!
        const p = u.searchParams.get('path') || ''
        if (u.pathname.endsWith('/doc') && u.searchParams.get('root') === 'vault' && (p === 'Notes/page.html' || p === 'Notes/plan.md')) {
          const isMd = p.endsWith('.md')
          return route.fulfill({
            status: 200,
            contentType: 'application/json',
            body: JSON.stringify({
              root: 'vault', path: p, markdown: isMd,
              text: isMd ? '# Local Note\n\nRegular vault Markdown file.\n' : undefined,
              revision: 'r1', notes_revision: 'n1',
              me: { id: 'sam', name: 'Sam', kind: 'owner' },
              can: { comment: true, suggest: isMd, edit: isMd, accept: isMd, resolve_any: true, restore: isMd },
              notes: [], resolved: 0,
            }),
          })
        }
        if (u.pathname.endsWith('/doc/revision') && u.searchParams.get('root') === 'vault' && (p === 'Notes/page.html' || p === 'Notes/plan.md')) {
          return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ revision: 'r1', notes: 'n1' }) })
        }
        return proxyTo(backend.c_port, route, '/x/comments')
      })

      const shot = async (name) => {
        if (!SHOT_DIR) return
        await page.evaluate(async () => {
          await document.fonts.ready
          await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))
        })
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)
        assert.equal(overflow, false, `${name} (${width} ${mode}) has horizontal overflow`)
        await page.screenshot({ path: path.join(SHOT_DIR, `${name}-${width}-${mode}.png`), animations: 'disabled' })
      }

      const htmlItem = backend.items.html
      const pdfItem = backend.items.pdf
      const viewHtmlItem = backend.items.view_html

      try {
        // --- 1. Navigate from Files > Shared into Shared-with-me HTML (Comment access) ---
        await page.goto(`${app.url}/files/@sharing`, { waitUntil: 'domcontentloaded' })
        await page.waitForFunction(() => document.documentElement.dataset.theme === (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'))
        const htmlRow = page.locator('.sh-wm-entry', { hasText: 'Loam becomes yours.html' }).first()
        await htmlRow.waitFor()
        await htmlRow.click()
        await page.locator('.sh-wm-file iframe.fs-iframe').waitFor()
        await page.locator('.sh-wm-head .fs-comments-btn').waitFor()
        await page.waitForTimeout(300)

        // Check zero overlap between Back button and header elements
        const headCheck = await page.evaluate(() => {
          const back = document.querySelector('.fs-custom-view > .panel-history-back')
          const from = document.querySelector('.sh-wm-head .sh-wm-from')
          const acts = document.querySelector('.sh-wm-head .sh-wm-head-acts')
          const dl = document.querySelector('.sh-wm-head a.sh-wm-dl')
          const nav = document.querySelector('.nav')
          return {
            back: back ? back.getBoundingClientRect().toJSON() : null,
            from: from ? from.getBoundingClientRect().toJSON() : null,
            acts: acts ? acts.getBoundingClientRect().toJSON() : null,
            dlDec: dl ? getComputedStyle(dl).textDecorationLine : null,
            navCount: nav ? 1 : 0,
            overflow: document.documentElement.scrollWidth > window.innerWidth,
          }
        })
        ok(`[${width} ${mode}] Zero horizontal overflow`, !headCheck.overflow)
        ok(`[${width} ${mode}] Download link has text-decoration-line: none`, headCheck.dlDec === 'none', String(headCheck.dlDec))
        if (headCheck.back) {
          if (headCheck.from) {
            ok(`[${width} ${mode}] Back button never overlaps "Shared with me" text`,
              !boxesOverlap(headCheck.back, headCheck.from) && headCheck.back.x + headCheck.back.width <= headCheck.from.x,
              `back=${JSON.stringify(headCheck.back)} from=${JSON.stringify(headCheck.from)}`)
          }
          ok(`[${width} ${mode}] Back button never overlaps header actions`,
            !boxesOverlap(headCheck.back, headCheck.acts),
            `back=${JSON.stringify(headCheck.back)} acts=${JSON.stringify(headCheck.acts)}`)
        }
        if (width === 390) {
          ok(`[390 ${mode}] Phone has Back button visible and NO tab bar inside open file`,
            Boolean(headCheck.back) && headCheck.navCount === 0, JSON.stringify(headCheck))
          await shot('phone-html-clean')
        }

        // Open Comments via header button -> posts a real comment -> updates badge to 1!
        const commentsToggle = page.locator('.sh-wm-head .fs-comments-btn')
        await commentsToggle.click()
        if (width === 1440) {
          await page.locator('.sh-wm-file .fs-side-panel.open').waitFor()
        } else {
          await page.locator('.sh-wm-file .fs-panel-sheet-wrap.open').waitFor()
        }
        await page.waitForTimeout(200)
        const composerFocused = await page.evaluate(() => document.activeElement?.classList?.contains('dc-panel-in'))
        ok(`[${width} ${mode}] Opening empty Comments focuses composer`, composerFocused)

        const commentText = 'The opening hero spacing feels calm and readable.'
        await page.locator('.sh-wm-file .dc-panel-in').fill(commentText)
        await page.locator('.sh-wm-file .dc-panel-send').click()
        await page.locator('.sh-wm-file .dc-pcard', { hasText: commentText }).waitFor()
        await page.locator('.sh-wm-head .fs-comments-badge').getByText('1', { exact: true }).waitFor()
        ok(`[${width} ${mode}] Posting real comment via share.remote succeeds and updates badge to 1`, true)

        if (width === 1440) {
          await shot('main-html-comments-open')
        } else {
          await shot('phone-html-comments-sheet')
        }

        // Reply to comment
        await page.locator('.sh-wm-file .dc-panel-replybtn').click()
        await page.locator('.sh-wm-file .dc-pcard .dc-input').fill('Agreed — matches the desktop preview.')
        await page.locator('.sh-wm-file .dc-pcard .dc-send').click()
        await page.locator('.sh-wm-file .dc-rp', { hasText: 'Agreed — matches the desktop preview.' }).waitFor()
        ok(`[${width} ${mode}] Replying to Shared-with-me HTML comment works`, true)

        // Resolve comment -> badge clears -> reopen -> badge returns to 1!
        await page.locator('.sh-wm-file .dc-panel-res').first().click()
        await page.waitForFunction(() => !document.querySelector('.sh-wm-head .fs-comments-badge'))
        await page.locator('.sh-wm-file .dc-panel-tog').getByText('Resolved (1)').waitFor()
        ok(`[${width} ${mode}] Resolving own Shared-with-me comment drops open badge`, true)
        await page.locator('.sh-wm-file .dc-panel-tog').click()
        await page.locator('.sh-wm-file .dc-pcard.resolved button', { hasText: 'Reopen' }).click()
        await page.locator('.sh-wm-head .fs-comments-badge').getByText('1', { exact: true }).waitFor()
        ok(`[${width} ${mode}] Reopening Shared-with-me comment restores badge to 1`, true)

        // Close Comments via ×
        await page.locator('.sh-wm-file .fs-panel-close').first().click()
        await page.waitForTimeout(260)
        if (width === 1440) {
          const closedW = await page.locator('.sh-wm-file .fs-side-panel').evaluate(n => n.getBoundingClientRect().width)
          ok(`[1440 ${mode}] Close (×) closes Comments column`, closedW < 2, `width=${closedW}`)
        } else {
          ok(`[390 ${mode}] Close (×) closes phone Comments sheet`, (await page.locator('.fs-panel-sheet-wrap.open').count()) === 0)
        }

        // Reopen and close via Escape
        await commentsToggle.click()
        await page.waitForTimeout(240)
        await page.keyboard.press('Escape')
        await page.waitForTimeout(260)
        if (width === 1440) {
          const escW = await page.locator('.sh-wm-file .fs-side-panel').evaluate(n => n.getBoundingClientRect().width)
          ok(`[1440 ${mode}] Escape closes Comments column`, escW < 2, `width=${escW}`)
        } else {
          ok(`[390 ${mode}] Escape closes phone Comments sheet`, (await page.locator('.fs-panel-sheet-wrap.open').count()) === 0)
          // Phone Back button returns cleanly to Shared!
          await page.locator('.fs-custom-view > .panel-history-back').click()
          await page.locator('.sh-wm-entry', { hasText: 'Loam becomes yours.html' }).waitFor()
          ok(`[390 ${mode}] Phone Back returns cleanly to Shared`,
            decodeURIComponent(new URL(page.url()).pathname) === '/files/@sharing', page.url())
        }

        // --- 2. Direct cold URL load of Shared-with-me PDF (before list hydration) ---
        await page.evaluate(() => localStorage.removeItem('loam-ui.file-panel'))
        await page.goto(`${app.url}/files/@sharing/${pdfItem.plugin_path}`, { waitUntil: 'domcontentloaded' })
        await page.locator('.sh-wm-file iframe.fs-pdfframe').waitFor()
        await page.locator('.sh-wm-head .fs-comments-badge').getByText('1', { exact: true }).waitFor()
        if (width === 1440) {
          await page.locator('.sh-wm-file .fs-side-panel.open').waitFor()
          await page.locator('.sh-wm-file .dc-pcard', { hasText: 'Please check page 1 typography.' }).waitFor()
          ok(`[1440 ${mode}] Direct cold URL Shared-with-me PDF attaches Comments & auto-opens with existing note`, true)
        } else {
          ok(`[390 ${mode}] Direct cold URL Shared-with-me PDF shows badge 1 without covering file`,
            (await page.locator('.fs-panel-sheet-wrap.open').count()) === 0)
          // Back from cold direct URL lands cleanly on /files/@sharing (NOT /files/@sharing/with-me!)
          await page.locator('.fs-custom-view > .panel-history-back').click()
          await page.locator('.sh-wm-entry', { hasText: 'Design Brief.pdf' }).waitFor()
          ok(`[390 ${mode}] Cold direct URL Back lands cleanly on /files/@sharing`,
            decodeURIComponent(new URL(page.url()).pathname) === '/files/@sharing', page.url())
        }

        // --- 3. View-only Shared-with-me HTML file stays cleanly read-only ---
        await page.evaluate(() => localStorage.removeItem('loam-ui.file-panel'))
        await page.goto(`${app.url}/files/@sharing/${viewHtmlItem.plugin_path}`, { waitUntil: 'domcontentloaded' })
        await page.locator('.sh-wm-file iframe.fs-iframe').waitFor()
        await page.locator('.sh-wm-head .fs-comments-badge').getByText('1', { exact: true }).waitFor()
        if (width === 390) {
          await page.locator('.sh-wm-head .fs-comments-btn').click()
          await page.locator('.fs-panel-sheet-wrap.open').waitFor()
        } else {
          await page.locator('.sh-wm-file .fs-side-panel.open').waitFor()
        }
        await page.locator('.sh-wm-file .dc-pcard', { hasText: 'Owner note visible in View mode.' }).waitFor()
        const viewControls = await page.evaluate(() => ({
          composer: document.querySelectorAll('.sh-wm-file .dc-panel-in').length,
          replyBtn: document.querySelectorAll('.sh-wm-file .dc-panel-replybtn').length,
          resolveBtn: document.querySelectorAll('.sh-wm-file .dc-panel-res').length,
        }))
        ok(`[${width} ${mode}] View-only Shared-with-me HTML shows existing comment read-only with zero write controls`,
          viewControls.composer === 0 && viewControls.replyBtn === 0 && viewControls.resolveBtn === 0,
          JSON.stringify(viewControls))

        // --- 4. Desktop Split View: Main + Side Panel with Shared-with-me HTML (1440 only) ---
        if (width === 1440) {
          await page.evaluate(() => localStorage.setItem('loam-ui.file-panel', JSON.stringify('closed')))
          // Open Shared-with-me HTML in main AND open the same file in side panel via side param!
          const sideParam = encodeURIComponent(JSON.stringify({ kind: 'file', root: '@sharing', path: htmlItem.plugin_path }))
          await page.goto(`${app.url}/files/@sharing/${htmlItem.plugin_path}?side=${sideParam}`, { waitUntil: 'domcontentloaded' })
          const mainPane = page.locator('[data-panel="main"]')
          const sidePane = page.locator('[data-panel="side"]')
          await mainPane.locator('.sh-wm-file iframe.fs-iframe').waitFor()
          await sidePane.locator('.sh-wm-file iframe.fs-iframe').waitFor()
          await sidePane.locator('.side-head .fs-comments-badge').getByText('1', { exact: true }).waitFor()
          await page.waitForTimeout(350)

          // Verify main split pane top bar has ZERO Back overlap!
          const splitCheck = await page.evaluate(() => {
            const m = document.querySelector('[data-panel="main"]')
            const s = document.querySelector('[data-panel="side"]')
            const back = m?.querySelector('.fs-custom-view > .panel-history-back')
            const from = m?.querySelector('.sh-wm-head .sh-wm-from')
            const acts = m?.querySelector('.sh-wm-head .sh-wm-head-acts')
            const mDl = m?.querySelector('a.sh-wm-dl')
            const sDl = s?.querySelector('.side-head a.sh-wm-dl')
            return {
              back: back ? back.getBoundingClientRect().toJSON() : null,
              from: from ? from.getBoundingClientRect().toJSON() : null,
              acts: acts ? acts.getBoundingClientRect().toJSON() : null,
              mDlDec: mDl ? getComputedStyle(mDl).textDecorationLine : null,
              sDlDec: sDl ? getComputedStyle(sDl).textDecorationLine : null,
              sTitle: s?.querySelector('.side-head .side-heading strong')?.textContent?.trim() || '',
              sLoc: s?.querySelector('.side-head .side-heading > span')?.textContent?.trim() || '',
              sPromote: s?.querySelectorAll('.side-head button[aria-label="Open as the main panel"]').length || 0,
              sSwap: s?.querySelectorAll('.side-head button[aria-label="Swap the two panels"]').length || 0,
              sMenu: s?.querySelectorAll('.side-head button[aria-label="Item actions"]').length || 0,
              sClose: s?.querySelectorAll('.side-head button[aria-label="Close side panel"]').length || 0,
              sComments: s?.querySelectorAll('.side-head .fs-comments-btn').length || 0,
            }
          })
          if (splitCheck.back && splitCheck.from) {
            ok(`[1440 ${mode}] Split main pane Back never overlaps "Shared with me"`,
              !boxesOverlap(splitCheck.back, splitCheck.from) && splitCheck.back.x + splitCheck.back.width <= splitCheck.from.x,
              JSON.stringify(splitCheck))
          }
          ok(`[1440 ${mode}] Split main & side Download links have text-decoration-line: none`,
            splitCheck.mDlDec === 'none' && splitCheck.sDlDec === 'none', JSON.stringify(splitCheck))
          ok(`[1440 ${mode}] Side panel renders title, Shared with me location, Comments, Download, Open as main, Swap, Item actions, and Close ×`,
            splitCheck.sTitle === 'Loam becomes yours.html'
            && splitCheck.sLoc.includes('Shared with me · Sam')
            && splitCheck.sComments === 1
            && splitCheck.sPromote === 1
            && splitCheck.sSwap === 1
            && splitCheck.sMenu === 1
            && splitCheck.sClose === 1,
            JSON.stringify(splitCheck))

          await shot('split-side-clean')

          // Open Comments drawer inside the side panel -> slides over without crushing HTML iframe!
          const closedIframeW = await sidePane.locator('iframe.fs-iframe').evaluate(n => n.getBoundingClientRect().width)
          await sidePane.locator('.side-head .fs-comments-btn').click()
          await sidePane.locator('.fs-side-panel.open').waitFor()
          await sidePane.locator('.dc-pcard', { hasText: commentText }).waitFor()
          await page.waitForTimeout(300)
          const openIframeW = await sidePane.locator('iframe.fs-iframe').evaluate(n => n.getBoundingClientRect().width)
          ok(`[1440 ${mode}] Side panel Comments drawer slides over without crushing HTML preview`,
            openIframeW >= closedIframeW - 4, `open=${Math.round(openIframeW)} closed=${Math.round(closedIframeW)}`)

          await shot('split-side-comments-open')

          // Close Comments drawer via ×
          await sidePane.locator('.fs-panel-close').click()
          await page.waitForTimeout(260)
          ok(`[1440 ${mode}] Side panel Comments drawer closes via ×`,
            (await sidePane.locator('.fs-side-panel.open').count()) === 0)

          // Close side panel via Close (×) button!
          await sidePane.locator('button[aria-label="Close side panel"]').click()
          await page.waitForTimeout(300)
          ok(`[1440 ${mode}] Side panel Close (×) closes the side panel cleanly`,
            (await page.locator('[data-panel="side"]').count()) === 0)

          // --- 5. Side panel NEVER traps user in loading or error states ---
          // 5a. sharing.withme loading state (`Opening…`) has Close ×
          let releaseWithMe
          holdWithMeFile = new Promise(r => { releaseWithMe = r })
          const sideLoadParam = encodeURIComponent(JSON.stringify({ kind: 'file', root: '@sharing', path: htmlItem.plugin_path }))
          await page.goto(`${app.url}/files/@sharing?side=${sideLoadParam}`, { waitUntil: 'domcontentloaded' })
          await sidePane.locator('.sh-opening').waitFor()
          const loadCloseBtn = sidePane.locator('.side-head button[aria-label="Close side panel"]')
          await loadCloseBtn.waitFor()
          await loadCloseBtn.click()
          await page.waitForTimeout(300)
          ok(`[1440 ${mode}] Side panel Close (×) works during sharing.withme Opening… state`,
            (await page.locator('[data-panel="side"]').count()) === 0)
          releaseWithMe()
          holdWithMeFile = null

          // 5b. sharing.withme error state (`missing`) has Close ×
          const sideMissingParam = encodeURIComponent(JSON.stringify({ kind: 'file', root: '@sharing', path: 'with-me/w-0000000000.html' }))
          await page.goto(`${app.url}/files/@sharing?side=${sideMissingParam}`, { waitUntil: 'domcontentloaded' })
          await sidePane.locator('.sh-wm-state', { hasText: 'Not in Shared with me' }).waitFor()
          const errCloseBtn = sidePane.locator('.side-head button[aria-label="Close side panel"]')
          await errCloseBtn.waitFor()
          await errCloseBtn.click()
          await page.waitForTimeout(300)
          ok(`[1440 ${mode}] Side panel Close (×) works in sharing.withme error state`,
            (await page.locator('[data-panel="side"]').count()) === 0)

          // 5c. comments.editor loading state (`Opening…`) in side panel has Close ×
          let releaseMd
          holdLocalMdDoc = new Promise(r => { releaseMd = r })
          const sideMdParam = encodeURIComponent(JSON.stringify({ kind: 'file', root: 'vault', path: 'Notes/plan.md' }))
          await page.goto(`${app.url}/files/vault/Notes/page.html?side=${sideMdParam}`, { waitUntil: 'domcontentloaded' })
          await sidePane.locator('.dc-opening').waitFor()
          const mdLoadCloseBtn = sidePane.locator('.side-head button[aria-label="Close side panel"]')
          await mdLoadCloseBtn.waitFor()
          await mdLoadCloseBtn.click()
          await page.waitForTimeout(300)
          ok(`[1440 ${mode}] Side panel Close (×) works during comments.editor Opening… state`,
            (await page.locator('[data-panel="side"]').count()) === 0)
          releaseMd()
          holdLocalMdDoc = null

          // --- 6. Core regression: regular vault HTML + Markdown in main and side panel ---
          await page.goto(`${app.url}/files/vault/Notes/page.html?side=${sideMdParam}`, { waitUntil: 'domcontentloaded' })
          await mainPane.locator('iframe.fs-iframe').waitFor()
          await mainPane.locator('.fs-comments-btn').waitFor()
          await sidePane.locator('.cm-content').waitFor()
          await sidePane.locator('button[aria-label="Close side panel"]').click()
          await page.waitForTimeout(300)
          ok(`[1440 ${mode}] Core regression: vault HTML (with Comments) + vault Markdown in side panel (with Close ×)`,
            (await page.locator('[data-panel="side"]').count()) === 0)
        }

        ok(`[${width} ${mode}] Zero uncaught page errors`, errors.length === 0, JSON.stringify(errors))
      } finally {
        await ctx.close()
        await app.close()
        backend.proc.kill('SIGTERM')
      }
    }
  }

  console.log(`\nALL SHARED-WITH-ME BROWSER CHECKS PASSED (${passed} assertions)`)
} finally {
  await browser.close()
}
