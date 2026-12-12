// Dictation that is recorded whole and transcribed once:
//
// - **Google (primary):** one pass on Gemini Flash (`gemini-3.8-flash` by
//   default, overridable via `DICTATION_MODEL` or `DICTATION_POLISH_MODEL`)
//   with the audio, the style prompt (`said`, `clean` or `rewrite`), and the
//   full terms list (`store: false`). If Flash misses its ceiling, returns an
//   error, returns nothing, or trips the reply guard, the server automatically
//   falls back to `gemini-3.5-transcribe` in `verbatim` mode with the custom
//   vocabulary (up to 1,000 terms) and the browser's language code — never
//   `smart` mode, which can drop meaning-changing walk-backs.
// - **OpenAI:** `gpt-transcribe` directly for `said`; `gpt-transcribe` plus a
//   guarded `gpt-6-luna` text pass (`store: false`) for `clean` and `rewrite`.
//
// The key stays on this plugin's server. The browser posts bytes to
// `/x/dictation/transcribe` and gets text back; it never holds a key.

import crypto from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import { keyFrom } from './http.js'
import { transcribeOpenAI, openAIPolisher, MODEL as OPENAI_MODEL } from './openai.js'
import { TEXT_MODEL as OPENAI_TEXT_MODEL } from './openai-text.js'
import {
  DEFAULT_FLASH_MODEL,
  WHY_TOO_SLOW,
  WHY_UNREACHABLE,
  WHY_UNREADABLE,
  dictationStyle,
  flashBody,
  flashFailure,
  guardAudio,
  polishTranscript,
  unwrap,
} from './polish.js'

// The largest take this route accepts, in bytes. A five-minute take in Opus at
// 32 kbit/s is about 1.2 MB; at 128 kbit/s about 4.8 MB. Twelve MB fits up to
// 15 minutes and stays under Gemini's inline request ceiling after base64.
export const TRANSCRIBE_MAX_BYTES = 12 * 1024 * 1024

export const FLASH_MODEL = DEFAULT_FLASH_MODEL
export const TRANSCRIBE_MODEL = 'gemini-3.5-transcribe'

// `gemini-3.5-transcribe` accepts up to 1,000 custom vocabulary entries.
// One-pass Flash receives every cleaned term in its system prompt with no cap.
export const VOCABULARY_MAX_TERMS = 1000
const VOCABULARY_MAX_TERM_CHARS = 80

// How long fallback transcription (and OpenAI) is given, scaling with take
// length at the 32 kbit/s bitrate the recorder asks for (240 kB/min).
// A 15-minute take gets 120 s + 15 × 30 s = 570 s, under the 600 s cap.
export const GEMINI_TIMEOUT_FLOOR_MS = 120_000
export const GEMINI_TIMEOUT_PER_MINUTE_MS = 30_000
export const GEMINI_TIMEOUT_MAX_MS = 600_000
export const AUDIO_BYTES_PER_MINUTE = (32_000 / 8) * 60

export function geminiTimeoutMs(bytes) {
  const minutes = Math.max(0, Number(bytes) || 0) / AUDIO_BYTES_PER_MINUTE
  return Math.min(GEMINI_TIMEOUT_MAX_MS, Math.round(GEMINI_TIMEOUT_FLOOR_MS + minutes * GEMINI_TIMEOUT_PER_MINUTE_MS))
}

// How long one-pass Gemini Flash is allowed to wait before falling back to
// `gemini-3.5-transcribe` verbatim. Short takes get a tight ceiling (~7–10 s)
// so occasional thinking spikes don't stall the composer; long takes scale up
// (12 s per minute of 32 kbit/s audio: ~18 s at 1 min, ~66 s at 5 min, ~186 s
// at 15 min) so Flash finishes cleanly instead of timing out every long take.
export const FLASH_TIMEOUT_FLOOR_MS = 6_000
export const FLASH_TIMEOUT_PER_MINUTE_MS = 12_000
export const FLASH_TIMEOUT_MAX_MS = 300_000

