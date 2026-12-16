---
id: dictation
name: Dictation
version: 1.4.0
author: Loam contributors
api: 0
default_on: false
kind: [extension]
description: "Talk instead of typing: say it, and tidy words land in your draft."
screenshots:
  - {src: assets/shots/dictation-recording.webp, src_dark: assets/shots/dictation-recording-dark.webp, caption: "Press the mic and talk. Take your time; it listens."}
  - {src: assets/shots/dictation-landed.webp, src_dark: assets/shots/dictation-landed-dark.webp, caption: "Your words land in the draft, tidied. Sending is still yours."}
  - {src: assets/shots/dictation-style.webp, src_dark: assets/shots/dictation-style-dark.webp, caption: "Choose your style: As I said it, Clean, or Rewrite."}
  - {src: assets/shots/dictation-guide.webp, src_dark: assets/shots/dictation-guide-dark.webp, caption: "Add one shared Gemini key in Settings."}
icon: assets/icon.webp
places: [composer.tool, settings.section, app.overlay]
keys:
  - provider: google
    optional: true
    why: Transcribes and tidies what you record
  - provider: openai
    optional: true
    why: Transcribes recordings and tidies the words when there is no Google key
overrides: []
contributes: {"settings.entry":[{"key":"gemini-suggestion","label":"Gemini key suggestion","choices":["available","hidden"],"default":"available","labels":{"available":"Offer after dictation","hidden":"Keep hidden"},"advanced":true}],"web.shortcut":[{"id":"talk","name":"Talk","short_name":"Talk","description":"Open Loam and start dictating","icon":"assets/shortcut-talk.svg"}]}
touches:
  network:
    - host: api.openai.com
      why: Transcribes recordings and tidies the words with the OpenAI key when there is no Google key
    - host: generativelanguage.googleapis.com
      why: Sends recorded microphone audio from its own server for transcription and cleanup
    - host: browser-managed
      why: Live mode uses the browser vendor's recognition service; its endpoint is chosen by the browser
  record: read
  memory: none
  server: true
server:
  run: node server/main.js
---

## How to use it

Press the microphone in the composer or Files and speak. Press ✓ to keep the words. With no key, As you speak uses your browser’s recognition. Browser support varies. Record first and Style use a server key.

When Loam is installed to your home screen or desktop, long-press Loam’s icon and choose **Talk** to open straight into dictation. Choose where **Talk** opens in **Settings › Shortcuts** (a new thread with your default agent, a chosen agent, an existing thread, today’s daily note, or a new note).

In Settings › Plugins › Dictation, choose Record first to pick a Style (**As I said it**, **Clean**, or **Rewrite**) and create or open your Names and terms note in Files. Add one name or term per line. Each recording reads the note fresh and sends the terms with the take. Earlier saved Polish preferences migrate automatically (Off → As I said it, Light → Clean, Full → Rewrite). As you speak uses browser recognition without Style or the terms note.

## What you need, and what leaves your server

Loam uses a Google key first, then an OpenAI key, then the browser. A provider error stays with that provider. With Google, Record first runs in a single Gemini Flash pass (`store: false`) with your chosen style and full terms list; if Flash is too slow, errs, or answers instead of transcribing, the server automatically falls back to Gemini verbatim transcription using your vocabulary (up to 1,000 terms) and your browser’s language tag. After a slow or failed Flash take, the next take runs verbatim alongside Flash so a second miss adds no extra wait; after repeated misses, the server skips Flash for a cooldown window (15, 30, then 60 minutes) before probing again. With OpenAI, As I said it returns the transcript directly, while Clean and Rewrite run a guarded text pass (`store: false`) with the same repeated-miss cooldown. A one-off miss lands quietly as spoken; when cleanup is slow or refused repeatedly on Clean or Rewrite (for either Google or OpenAI), one dismissible message appears above the draft with choices to keep going as is, use a different key in Settings, or switch to Live where this browser supports it. Closing it keeps it closed across your devices until you change your key. The server keeps only a small timing and dismissal record (provider, key hash, model, miss count, cooldown time, last reason, and dismissal — no audio, words, or terms) in its private state folder so restarts remember it and replacing the key resets it immediately.

Open Settings › Plugins › Dictation to see the provider. After a browser take, the composer explains that it used browser speech and offers a free Gemini key for better results. Choose Don’t show again to dismiss the offer on all your devices. The guide remains available in Dictation preferences. To use the guide, sign in to Google AI Studio, create a key and paste it in the guide. Loam checks it and saves it in Settings › Connections › API keys for both plugins.

Eligible projects get a free quota without setting up billing. Google may use free-tier audio and text to improve its products. Check [availability](https://aistudio.google.com/docs/available-regions) and [your limits](https://aistudio.google.com/rate-limit).

## What it touches

Recording sends audio, vocabulary (from your terms note, your agent's and thread's names, and capitalized words from the last eight messages in the open conversation), chosen style, and your browser’s language tag to the selected provider. As you speak may use the browser vendor’s speech service.

Create terms note reads your owner and agent names to seed the note and writes the configured terms note in your vault when you press the button. Existing notes open in Files.
