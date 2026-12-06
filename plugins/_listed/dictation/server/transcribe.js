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

import { keyFrom } from './http.js'
import { transcribeOpenAI, openAIPolisher, MODEL as OPENAI_MODEL } from './openai.js'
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

export function createTranscriber(
  config = {},
  {
    fetchImpl = fetch,
    getKey = async () => config.geminiApiKey || '',
    getOpenAIKey = keyFrom(config.keysFile, 'OPENAI_API_KEY'),
  } = {},
) {
  const endpoint = `${config.geminiUrl}/v1beta/interactions`

  async function provider() {
    if (await getKey()) return 'google'
    return (await getOpenAIKey()) ? 'openai' : 'browser'
  }

  async function call(body, timeoutMs) {
    let res
    try {
      res = await fetchImpl(endpoint, {
        method: 'POST',
        headers: { 'content-type': 'application/json', 'x-goog-api-key': await getKey() },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(timeoutMs),
      })
    } catch (err) {
      if (isTimeoutError(err)) {
        throw new Refusal(504, 'Gemini took too long to transcribe this. Try again, or send a shorter take.')
      }
      throw new Refusal(502, `Gemini could not be reached: ${err?.message ?? err}`)
    }
    const text = await res.text()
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

  return {
    provider,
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

      const timedFallback = async (body) => {
        const started = performance.now()
        try {
          const out = await call(body, report.timeout_ms)
          report.gemini_status = out.status
          return out
        } finally {
          report.gemini_ms = (report.gemini_ms ?? 0) + Math.round(performance.now() - started)
        }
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
          const started = performance.now()
          const polished = await polishTranscript(openAIPolisher(key, fetchImpl), raw, chosenStyle, allTerms)
          if (polished.why) polished.why = polished.why.replace(/^Gemini/, 'OpenAI')
          if (chosenStyle !== 'said') {
            report.polish_ms = Math.round(performance.now() - started)
            report.polish_ran = polished.ran
            if (!polished.ran) {
              report.polish_why = redactWhy(polished.why)
              report.fallback = true
              report.fallback_why = report.polish_why
            }
          }
          report.chars = polished.text.length
          const body = { text: polished.text, biased, model: OPENAI_MODEL, style: chosenStyle }
          if (!polished.ran) body.fallback = { why: polished.why }
          return { status: 200, body, report }
        }

        // Google: one pass on Gemini Flash; fall back to `gemini-3.5-transcribe`
        // verbatim on timeout, error, incomplete interaction, empty text, or a
        // reply that talks to the speaker instead of transcribing.
        const flashModel = String(config.flashModel ?? config.polishModel ?? '').trim() || DEFAULT_FLASH_MODEL
        const flashLimit = Number.isFinite(config.flashTimeoutMs) && config.flashTimeoutMs > 0
          ? config.flashTimeoutMs
          : flashTimeoutMs(audio.length)
        report.flash_timeout_ms = flashLimit

        let fallbackWhy = null
        const flashStarted = performance.now()
        try {
          const out = await call(flashBody({ model: flashModel, style: chosenStyle, audio, mimeType, terms: allTerms }), flashLimit)
          report.flash_status = out.status
          report.gemini_status = out.status
          if (!out.ok) {
            fallbackWhy = flashFailure(out.status, out.body, flashModel)
          } else if (out.body?.status && out.body.status !== 'completed') {
            fallbackWhy = WHY_UNREADABLE
          } else {
            const candidate = unwrap(transcriptOf(out.body))
            const guardWhy = guardAudio(candidate)
            if (guardWhy === null) {
              const elapsed = Math.round(performance.now() - flashStarted)
              report.flash_ms = elapsed
              report.gemini_ms = elapsed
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
          } else {
            throw err
          }
        } finally {
          if (report.flash_ms === null) {
            const elapsed = Math.round(performance.now() - flashStarted)
            report.flash_ms = elapsed
            report.gemini_ms = elapsed
          }
        }

        // Fallback: `gemini-3.5-transcribe` verbatim with vocabulary and language.
        report.fallback = true
        report.fallback_why = redactWhy(fallbackWhy)
        let vocab = cappedTerms
        let useLang = lang
        let out = await timedFallback(geminiRequest({ audio, mimeType, vocabulary: vocab, language: useLang }))
        if (out.status === 400 && vocab.length > 0 && saysVocabulary(out)) {
          vocab = []
          report.retried_without_terms = true
          out = await timedFallback(geminiRequest({ audio, mimeType, vocabulary: vocab, language: useLang }))
        }
        if (out.status === 400 && useLang && saysLanguage(out)) {
          useLang = null
          report.retried_without_language = true
          out = await timedFallback(geminiRequest({ audio, mimeType, vocabulary: vocab, language: useLang }))
        }
        const biased = vocab.length > 0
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
        const text = transcriptOf(out.body)
        report.chars = text.length
        if (text === '') {
          throw new Refusal(422, 'Gemini heard no words in this recording.', 'heard-no-words')
        }
        return {
          status: 200,
          body: { text, biased, model: TRANSCRIBE_MODEL, style: chosenStyle, fallback: { why: fallbackWhy } },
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