// Adaptive Flash health:
// - Healthy (0 consecutive misses): call Flash alone (1 API call, zero extra cost).
// - After 1 speed/availability miss where verbatim succeeded: hedge the next take
//   (run verbatim alongside Flash) so a second miss returns verbatim with no extra wait.
// - After 2 consecutive misses: rest Flash for a cooldown window (15m -> 30m -> 60m)
//   and go straight to verbatim; probe Flash hedged once the window expires.
// - Persisted in the plugin's private state directory keyed by a SHA-256 prefix of
//   the active Google key and Flash model, so idle server restarts remember the
//   cooldown and replacing the key resets health immediately.
export const FLASH_MISS_THRESHOLD = 2
export const FLASH_COOLDOWN_MS = 15 * 60_000
export const FLASH_COOLDOWN_STEPS = Object.freeze([1, 2, 4])

export function flashTimeoutMs(bytes) {
  const minutes = Math.max(0, Number(bytes) || 0) / AUDIO_BYTES_PER_MINUTE
  return Math.min(
    FLASH_TIMEOUT_MAX_MS,
    geminiTimeoutMs(bytes),
    Math.round(FLASH_TIMEOUT_FLOOR_MS + minutes * FLASH_TIMEOUT_PER_MINUTE_MS),
  )
}

// What a browser's recorder names its container, as Gemini names it.
const AUDIO_TYPES = new Map([
  ['audio/webm', 'audio/webm'],
  ['audio/ogg', 'audio/ogg'],
  ['audio/opus', 'audio/opus'],
  ['audio/mp4', 'audio/m4a'],
  ['audio/m4a', 'audio/m4a'],
  ['audio/x-m4a', 'audio/m4a'],
  ['audio/aac', 'audio/aac'],
  ['audio/mpeg', 'audio/mpeg'],
  ['audio/wav', 'audio/wav'],
])

export function geminiType(contentType) {
  const bare = String(contentType ?? '').split(';')[0].trim().toLowerCase()
  return AUDIO_TYPES.get(bare) ?? null
}

