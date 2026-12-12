import { openAIText } from './openai-text.js'
import { PolishError, textPrompt, polishInput, POLISH_WAIT_MS } from './polish.js'

export const MODEL = 'gpt-transcribe'

export async function transcribeOpenAI({ audio, mimeType, terms, key, timeout, fetchImpl }) {
  const form = new FormData()
  const ext = { 'audio/mpeg': 'mp3', 'audio/m4a': 'm4a', 'audio/opus': 'ogg' }[mimeType] ?? mimeType.slice(6)
  form.set('file', new Blob([audio], { type: mimeType }), 'recording.' + ext)
  form.set('model', MODEL)
  const keywords = terms.filter(term => !/[<>]/.test(term))
  for (const term of keywords) form.append('keywords[]', term)
  const response = await fetchImpl('https://api.openai.com/v1/audio/transcriptions', {
    method: 'POST', headers: { authorization: `Bearer ${key}` }, body: form, signal: AbortSignal.timeout(timeout),
  })
  if (!response.ok) throw Object.assign(new Error(`OpenAI refused the recording (HTTP ${response.status}).`), { status: response.status })
  return { text: String((await response.json()).text ?? '').trim(), biased: keywords.length > 0 }
}

export function openAIPolisher(key, fetchImpl, { timeoutMs = POLISH_WAIT_MS } = {}) {
  return { async polish(transcript, style, terms) {
    try {
      return await openAIText({ key, fetchImpl, instructions: textPrompt(style), input: polishInput(transcript, terms), signal: AbortSignal.timeout(timeoutMs) })
    } catch (error) {
      const out = new PolishError(error.message.startsWith('OpenAI') ? error.message : 'OpenAI did not answer the cleanup request.')
      if (error?.healthMiss) out.healthMiss = true
      if (error?.status) out.status = error.status
      throw out
    }
  } }
}
