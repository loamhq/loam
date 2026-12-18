# Plugin update "Ask my agent" — browser captures

Captured by `app/test/plugin-update-ask-browser.mjs` in headless Chromium at phone (`390×844`) and desktop (`1440×900`), light and dark themes, against a loopback fixture with a held personal plugin update (`Field Notes` `1.0.5 → 1.0.6`).

## Journeys verified

1. **Activity › Waiting on you** (`activity-held-*.png`, `chat-draft-*.png`): clicking **Ask my agent** sends `PATCH /plugins/field-notes` (`{ review: "ask", version: "1.0.6", notify: false }`), closes Activity and clears modal history, switches to Chats, and opens a new thread with the attention persona (`Bryn`) pre-filled with the update-review draft (verified on first and repeat clicks; no phone tab bar inside chat; composer visible; Back returns cleanly to list).
2. **Settings › Plugins › Field Notes** (`settings-plugin-*.png`): clicking **Ask my agent** closes Settings cleanly, opens Chats with the pre-filled draft, and keeps Settings close/back clean on reopen.
3. **Settings › Market** (`market-sheet-*.png`): clicking **Ask my agent** on the personal-edited plugin sheet closes both the install sheet and Market overlay and opens Chats with the pre-filled draft.
4. **Error state & Keep my version** (`activity-error-*.png`): a failed `PATCH` renders a visible `role="alert"` message directly inside the `.activity-waiting-plugin` card without closing Activity; **Keep my version** clears the held card cleanly.
