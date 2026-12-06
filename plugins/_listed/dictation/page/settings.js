import { recordMinutes, VOCABULARY_MAX_TERMS } from './dictate.js'

export const DICTATION_STYLES = ['said', 'clean', 'rewrite']
// Preferences saved before Dictation 1.3.0 used `polish: 'off' | 'light' | 'full'`.
const LEGACY_STYLES = Object.freeze({ off: 'said', light: 'clean', full: 'rewrite' })

// What an unset or unreadable setting is: the recorded take, five minutes,
// the system's own microphone, Clean style, no old terms.
export const DICTATION_DEFAULTS = Object.freeze({ mode: 'record', maxMinutes: 5, deviceId: null, style: 'clean', terms: [] })

export function dictationStyle(value) {
  if (DICTATION_STYLES.includes(value)) return value
  if (Object.hasOwn(LEGACY_STYLES, value)) return LEGACY_STYLES[value]
  return DICTATION_DEFAULTS.style
}

export function dictationSettings(held) {
  const value = held && typeof held === 'object' ? held : {}
  return {
    mode: value.mode === 'browser' ? 'browser' : 'record',
    maxMinutes: recordMinutes(value.maxMinutes),
    deviceId: typeof value.deviceId === 'string' && value.deviceId !== '' ? value.deviceId : null,
    style: dictationStyle(value.style ?? value.polish),
    terms: Array.isArray(value.terms) ? value.terms.filter((t) => typeof t === 'string' && t.trim() !== '').slice(0, VOCABULARY_MAX_TERMS) : [],
  }
}

export function createPreferences(settings) {
  const held = settings.device('loam-ui.dictation', dictationSettings)
  return { get dictation() { return held.value }, set dictation(value) { held.value = value } }
}
