// Dictation's routes, served by its own server at `/x/dictation/` (Loam's
// plugin gateway takes the prefix off, so these paths start at `/`):
//
//   POST /transcribe         a take in, the words out: a multipart form (`audio`,
//                            `terms` as a JSON list, `style` — or legacy `polish` —
//                            and optional `language`), or the audio bytes alone with
//                            the terms in `x-vocabulary`
//   GET  /terms              the vault's dictation terms note, read fresh; 404 none
//   GET  /status             the active speech provider (`google`, `openai`, `browser`)
//                            and slow-key notice state (`slowKey`)
//   POST /slow-key/dismiss   dismiss the slow-key notice for the active key
//   GET  /up                 liveness probe

import http from 'node:http'
import { sendJson, readRaw } from './http.js'
import { TRANSCRIBE_MAX_BYTES, tooBig } from './transcribe.js'
import { readTerms, termsVaultPath } from './terms.js'

// Room beyond the audio cap for the multipart envelope and terms list (over a
// thousand terms as JSON without any HTTP header byte cap).
const TERMS_BODY_BYTES = 256 * 1024

export function createDictationServer({ config, transcriber, log = { info() {}, warn() {}, error() {} } }) {
  // One line per take: sizes, timings, counts and outcome. Never the audio,
  // never the words, never the terms themselves.
  async function transcribe(req, res) {
    const form = /^multipart\/form-data/i.test(String(req.headers['content-type'] ?? ''))
    let audio = await readRaw(req, form ? TRANSCRIBE_MAX_BYTES + TERMS_BODY_BYTES : TRANSCRIBE_MAX_BYTES)
    let contentType = req.headers['content-type']
    let vocabulary = vocabularyHeader(req.headers['x-vocabulary'])
    let style = typeof req.headers['x-dictation-style'] === 'string' ? req.headers['x-dictation-style'] : undefined
    let language = typeof req.headers['x-dictation-language'] === 'string'
      ? req.headers['x-dictation-language']
      : (typeof req.headers['accept-language'] === 'string' ? req.headers['accept-language'] : undefined)
    if (form && audio !== null) {
      const take = await takeForm(audio, contentType)
      if (!take) return sendJson(res, 400, { error: 'The recording did not arrive as a take: there was no audio part in it.' })
      ;({ audio, contentType, vocabulary, style, language } = take)
    }
    if (audio === null) {
      log.warn({ event: 'transcribe', bytes: Number(req.headers['content-length']) || null,
        mime: req.headers['content-type'] ?? null, outcome: 'error', status: 413, error: tooBig() })
      return sendJson(res, 413, { error: tooBig() })
    }
    const out = await transcriber.transcribe({
      audio,
      contentType,
      vocabulary,
      style,
      language,
      expectedProvider: req.headers['x-speech-provider'],
    })
    const report = { event: 'transcribe', status: out.status, ...out.report }
    if (report.outcome === 'error') log.warn(report)
    else log.info(report)
    return sendJson(res, out.status, out.body)
  }

  async function route(req, res) {
    const url = new URL(req.url, 'http://plugin.invalid')
    const rest = url.pathname.replace(/\/+$/, '') || '/'
    if (rest === '/status' && req.method === 'GET') {
      const answer = transcriber.status ? await transcriber.status() : { provider: await transcriber.provider() }
      return sendJson(res, 200, answer)
    }
    if (rest === '/slow-key/dismiss' && req.method === 'POST') {
      const answer = transcriber.dismissSlowKey ? await transcriber.dismissSlowKey() : { ok: true, dismissed: false }
      return sendJson(res, 200, answer)
    }
    if (rest === '/up' && req.method === 'GET') return sendJson(res, 200, { ok: true })
    if (rest === '/transcribe' && req.method === 'POST') return await transcribe(req, res)
    if (rest === '/terms' && req.method === 'GET') {
      const note = await readTerms(config.terms)
      if (!note) return sendJson(res, 404, { error: 'There is no dictation terms note on this box.', path: termsVaultPath(config.terms) })
      return sendJson(res, 200, note)
    }
    return sendJson(res, 404, { error: 'Dictation has no such route.' })
  }

  const server = http.createServer((req, res) => {
    route(req, res).catch((err) => {
      log.error({ event: 'request', path: req.url, message: String(err?.message ?? err) })
      if (!res.headersSent) sendJson(res, 500, { error: 'Dictation failed to answer this.' })
      else res.destroy()
    })
  })
  return { server }
}

// Legacy header biasing for non-multipart callers; anything unreadable is ignored.
function vocabularyHeader(value) {
  if (!value) return []
  try {
    const parsed = JSON.parse(decodeURIComponent(String(value)))
    return Array.isArray(parsed) ? parsed : []
  } catch {
    return []
  }
}

// A multipart take: audio bytes and type, terms JSON list, style (accepting
// legacy `polish`), and optional BCP-47 language tag. `null` with no audio part.
async function takeForm(body, contentType) {
  let form
  try {
    form = await new Response(body, { headers: { 'content-type': contentType } }).formData()
  } catch {
    return null
  }
  const audio = form.get('audio')
  if (!audio || typeof audio === 'string') return null
  let vocabulary = []
  try {
    const parsed = JSON.parse(String(form.get('terms') ?? '[]'))
    if (Array.isArray(parsed)) vocabulary = parsed
  } catch {
    /* biasing is a help, never a refusal */
  }
  const rawStyle = form.get('style') ?? form.get('polish')
  const style = rawStyle === null ? undefined : String(rawStyle)
  const rawLang = form.get('language')
  const language = rawLang === null ? undefined : String(rawLang)
  return { audio: Buffer.from(await audio.arrayBuffer()), contentType: audio.type, vocabulary, style, language }
}
