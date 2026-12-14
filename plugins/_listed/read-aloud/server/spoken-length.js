import { numberWords } from '../page/speakable.js'

const SYMBOLS = { '%': 1, '×': 1, '+': 1, '÷': 2, '=': 1, '&': 1, '/': 1, '@': 1, '<': 2, '>': 2, '<=': 5, '>=': 5, '!=': 3, '°': 1 }
const CJK_RE = /^[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]+$/u
const LATIN_RE = /^[\p{Script=Latin}\p{M}]+(?:['’][\p{Script=Latin}\p{M}]+)*$/u
const TOKEN_RE = /\p{L}[\p{L}\p{M}]*(?:['’]\p{L}[\p{L}\p{M}]*)*|\d+(?:\.\d+)?|<=|>=|!=|[%×+÷=&/@<>°]/gu

// Word equivalents for the text handed to TTS, not the source markdown.
// This estimates pronunciation; it never rewrites the transcript or learns
// from a generation that has not independently been checked for fidelity.
//
// Calibrated so ordinary English prose (~1.4 syllables/word with sparse
// punctuation) stays near 1.0 word-equivalent per word, while dense
// multisyllabic catalogs and heavily punctuated lists expand to match the
// syllables and spoken pauses they actually take.
export function spokenWords(text) {
  const raw = String(text ?? '').normalize('NFC')
  const expanded = raw
    .replace(/([\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}])([^\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}\s])/gu, '$1 $2')
    .replace(/([^\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}\s])([\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}])/gu, '$1 $2')
    .replace(/([\p{Ll}\d])([\p{Lu}])/gu, '$1 $2')
    .replace(/(\p{Lu})(\p{Lu}\p{Ll})/gu, '$1 $2')
    .replace(/(?<=\d),(?=\d{3}\b)/g, '')
  const tokens = expanded.match(TOKEN_RE) ?? []
  if (!tokens.length) return 0
  let sum = 0
  for (const token of tokens) {
    if (/^\d/.test(token)) {
      sum += numericWords(token)
    } else if (/^[A-Z]{2,6}$/.test(token) || /^(?:api|sdk|cli|cpu|gpu|http|https|sql|uuid)$/i.test(token)) {
      sum += token.length
    } else if (token in SYMBOLS) {
      sum += SYMBOLS[token]
    } else if (CJK_RE.test(token)) {
      // CJK runs have no spaces; each character is ~1–2 syllables (~0.75 word-equivalents).
      sum += token.length * 0.75
    } else if (LATIN_RE.test(token)) {
      sum += 0.45 + latinSyllables(token) * 0.35
    } else {
      // Other non-Latin scripts (Cyrillic, Greek, Arabic, Devanagari, etc.):
      // scale gently by character length around an average 5-character word (~1.0).
      sum += Math.max(0.8, 0.55 + token.length * 0.09)
    }
  }
  sum += punctuationPauses(raw)
  return Math.max(1, Math.round(sum))
}

function latinSyllables(word) {
  const parts = word.toLowerCase().split(/['’]/).filter(Boolean)
  let total = 0
  for (let i = 0; i < parts.length; i++) {
    const rawPart = parts[i]
    const p = rawPart.normalize('NFD').replace(/\p{M}/gu, '').replace(/[^a-z]/g, '')
    if (!p) continue
    // Contraction tails ('s, 'd, 'm, 're, 've, 'll) do not add a syllable;
    // n't adds one after a consonant (couldn't, didn't) but not in don't/can't.
    if (i > 0 && /^(?:s|d|m|re|ve|ll)$/.test(p)) continue
    if (i > 0 && p === 't' && i === parts.length - 1) {
      const prev = parts[i - 1].normalize('NFD').replace(/\p{M}/gu, '').replace(/[^a-z]/g, '')
      if (/[^aeiouy]n$/.test(prev)) total += 1
      continue
    }
    if (p.length <= 3) { total += 1; continue }
    let s = p
    // Keep accented final e (café, résumé) as pronounced; drop silent ASCII -e/-es/-ed.
    if (!/[éèêë]$/.test(rawPart)) {
      s = s.replace(/(?:[^laeiouy]es|[^td]ed|[^laeiouy]e)$/, '')
    }
    s = s.replace(/^y/, '')
    const groups = s.match(/[aeiouy]{1,2}/g)
    let n = groups ? groups.length : 1
    // Count common two-syllable vowel hiatuses (e.g. radio, studio, annual, triumph).
    const hiatus = s.match(/(?:[^cstg]i[ao]|ua|uo|iu)/g)
    if (hiatus) n += hiatus.length
    total += Math.max(1, n)
  }
  return Math.max(1, total)
}

function punctuationPauses(raw) {
  // Exclude trailing punctuation at the end of a chunk so short utterances
  // and chunk endings are not padded for pauses not followed by speech.
  const interior = raw.trim().replace(/[.!?…:;,—–、，。！？；："'”’)\]\s]+$/, '')
  if (!interior) return 0
  // Spaced scripts pause only before whitespace (avoiding false pauses inside
  // filenames like app.js, numbers like 3.14 / 1,234, or times like 12:30);
  // CJK punctuation pauses without spaces.
  const commas = (interior.match(/[,;](?=["'”’)\]]*\s)|[、，；]/g) ?? []).length
  const stops = (interior.match(/(?:[.!?…]+|:)(?=["'”’)\]]*\s)|[。！？：]+/g) ?? []).length
  const dashes = (interior.match(/—|(?<!\d)–(?!\d)|(?<=\s)-(?=\s)/g) ?? []).length
  const paras = (interior.match(/\n{2,}/g) ?? []).length
  return commas * 0.45 + stops * 0.60 + dashes * 0.40 + paras * 0.60
}

function numericWords(token) {
  const [whole, decimal] = token.split('.')
  // Versions/serials with leading zeroes are usually read digit by digit.
  const integer = /^0\d/.test(whole) || whole.length > 9
    ? whole.length : cardinalWords(Number(whole))
  return integer + (decimal === undefined ? 0 : 1 + decimal.length)
}

function cardinalWords(n) {
  if (n < 1000) return numberWords(n).replace(/\band\b/g, '').trim().split(/[\s-]+/).filter(Boolean).length
  const scale = n < 1_000_000 ? 1000 : 1_000_000
  const rest = n % scale
  return cardinalWords(Math.floor(n / scale)) + 1 + (rest ? (rest < 100 ? 1 : 0) + cardinalWords(rest) : 0)
}
