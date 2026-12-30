# Dictation

<!-- loam:hero -->
**Talk instead of typing: say it, and tidy words land in your draft.**
<!-- /loam:hero -->

A plugin for [Loam](https://github.com/loamhq/loam). Press the microphone,
speak, and your words land in the draft in the style you chose. Sending the
message or saving the file is still yours to do.

<!-- loam:gallery -->
![Press the mic and talk. Take your time; it listens](assets/shots/dictation-recording.webp)
*Press the mic and talk. Take your time; it listens.*

![Your words land in the draft, tidied. Sending is still yours](assets/shots/dictation-landed.webp)
*Your words land in the draft, tidied. Sending is still yours.*

![Choose your style: As I said it, Clean, or Rewrite](assets/shots/dictation-style.webp)
*Choose your style: As I said it, Clean, or Rewrite.*

![Add one shared Gemini key in Settings](assets/shots/dictation-guide.webp)
*Add one shared Gemini key in Settings.*
<!-- /loam:gallery -->

## What you can do

- **Talk anywhere you type**: the composer, the bigger editor, and notes in
  Files.
- **Long-press Loam’s icon to Talk**: jump straight into recording from your
  home screen or desktop, and pick where **Talk** opens in **Settings ›
  Shortcuts** (a new thread with your default agent, a chosen agent, an
  existing thread, today’s daily note, or a new note).
- **Pick your style.** *As I said it* keeps your words in your order with
  punctuation and listed spellings, dropping only *um*, *uh* and *er*. *Clean*
  (the default) drops fillers, repeats and false starts and applies inline
  self-corrections while keeping remarks that change your conclusion (like
  *"actually never mind, leave it"*). *Rewrite* smooths phrasing into clear
  sentences, short paragraphs and Markdown lists without dropping points or
  adding anything new.
- **Fast with a safety net.** With Google, Record first runs in a single Gemini
  Flash pass with your terms right in the prompt. If Flash takes longer than
  its take-length ceiling, errs, or replies instead of transcribing, the server
  falls back automatically to Gemini verbatim transcription. After one slow or
  failed Flash take, the next take runs verbatim alongside Flash so a second
  miss adds no extra wait; after repeated misses, the server rests Flash for a
  cooldown window (15, 30, then 60 minutes) and goes straight to verbatim until
  it probes again (resetting right away if you change your key). OpenAI's
  cleanup pass uses the same cooldown after repeated slow or refused takes. A
  one-off miss lands quietly as spoken; when cleanup is slow or refused
  repeatedly on *Clean* or *Rewrite*, one dismissible message appears above the
  draft so you can keep going as is, switch keys in Settings, or switch to Live
  where your browser supports it (staying closed across devices until you
  change your key).
- **Be understood.** It knows the names of your agents and threads, capitalized
  words from the last eight messages in the open conversation, and the terms in
  your dictation terms note with Record first. Create or open the note from
  Names and terms in Dictation settings and add one name or term per line.
- **Record first, or watch it write as you speak.** Record first (the
  default) with a server key records the whole take, then returns it in your
  chosen style. As you speak uses your browser's own speech recognition and
  writes while you talk.

## How to use it

Press the microphone in the composer or Files and speak. Press ✓ to keep the
words. With no key, As you speak uses your browser’s recognition. Browser
support varies. Record first and Style use a server key.

Open Settings › Plugins › Dictation to see the provider. When the plugin is
using this browser, follow the free Gemini key link, sign in to Google AI
Studio, create a key and paste it in the guide. Loam checks it and saves it in
Settings › Connections › API keys for both plugins.

## What you need, and what leaves your server

Loam uses a Google key first, then an OpenAI key, then the browser. A provider
error stays with that provider. With Google, Record first sends your audio and
full terms list in one Gemini Flash request (`gemini-3.8-flash`, `store: false`);
if the fallback runs, it sends your audio, up to 1,000 terms, and your browser’s
language tag to `gemini-transcribe-1` in verbatim mode. With OpenAI, Record
first sends your audio and terms to `gpt-transcribe`; *As I said it* returns
that transcript directly, while *Clean* and *Rewrite* run a guarded text pass on
`gpt-6-luna` (`store: false`). As you speak may send audio to the browser vendor.

Eligible projects can use Google’s free quota without setting up billing. Google
may use free-tier inputs and outputs to improve its products. Quotas vary by
project and model. Google restricts API use to eligible regions and
professional or business development. Serving users in the EEA, Switzerland or
the UK requires paid services. [Google terms](https://aistudio.google.com/docs/terms) · [Available regions](https://aistudio.google.com/docs/available-regions) · [Project limits](https://aistudio.google.com/rate-limit)

---

Version 1.4.2 moves the Google verbatim transcription fallback from
`gemini-3.5-transcribe` to `gemini-transcribe-1`. No new permissions, keys, or
network hosts are added.

Version 1.4.0 adds the **Talk** app shortcut (`contributes["web.shortcut"]`)
with a custom icon so you can long-press Loam’s installed icon and jump
straight into dictation, plus a **Talk shortcut** target picker in **Settings ›
Shortcuts** (synced across devices via Loam’s plugin state). No new
permissions, keys, or network hosts are added.

Version 1.3.3 replaces the per-take fallback line with one dismissible slow-key
message above the draft once cleanup has been slow or refused repeatedly (on
either Google or OpenAI) while using *Clean* or *Rewrite*: one-off misses land
quietly as spoken, the message offers quiet choices to keep going as is, open
the active key in Settings, or switch to Live where supported, and closing it
persists across devices in the plugin's private state folder until the key
changes. No new permissions, keys, or network hosts are added.

Version 1.3.2 matches the processing label to the chosen style (*Transcribing…*,
*Cleaning…*, *Rewriting…*), stops slow or unavailable Google keys from waiting
on Gemini Flash take after take (hedging after one miss and cooling down for
15, 30, then 60 minutes after repeated misses, remembered in the plugin's
private state folder and reset when the key changes), shows a quiet plain line
when *Clean* or *Rewrite* could not run, and reports *"Your microphone picked up
no sound"* when an empty take had completely flat input levels. No new
permissions, keys, or network hosts are added.

Version 1.3 replaces the two-pass Google smart transcription + Off/Light/Full
polish with a single Gemini Flash pass and three styles (*As I said it*, *Clean*,
*Rewrite*), migrating saved preferences automatically (*Off* → *As I said it*,
*Light* → *Clean*, *Full* → *Rewrite*). No new permissions, keys, or network
hosts are added.

Version 1.2 adds an optional OpenAI key and a connection to `api.openai.com`.
Loam asks you to review that access when updating from 1.1 or earlier.

## Technical details

### What it touches

- **api.openai.com** handles audio, vocabulary and (for Clean and Rewrite) text
  cleanup when OpenAI is selected.
- **Your microphone**, only while you are recording. Turning the plugin off
  releases it.
- **generativelanguage.googleapis.com** when Google is selected: a recorded take,
  your terms, and (on verbatim fallback) your browser’s language tag go there
  from this plugin's own server on your Loam, which holds the key.
- **Your browser's recognition service**, in As you speak only.
- **Conversation records, read only**: your agents' and threads' names, plus
  capitalized words from the last eight messages in the open conversation, to
  bias what it hears (and your owner and agent names when you click **Create
  terms note**). It never sends a message for you.

### Settings

When dictation uses browser speech, the composer offers a free Gemini key
for better results. Choose **Don’t show again** to dismiss the offer across
devices. The key guide stays in Dictation preferences.

Settings › Plugins › Dictation keeps your mode in this browser. Record first
also shows **Style** (*As I said it*, *Clean*, *Rewrite*; default *Clean*), the
longest recording (1 to 15 minutes, 5 by default), microphone selection, and
Names and terms. Your device keeps its recording choices when you switch modes
or turn the plugin off. Record first reads the terms note fresh for every take
and sends terms in the multipart request body (no HTTP header size cap).

The Google one-pass model defaults to `gemini-3.8-flash` and can be overridden
on the server with `DICTATION_MODEL` (or `DICTATION_POLISH_MODEL`). The Flash
fallback timeout scales with audio size (`6 s` floor + `12 s/min`, up to `5 min`)
and can be overridden with `DICTATION_FLASH_TIMEOUT_MS`. Repeated cleanup misses
(Google or OpenAI) cool down for 15, 30, then 60 minutes (base overridable with
`DICTATION_FLASH_COOLDOWN_MS`), stored as `flash-health.json` in the plugin's
private state folder (`LOAM_PLUGIN_PRIVATE`, containing only the provider, a
non-reversible key hash, model name, miss count, cooldown timestamp, last
reason, and slow-key dismissal flag — never audio, words, or terms) so idle
restarts remember it across devices and changing your key resets it immediately.

### Install from the Market

Open Settings › Market and search for **Dictation**. The listing links to the
maker’s repository and shows the exact version available.

### For builders

[PLUGIN.md](PLUGIN.md) is its manifest. Plain ES modules with no build step
and no dependency: `page/main.js` registers the composer's tools and the
settings section through Loam's plugin interface (API 0), and
`page/engine.js` is the recorder and its states. `server/` is its own small
server (Node's standard library), which Loam runs while the plugin is on and
reaches at `/x/dictation/`: `POST transcribe` takes a multipart take (`audio`,
`terms`, `style`, optional `language`; legacy `polish` accepted) and answers
the words, `GET terms` reads your vault's terms note, `GET status` reports the active
provider and slow-key notice state, `POST slow-key/dismiss` persists dismissing
the slow-key message for the active key, and `GET up` answers liveness. It holds the key; the page
holds none. Needs Loam 0.2.3 or later. Loam's own repository runs this plugin's
tests against its copy in `plugins/_listed/dictation/`. The pictures are from
Loam's demo world (`app/tools/capture-plugin-shots.mjs`).

## License

Under the AGPL-3.0 ([LICENSE](LICENSE)), as Loam is.
