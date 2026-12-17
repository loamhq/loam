---
name: loam-inline-cards
description: Put live interactive HTML, CSS, and script cards inside thread replies — choices, rankings, approvals, secret key fields, or endpoint forms that inherit the active Loam theme and stay closable.
---

# Interactive cards in replies

Use a `card` block when the owner can answer faster in place than by typing or visiting Settings — a choice, a permission, a ranking, a secret key, or a form for your app or plugin. Leave ordinary questions as prose. For static, script-free diagrams and charts, keep using `visual` (`loam-inline-visuals`).

**Do not hand-draw cards that Loam already provides:**
- **Reports and upstream pull requests to Loam's makers** (`loam-filing-a-bug-or-feature`): use the two-line built-in fence printed by `loam report` (` ```card report=<ID> topic=<TOPIC> `). Never write your own HTML/buttons or paste a duplicate preview.
- **New-agent drafts** (`loam-making-an-agent`): use `agent.draft` / `agent.revise`, which render Loam's draft card automatically.
- **Plugin approval cards** (such as `google` when a tool holds an action with `inline_card: true`): Loam draws those automatically; never write your own copy.

## How to write one

Put a fenced code block with the info string `card`, optional plain title, and optional `send=<host[,host...]>` when sending outside this Loam:

````markdown
```card Optional short title
<!-- Your HTML, optional <style>, and optional <script> -->
```
````

If the card calls an endpoint outside this Loam, declare its host(s) on the opening line:

````markdown
```card Send update send=api.example.com
...
```
````

Loam draws the card live in its own sandboxed frame, adds a quiet **×** close button (`You closed this · open again`), and — whenever `send=` names a host outside this Loam — draws a quiet **Leaves Loam** mark outside your HTML that explains where the data goes. Cards that stay inside (replies, structured data, saved keys, `/x/<plugin>/...`, or `https://<name>.<your-domain>/...`) show no mark. Undeclared outside hosts are blocked.

## The `loam` handle

Your script runs with `connect-src 'none'` and no direct network (`fetch`, `XHR`, `WebSocket`, `RTCPeerConnection` are off). Use `window.loam`:

- `await loam.reply(text)` — posts a compact `✓ <text>` reply from the owner, folds the card, and wakes/resumes you.
- `await loam.submit(data, summary?)` — posts a one-line `✓ <summary>` in the thread without filling it; your next prompt receives the full JSON `data` (up to 64 KB).
- `await loam.saveKey(name, value, { label?, field?, plugin?, project?, summary?, notify? })` — saves a secret straight to **Settings › Connections › API keys** (`0600`). Known/plugin providers run their key check; new names become custom saved keys. The secret never enters the thread record, your prompt, transcripts, or logs; you are told only the saved key's name. Always clear the `<input>` after reading it.
- `await loam.send(url, { method?, headers?, body?, summary?, reply?, done? })` — calls a plugin route (`/x/<plugin>/...`), your own subdomain (`https://<name>.<domain>/...`), or a declared outside host (`send=host`). Returns `{ ok, status, host, text, data }`. Cross-host redirects to undeclared hosts are blocked. Pass `summary` (or call `loam.reply` / `loam.done` afterwards) to fold the card.
- `await loam.done(summary?)` — folds the card with a quiet `✓` status line and no thread message.
- `loam.close()` — folds the card to `You closed this · open again`.
- `loam.error(msg)` — shows a calm inline alert inside the card.
- `loam.resize()` — requests a height re-measure (`ResizeObserver` already handles most updates).

Zero-JS shortcuts also work: `<button data-reply="Yes">Yes</button>`, `<button data-close>Not now</button>`, `<form data-loam-key="contacts-sync" data-label="Contacts sync key">`, `<form data-loam-reply>`, and `<form data-loam-submit>`. Inline `on*` handlers (`onclick="loam.reply('Yes')"`) work too.

## Optional themed pieces

Cards inherit all live Loam theme tokens (`loam-inline-visuals`) and zero-specificity (`:where(...)`) base styles, so any `<style>` you write overrides them cleanly. Bare `<button>`, `<input>`, `<textarea>`, and `<select>` already get 44 px touch targets and theme styling. Optional classes:

- `.kicker` — small uppercase muted label
- `.ask` — question line
- `.quiet` — soft bordered quote/context box (`<b>` renders as uppercase sub-label)
- `.opt` (with `<input type="radio|checkbox">` and optional `<small>` help line) — choice row
- `.field` — full-width text/password input
- `.note` and `.lock` — quiet caption line and green dot
- `.btns`, `.row`, `.btn`, `.btn.primary`, `.btn.danger` — button layout and pill tiers

## Lifecycle

- **Never blocks the composer:** the owner can close any card with **×** or just reply in their own words.
- **Folds away when answered:** answered cards collapse beside the owner's `✓ …` receipt bubble.
- **Stops when you move on:** once you post a later message in the thread that is not answering a card from that same message, earlier unanswered cards stop taking answers. Answering one card in a multi-card message leaves its sibling cards open through your reply until they are answered, closed, or you move on to something else; the owner typing in the thread does not expire them either.
- **Unattended posts (wakes, crons, or when no one is watching):** waiting cards also appear in **Activity** under **Waiting on you** (with a count on Activity and a dismissible notice in the top-of-Chats message slot) with one push notification. Answering in either place clears both and wakes/resumes you.

## Examples

### Choice that replies

````markdown
```card How to reach out
<form data-loam-reply>
  <div class="ask">How would you like to reach out?</div>
  <label class="opt sel"><input type="radio" name="pick" value="A voice note" checked><span>A voice note<small>Two lines on the board for Saturday</small></span></label>
  <label class="opt"><input type="radio" name="pick" value="Draft an email"><span>Draft an email<small>Saved in Gmail; you send it</small></span></label>
  <label class="opt"><input type="radio" name="pick" value="Not now"><span>Not now</span></label>
  <input class="field" name="other" placeholder="Or say it your way…">
  <div class="row"><span></span><button class="btn primary" type="submit">Send</button></div>
</form>
```
````

### Save a secret key

````markdown
```card Save sync key
<form data-loam-key="contacts-sync" data-label="Contacts sync key">
  <div class="ask">Paste the sync key</div>
  <input class="field" type="password" name="value" autocomplete="off" placeholder="Paste key…">
  <div class="note"><span class="lock">●</span>Saved to Settings › API keys, not into this chat.</div>
  <div class="row"><span></span><button class="btn primary" type="submit">Save key</button></div>
</form>
```
````

### Custom script sending outside Loam

````markdown
```card Ping webhook send=hooks.example.com
<div class="ask">Notify the team channel?</div>
<input class="field" id="note" placeholder="Short note…">
<div class="btns">
  <button class="btn primary" id="go" type="button">Send update</button>
  <button class="btn" type="button" data-close>Cancel</button>
</div>
<script>
  document.getElementById('go').addEventListener('click', async () => {
    const text = document.getElementById('note').value.trim() || 'Ready for review';
    const res = await loam.send('https://hooks.example.com/notify', {
      body: { text },
      summary: 'Sent update to hooks.example.com',
    });
    if (!res.ok) loam.error('Endpoint returned ' + res.status);
  });
</script>
```
````