// First valid BCP-47 language tag (from `navigator.language` or `Accept-Language`),
// or null when missing or malformed.
export function cleanLanguage(value) {
  if (typeof value !== 'string') return null
  const first = value.split(',')[0].split(';')[0].trim().replace(/_/g, '-')
  if (!first || first.length > 35) return null
  return /^[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*$/.test(first) ? first : null
}

// The terms the page sent, cleaned: strings only, trimmed, deduplicated in any
// case, none too long to be a name, and capped at `max`.
export function cleanVocabulary(terms, max = VOCABULARY_MAX_TERMS) {
  if (!Array.isArray(terms)) return []
  const out = []
  const seen = new Set()
  for (const term of terms) {
    if (typeof term !== 'string') continue
    const said = term.replace(/\s+/g, ' ').trim()
    if (said === '' || said.length > VOCABULARY_MAX_TERM_CHARS) continue
    const key = said.toLowerCase()
    if (seen.has(key)) continue
    seen.add(key)
    out.push(said)
    if (out.length >= max) break
  }
  return out
}

// Fallback request to `gemini-3.5-transcribe` in verbatim mode with vocabulary
// and optional BCP-47 `language_codes`.
export function geminiRequest({ audio, mimeType, vocabulary = [], language = null }) {
  const transcription = { mode: 'verbatim' }
  if (vocabulary.length > 0) transcription.custom_vocabulary = vocabulary
  const lang = cleanLanguage(language)
  if (lang) transcription.language_codes = [lang]
  return {
    model: TRANSCRIBE_MODEL,
    input: [{ type: 'audio', mime_type: mimeType, data: Buffer.from(audio).toString('base64') }],
    generation_config: { transcription_config: transcription },
  }
}

// The model's text out of a Gemini interaction. Ignores `user_input` and
// `thought` steps; falls back to `outputs` if `steps` has no text.
export function transcriptOf(interaction) {
  const steps = []
  for (const step of Array.isArray(interaction?.steps) ? interaction.steps : []) {
    if (step?.type !== 'model_output') continue
    let chunk = ''
    for (const item of Array.isArray(step.content) ? step.content : []) {
      if (item?.type === 'text' && typeof item.text === 'string') chunk += item.text
    }
    if (chunk !== '') steps.push(chunk)
  }
  if (steps.length > 0) return steps.join('\n').trim()
  if (Array.isArray(interaction?.outputs)) {
    let chunk = ''
    for (const item of interaction.outputs) {
      if (item?.type === 'text' && typeof item.text === 'string') chunk += item.text
    }
    return chunk.trim()
  }
  return ''
}

class Refusal extends Error {
  constructor(status, message, outcome = 'error') {
    super(message)
    this.status = status
    this.outcome = outcome
  }
}

function isTimeoutError(err) {
  return err?.name === 'TimeoutError' || err?.name === 'AbortError'
}

function redactWhy(why) {
  return typeof why === 'string' && why.startsWith('the answer had "') ? 'a name that wasn’t said' : why
}

function keyFingerprint(key) {
  return crypto.createHash('sha256').update(String(key ?? '')).digest('hex').slice(0, 16)
}

function isHttpHealthMiss(status, body) {
  const err = body && typeof body === 'object' ? body.error : null
  const message = typeof err?.message === 'string' ? err.message : ''
  if (status === 401 || status === 403 || /api key/i.test(message)) return false
  if (status === 429 || err?.status === 'RESOURCE_EXHAUSTED') return true
  if (status === 404 || status >= 500) return true
  return false
}

function freshHealth(providerName, keyHash, modelName, dismissed = false) {
  return {
    provider: providerName,
    key: keyHash,
    model: modelName,
    misses: 0,
    backoff: 0,
    cooldownUntil: 0,
    lastWhy: null,
    slow: false,
    dismissed: Boolean(dismissed),
  }
}

export function createTranscriber(
  config = {},
  {
    fetchImpl = fetch,
    getKey = async () => config.geminiApiKey || '',
    getOpenAIKey = keyFrom(config.keysFile, 'OPENAI_API_KEY'),
    now = () => Date.now(),
    healthFile = config.privateDir ? path.join(config.privateDir, 'flash-health.json') : null,
  } = {},
) {
  const endpoint = `${config.geminiUrl}/v1beta/interactions`
  const baseCooldownMs = Number.isFinite(config.flashCooldownMs) && config.flashCooldownMs > 0
    ? config.flashCooldownMs
    : FLASH_COOLDOWN_MS
  let cachedHealth = null

  function activeFlashModel() {
    return String(config.flashModel ?? config.polishModel ?? '').trim() || DEFAULT_FLASH_MODEL
  }

  function loadHealthFromDisk() {
    if (!healthFile) return null
    try {
      const parsed = JSON.parse(fs.readFileSync(healthFile, 'utf8'))
      if (!parsed || typeof parsed !== 'object') return null
      const misses = Number.isInteger(parsed.misses) && parsed.misses >= 0 ? parsed.misses : 0
      const cooldownUntil = Number.isFinite(parsed.cooldown_until) && parsed.cooldown_until >= 0 ? parsed.cooldown_until : 0
      return {
        provider: parsed.provider === 'openai' || parsed.provider === 'google' ? parsed.provider : 'google',
        key: typeof parsed.key === 'string' ? parsed.key : '',
        model: typeof parsed.model === 'string' ? parsed.model : '',
        misses,
        backoff: Number.isInteger(parsed.backoff) && parsed.backoff >= 0 ? parsed.backoff : 0,
        cooldownUntil,
        lastWhy: typeof parsed.why === 'string' && parsed.why ? parsed.why : null,
        slow: typeof parsed.slow === 'boolean' ? parsed.slow : (misses >= FLASH_MISS_THRESHOLD || cooldownUntil > 0),
        dismissed: Boolean(parsed.dismissed),
      }
    } catch {
      return null
    }
  }

  function readHealth(providerName, keyHash, modelName) {
    if (!cachedHealth) cachedHealth = loadHealthFromDisk()
    if (cachedHealth && cachedHealth.provider === providerName && cachedHealth.key === keyHash) {
      if (cachedHealth.model === modelName) return cachedHealth
      // Model override changed while the API key stayed the same: reset timing
      // health for the new model, keeping the owner's dismissal for this key.
      cachedHealth = freshHealth(providerName, keyHash, modelName, cachedHealth.dismissed)
      return cachedHealth
    }
    cachedHealth = freshHealth(providerName, keyHash, modelName, false)
    return cachedHealth
  }

  function writeHealth(next) {
    cachedHealth = next
    if (!healthFile) return
    try {
      fs.mkdirSync(path.dirname(healthFile), { recursive: true })
      const tmp = `${healthFile}.tmp.${process.pid}`
      const payload = JSON.stringify({
        provider: next.provider,
        key: next.key,
        model: next.model,
        misses: next.misses,
        backoff: next.backoff,
        cooldown_until: next.cooldownUntil,
        why: next.lastWhy,
        slow: next.slow,
        dismissed: next.dismissed,
      })
      fs.writeFileSync(tmp, payload, { mode: 0o600 })
      fs.renameSync(tmp, healthFile)
    } catch {
      /* private state is an optimisation, never a refusal */
    }
  }

  function recordHealthy(providerName, keyHash, modelName) {
    const cur = readHealth(providerName, keyHash, modelName)
    if (cur.misses === 0 && cur.backoff === 0 && cur.cooldownUntil === 0 && cur.lastWhy === null && !cur.slow) return
    writeHealth(freshHealth(providerName, keyHash, modelName, cur.dismissed))
  }

  function recordMiss(providerName, keyHash, modelName, why, wasProbing) {
    const cur = readHealth(providerName, keyHash, modelName)
    const misses = cur.misses + 1
    let backoff = cur.backoff
    let cooldownUntil = cur.cooldownUntil
    let slow = cur.slow
    if (wasProbing) {
      backoff = Math.min(cur.backoff + 1, FLASH_COOLDOWN_STEPS.length - 1)
      cooldownUntil = now() + baseCooldownMs * FLASH_COOLDOWN_STEPS[backoff]
      slow = true
    } else if (misses >= FLASH_MISS_THRESHOLD) {
      backoff = 0
      cooldownUntil = now() + baseCooldownMs * FLASH_COOLDOWN_STEPS[0]
      slow = true
    }
    writeHealth({
      provider: providerName,
      key: keyHash,
      model: modelName,
      misses,
      backoff,
      cooldownUntil,
      lastWhy: why,
      slow,
      dismissed: cur.dismissed,
    })
  }

  function slowKeyFor(providerName, health) {
    return health.slow && !health.dismissed ? { provider: providerName } : null
  }

  async function provider() {
    if (await getKey()) return 'google'
    return (await getOpenAIKey()) ? 'openai' : 'browser'
  }

  async function status() {
    const selected = await provider()
    if (selected === 'browser') return { provider: 'browser', slowKey: null }
    const apiKey = selected === 'google' ? await getKey() : await getOpenAIKey()
    const model = selected === 'google' ? activeFlashModel() : OPENAI_TEXT_MODEL
    const health = readHealth(selected, keyFingerprint(apiKey), model)
    return { provider: selected, slowKey: slowKeyFor(selected, health) }
  }

  async function dismissSlowKey() {
    const selected = await provider()
    if (selected === 'browser') return { ok: true, dismissed: false }
    const apiKey = selected === 'google' ? await getKey() : await getOpenAIKey()
    const model = selected === 'google' ? activeFlashModel() : OPENAI_TEXT_MODEL
    const cur = readHealth(selected, keyFingerprint(apiKey), model)
    writeHealth({ ...cur, dismissed: true })
    return { ok: true, dismissed: true }
  }

  async function call(body, timeoutMs, { key = null, signal = null } = {}) {
    const apiKey = key ?? (await getKey())
    const timeoutSignal = AbortSignal.timeout(timeoutMs)
    const combined = signal ? AbortSignal.any([timeoutSignal, signal]) : timeoutSignal
    let res
    let text
    try {
      res = await fetchImpl(endpoint, {
        method: 'POST',
        headers: { 'content-type': 'application/json', 'x-goog-api-key': apiKey },
        body: JSON.stringify(body),
        signal: combined,
      })
      text = await res.text()
    } catch (err) {
      if (signal?.aborted) {
        const cancelled = new Error('Cancelled')
        cancelled.name = 'CancelledError'
        throw cancelled
      }
      if (isTimeoutError(err)) {
        throw new Refusal(504, 'Gemini took too long to transcribe this. Try again, or send a shorter take.')
      }
      throw new Refusal(502, `Gemini could not be reached: ${err?.message ?? err}`)
    }
    let parsed = null
    try {
      parsed = JSON.parse(text)
    } catch {
      /* non-JSON error page; status says enough */
    }
    return { status: res.status, ok: res.ok, body: parsed }
  }

  function saysVocabulary(out) {
    return /vocab/i.test(String(out.body?.error?.message ?? ''))
  }

  function saysLanguage(out) {
    return /language/i.test(String(out.body?.error?.message ?? ''))
  }

  async function runVerbatim({ apiKey, audio, mimeType, cappedTerms, lang, timeoutMs, signal = null }) {
    let vocab = cappedTerms
    let useLang = lang
    let retriedWithoutTerms = false
    let retriedWithoutLanguage = false
    let lastStatus = null
    const ask = async (body) => {
      const out = await call(body, timeoutMs, { key: apiKey, signal })
      lastStatus = out.status
      return out
    }
    try {
      let out = await ask(geminiRequest({ audio, mimeType, vocabulary: vocab, language: useLang }))
      if (out.status === 400 && vocab.length > 0 && saysVocabulary(out)) {
        vocab = []
        retriedWithoutTerms = true
        out = await ask(geminiRequest({ audio, mimeType, vocabulary: vocab, language: useLang }))
      }
      if (out.status === 400 && useLang && saysLanguage(out)) {
        useLang = null
        retriedWithoutLanguage = true
        out = await ask(geminiRequest({ audio, mimeType, vocabulary: vocab, language: useLang }))
      }
      return { ok: true, out, vocab, retriedWithoutTerms, retriedWithoutLanguage, status: lastStatus }
    } catch (err) {
      return { ok: false, err, vocab, retriedWithoutTerms, retriedWithoutLanguage, status: lastStatus }
    }
  }

  return {
    provider,
    status,
    dismissSlowKey,
    get configured() {
      return Boolean(config.geminiApiKey)
    },

    // → `{ status, body, report }`, always, never a throw.
    // `report` carries counts, timings and outcomes — never audio, words or terms.
    async transcribe({ audio, contentType, vocabulary, style, polish, language, expectedProvider }) {
      const chosenStyle = dictationStyle(style ?? polish)
      const lang = cleanLanguage(language)
      const report = {
        bytes: audio?.length ?? 0,
        mime: contentType ?? null,
        provider: null,
        model: null,
        style: chosenStyle,
        language: lang,
        gemini_ms: null,
        gemini_status: null,
        flash_ms: null,
        flash_status: null,
        flash_timeout_ms: null,
        flash_hedged: false,
        flash_skipped: false,
        timeout_ms: null,
        fallback: false,
        fallback_why: null,
        chars: null,
        biased: false,
        terms: 0,
        retried_without_terms: false,
        retried_without_language: false,
        polish_ms: null,
        polish_ran: null,
        polish_why: null,
        outcome: 'ok',
      }

      try {
        const selected = await provider()
        report.provider = selected
        if (expectedProvider && expectedProvider !== selected) {
          throw new Refusal(409, 'The speech provider changed. Start a new recording.')
        }
        if (selected === 'browser') {
          throw new Refusal(503, 'Dictation needs a Gemini API key. Add a Google key under API keys, in Settings › Connections.')
        }
        if (!audio || audio.length === 0) {
          throw new Refusal(400, 'The recording was empty, so there was nothing to transcribe.')
        }
        if (audio.length > TRANSCRIBE_MAX_BYTES) {
          throw new Refusal(413, tooBig())
        }
        const mimeType = geminiType(contentType)
        if (!mimeType) {
          throw new Refusal(415, `This browser recorded ${contentType || 'an unnamed type'}, which cannot be transcribed.`)
        }

        const allTerms = cleanVocabulary(vocabulary, Infinity)
        const cappedTerms = allTerms.slice(0, VOCABULARY_MAX_TERMS)
        report.terms = allTerms.length
        report.timeout_ms = geminiTimeoutMs(audio.length)

        if (selected === 'openai') {
          const key = await getOpenAIKey()
          let raw, biased
          try {
            ;({ text: raw, biased } = await transcribeOpenAI({ audio, mimeType, terms: cappedTerms, key, timeout: report.timeout_ms, fetchImpl }))
          } catch (err) {
            throw new Refusal(err.status === 429 ? 429 : 502, err.status ? err.message : 'OpenAI could not finish the transcription.')
          }
          report.model = OPENAI_MODEL
          report.biased = biased
          report.chars = raw.length
          if (raw === '') {
            throw new Refusal(422, 'OpenAI heard no words in this recording.', 'heard-no-words')
          }
          const body = { text: raw, biased, model: OPENAI_MODEL, style: chosenStyle }
          if (chosenStyle !== 'said') {
            const keyHash = keyFingerprint(key)
            const healthState = readHealth('openai', keyHash, OPENAI_TEXT_MODEL)
            const currentTime = now()
            const cooling = healthState.cooldownUntil > currentTime
            const probing = healthState.cooldownUntil > 0 && healthState.cooldownUntil <= currentTime
            if (cooling) {
              const why = healthState.lastWhy || 'OpenAI took too long for the text request.'
              report.polish_ran = false
              report.polish_why = redactWhy(why)
              report.fallback = true
              report.fallback_why = report.polish_why
              body.fallback = { why, skipped: true }
            } else {
              const started = performance.now()
              const polished = await polishTranscript(openAIPolisher(key, fetchImpl), raw, chosenStyle, allTerms)
              if (polished.why) polished.why = polished.why.replace(/^Gemini/, 'OpenAI')
              report.polish_ms = Math.round(performance.now() - started)
              report.polish_ran = polished.ran
              if (polished.ran) {
                recordHealthy('openai', keyHash, OPENAI_TEXT_MODEL)
                body.text = polished.text
              } else {
                if (polished.healthMiss) {
                  recordMiss('openai', keyHash, OPENAI_TEXT_MODEL, polished.why, probing)
                } else if (probing) {
                  recordHealthy('openai', keyHash, OPENAI_TEXT_MODEL)
                }
                report.polish_why = redactWhy(polished.why)
                report.fallback = true
                report.fallback_why = report.polish_why
                body.fallback = { why: polished.why }
              }
            }
            const slowKey = slowKeyFor('openai', readHealth('openai', keyHash, OPENAI_TEXT_MODEL))
            if (slowKey) body.slowKey = slowKey
          }
          report.chars = body.text.length
          return { status: 200, body, report }
        }

        // Google: one pass on Gemini Flash; fall back to `gemini-3.5-transcribe`
        // verbatim on timeout, error, incomplete interaction, empty text, or a
        // reply that talks to the speaker instead of transcribing. After a miss,
        // hedge the next take in parallel; after repeated misses, rest Flash for
        // a cooldown window and go straight to verbatim.
        const apiKey = await getKey()
        const keyHash = keyFingerprint(apiKey)
        const flashModel = activeFlashModel()
        const flashLimit = Number.isFinite(config.flashTimeoutMs) && config.flashTimeoutMs > 0
          ? config.flashTimeoutMs
          : flashTimeoutMs(audio.length)
        report.flash_timeout_ms = flashLimit

        const googleStarted = performance.now()
        const healthState = readHealth('google', keyHash, flashModel)
        const currentTime = now()
        const cooling = healthState.cooldownUntil > currentTime
        const probing = healthState.cooldownUntil > 0 && healthState.cooldownUntil <= currentTime
        const hedged = !cooling && (healthState.misses > 0 || probing)

        let fallbackWhy = null
        let flashHealthMiss = false
        let flashRespondedOk = false
        let verbatimPromise = null
        let verbatimAbort = null

        if (cooling) {
          report.flash_skipped = true
          fallbackWhy = healthState.lastWhy || WHY_TOO_SLOW
        } else {
          if (hedged) {
            report.flash_hedged = true
            verbatimAbort = new AbortController()
            verbatimPromise = runVerbatim({
              apiKey,
              audio,
              mimeType,
              cappedTerms,
              lang,
              timeoutMs: report.timeout_ms,
              signal: verbatimAbort.signal,
            })
          }

          const flashStarted = performance.now()
          try {
            const out = await call(
              flashBody({ model: flashModel, style: chosenStyle, audio, mimeType, terms: allTerms }),
              flashLimit,
              { key: apiKey },
            )
            report.flash_status = out.status
            report.gemini_status = out.status
            if (!out.ok) {
              fallbackWhy = flashFailure(out.status, out.body, flashModel)
              flashHealthMiss = isHttpHealthMiss(out.status, out.body)
            } else if (out.body?.status && out.body.status !== 'completed') {
              fallbackWhy = WHY_UNREADABLE
            } else {
              flashRespondedOk = true
              const candidate = unwrap(transcriptOf(out.body))
              const guardWhy = guardAudio(candidate)
              if (guardWhy === null) {
                verbatimAbort?.abort()
                recordHealthy('google', keyHash, flashModel)
                const elapsed = Math.round(performance.now() - flashStarted)
                report.flash_ms = elapsed
                report.gemini_ms = Math.round(performance.now() - googleStarted)
                report.model = flashModel
                report.biased = allTerms.length > 0
                report.chars = candidate.length
                return {
                  status: 200,
                  body: { text: candidate, biased: report.biased, model: flashModel, style: chosenStyle },
                  report,
                }
              }
              fallbackWhy = guardWhy
            }
          } catch (err) {
            if (err instanceof Refusal) {
              fallbackWhy = err.status === 504 ? WHY_TOO_SLOW : WHY_UNREACHABLE
              flashHealthMiss = true
            } else {
              verbatimAbort?.abort()
              throw err
            }
          } finally {
            if (report.flash_ms === null) {
              report.flash_ms = Math.round(performance.now() - flashStarted)
            }
          }
        }

        // Fallback: `gemini-3.5-transcribe` verbatim with vocabulary and language.
        report.fallback = true
        report.fallback_why = redactWhy(fallbackWhy)
        const fb = verbatimPromise
          ? await verbatimPromise
          : await runVerbatim({ apiKey, audio, mimeType, cappedTerms, lang, timeoutMs: report.timeout_ms })

        report.gemini_ms = Math.round(performance.now() - googleStarted)
        report.retried_without_terms = fb.retriedWithoutTerms
        report.retried_without_language = fb.retriedWithoutLanguage
        if (fb.status !== null) report.gemini_status = fb.status
        if (!fb.ok) throw fb.err

        const out = fb.out
        const biased = fb.vocab.length > 0
        report.biased = biased
        report.model = TRANSCRIBE_MODEL
        if (!out.ok) {
          const said = out.body?.error?.message
          if (out.status === 429) {
            throw new Refusal(429, `Gemini is refusing more transcriptions for now${said ? `: ${said}` : '.'}`)
          }
          throw new Refusal(502, `Gemini could not transcribe this (${out.status})${said ? `: ${said}` : '.'}`)
        }
        if (out.body?.status && out.body.status !== 'completed') {
          throw new Refusal(502, `Gemini did not finish transcribing this (${out.body.status}).`)
        }

        // Verbatim answered cleanly (words or silence): update Flash health now.
        if (!cooling) {
          if (flashHealthMiss) {
            recordMiss('google', keyHash, flashModel, fallbackWhy, probing)
          } else if (flashRespondedOk && probing) {
            recordHealthy('google', keyHash, flashModel)
          }
        }

        const text = transcriptOf(out.body)
        report.chars = text.length
        if (text === '') {
          throw new Refusal(422, 'Gemini heard no words in this recording.', 'heard-no-words')
        }
        const fallback = cooling ? { why: fallbackWhy, skipped: true } : { why: fallbackWhy }
        const body = { text, biased, model: TRANSCRIBE_MODEL, style: chosenStyle, fallback }
        if (chosenStyle !== 'said') {
          const slowKey = slowKeyFor('google', readHealth('google', keyHash, flashModel))
          if (slowKey) body.slowKey = slowKey
        }
        return {
          status: 200,
          body,
          report,
        }
      } catch (err) {
        if (err instanceof Refusal) {
          report.outcome = err.outcome
          if (err.outcome === 'error') report.error = err.message
          return { status: err.status, body: { error: err.message }, report }
        }
        throw err
      }
    },
  }
}

export function tooBig() {
  return `The recording is over ${Math.round(TRANSCRIBE_MAX_BYTES / (1024 * 1024))} MB, which is more than Dictation will transcribe.`
}
