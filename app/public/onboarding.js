import { h } from './ui.js'
import { providerDisplayName } from './providers.js'

// The runtime marks the starter thread. Its preset is the only content before
// the person's first reply; a used thread never sends someone back to setup.
export function untouchedHello(record) {
  return record?.thread?.hello === true && record.has_more === false
    && record.messages?.length > 0 && record.messages.every(m => m.preset === true)
}

export function welcomeScreen({ providers, signIn, continueWith, retry, error = '', checking = false }) {
  const choices = providers.filter(p => p && (p.sign_in || (Array.isArray(p.backends) && p.backends.length > 0)))
  const connected = providers.some(p => p && p.connected && (['claude-code', 'codex', 'antigravity', 'opencode'].includes(p.id) || p.sign_in || (Array.isArray(p.backends) && p.backends.length > 0)))
  const names = choices.length ? choices.map(p => p.name || providerDisplayName(p.id)) : ['Claude', 'ChatGPT', 'Gemini', 'OpenCode']
  const listed = names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} or ${names.at(-1)}`
  const hasKeyProvider = choices.some(p => !p.sign_in && Array.isArray(p.backends) && p.backends.length > 0)
  const introNote = hasKeyProvider
    ? `Connect ${listed} with your own account or API key. Choose one to start; you can add more in Settings later.`
    : `Use your own ${listed} account. Choose one to start; you can add more in Settings later.`
  return h('main', { class: 'welcome', key: 'welcome' }, h('div', { class: 'welcome-inner' },
    h('div', { class: 'welcome-mark', 'aria-hidden': 'true', text: '✳' }),
    h('p', { class: 'kicker', text: 'A little room for possibility' }),
    h('h1', { class: 'display', text: checking ? 'Making room for you…' : 'Welcome to Loam' }),
    checking ? h('p', { class: 'note', role: 'status', text: 'Getting your space ready.' }) : [
      h('p', { class: 'welcome-intro', text: 'Your agents are ready to meet you. First, connect an AI provider so they can talk with you.' }),
      h('p', { class: 'note', text: introNote }),
      h('div', { class: 'welcome-providers' }, choices.map(p => signIn.card(p, { onboarding: true }))),
      error ? h('p', { class: 'reason', role: 'alert', text: error }) : null,
      !choices.length ? h('button', { class: 'pillbtn', text: 'Try again', onclick: retry }) : null,
      h('div', { class: 'welcome-continue' }, h('button', { class: 'primary', disabled: !connected, text: 'Meet your first agent', onclick: continueWith }),
        h('p', { class: 'note', role: 'status', text: connected ? 'You’re connected. Let’s say hello.' : 'Connect one provider to continue.' }))]))
}

export const placesImage = '/three-places.svg'

// The three-places preset image stays supported for existing untouched Hello threads.
export function hasPlacesGreeting(message) {
  return message?.preset === true && message.text?.includes(`](${placesImage})`)
}

// Presets from the first-minute cohort onward (2026-11-20 three-places or later
// inline-visual overview) start phone users on Chats with Hello unread.
export function hasFirstMinuteGreeting(message) {
  return hasPlacesGreeting(message) || (message?.preset === true && /^ {0,3}(?:`{3,}|~{3,})visual\b/m.test(message.text ?? ''))
}

export function placesDiagram(alt) {
  const ns = 'http://www.w3.org/2000/svg'
  const svg = document.createElementNS(ns, 'svg')
  svg.setAttribute('class', 'hello-places')
  svg.setAttribute('viewBox', '0 0 360 184')
  svg.setAttribute('role', 'img')
  svg.setAttribute('aria-label', alt)
  const use = document.createElementNS(ns, 'use')
  use.setAttribute('href', placesImage + '#places')
  svg.append(use)
  return svg
}
