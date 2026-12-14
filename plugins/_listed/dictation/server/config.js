// Every knob Dictation's server has, from its environment. Loam starts the
// server with its own variables (`LOAM_PLUGIN_*`, `PORT`); `GEMINI_API_URL`,
// `DICTATION_MODEL` (or `DICTATION_POLISH_MODEL`), `DICTATION_FLASH_TIMEOUT_MS`,
// `DICTATION_FLASH_COOLDOWN_MS` and `DICTATION_TERMS` are for a test or a box
// that wants to override one.

import path from 'node:path'
import { DEFAULT_FLASH_MODEL } from './polish.js'

export function readConfig(env = process.env) {
  const privateDir = (env.LOAM_PLUGIN_PRIVATE ?? '').trim()
  const flashModel = (env.DICTATION_MODEL ?? '').trim() || (env.DICTATION_POLISH_MODEL ?? '').trim() || DEFAULT_FLASH_MODEL
  const rawFlashTimeout = Number.parseInt((env.DICTATION_FLASH_TIMEOUT_MS ?? '').trim(), 10)
  const rawFlashCooldown = Number.parseInt((env.DICTATION_FLASH_COOLDOWN_MS ?? '').trim(), 10)
  return {
    port: Number.parseInt(env.PORT ?? env.LOAM_PLUGIN_PORT ?? '0', 10) || 0,
    geminiUrl: (env.GEMINI_API_URL ?? 'https://generativelanguage.googleapis.com').trim().replace(/\/+$/, ''),
    // Primary one-pass Gemini Flash model (`DICTATION_MODEL` or `DICTATION_POLISH_MODEL`).
    flashModel,
    polishModel: flashModel,
    // Optional fixed ceiling (ms) for Flash before falling back to verbatim.
    // Unset uses `flashTimeoutMs(bytes)`, which scales with take length.
    flashTimeoutMs: Number.isFinite(rawFlashTimeout) && rawFlashTimeout > 0 ? rawFlashTimeout : null,
    // Optional base cooldown (ms) after repeated Flash misses before probing again.
    flashCooldownMs: Number.isFinite(rawFlashCooldown) && rawFlashCooldown > 0 ? rawFlashCooldown : null,
    privateDir: privateDir || null,
    logLevel: (env.LOG_LEVEL ?? '').trim().toLowerCase() || 'info',
    keysFile: (env.LOAM_PLUGIN_KEYS ?? '').trim() || (privateDir ? path.join(privateDir, 'keys.env') : ''),
    terms: termsNote(env),
  }
}

// The one note of names and terms that biases dictation: `Dictation terms.md`
// in the vault's system folder. Loam tells a plugin's server its own vault
// folder, `<system>/Loam/data/<id>`, as a vault-relative path (`LOAM_VAULT_DATA`)
// and as a host path (`LOAM_VAULT_DATA_DIR`); the vault and its system folder
// are read off the two. `DICTATION_TERMS` names another file outright (a test).
// No request can name a file: the route serves this path and nothing else.
export function termsNote(env = process.env) {
  const named = (env.DICTATION_TERMS ?? '').trim()
  const rel = (env.LOAM_VAULT_DATA ?? '').trim().replace(/^\/+|\/+$/g, '')
  const abs = (env.LOAM_VAULT_DATA_DIR ?? '').trim().replace(/\/+$/, '')
  let vault = (env.LOAM_VAULT ?? '').trim().replace(/\/+$/, '') || null
  if (!vault && rel && abs.endsWith(`/${rel}`)) vault = abs.slice(0, -(rel.length + 1))
  const system = /^(.+?)\/Loam\/data\/[^/]+$/.exec(rel)?.[1] ?? null
  if (named) return { file: path.resolve(named), vault }
  if (!vault || !system) return { file: null, vault }
  return { file: path.join(vault, system, 'Dictation terms.md'), vault }
}
