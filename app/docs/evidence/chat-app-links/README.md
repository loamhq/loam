# Chat links to plugin apps, in-app routes, and Account email copy

Chromium captures at 390 × 844 (phone) and 1440 × 900 (desktop), in light and
dark modes, comparing before and after:

1. **Chat links to `/x/<plugin-id>/…`**: before, `safeHref()` in
   `public/markdown.js` rejected `/x/*` and fell through to `fileRef()` →
   `/api/files/resolve`, showing the error banner `outside Files’ roots`. After,
   same-origin `/x/<plugin-id>/…` links (including bare `/x/<id>`, sub-paths,
   query strings, fragments, and full same-origin URLs) open inside Loam’s shell
   — in the side panel beside the chat on desktop and full-screen via
   `/apps?url=…` on phone — firing `POST /api/apps/open` with the catalog’s
   canonical root URL. Links to uninstalled plugin IDs show
   `This app isn’t installed on this Loam.` inside the app viewer rather than a
   Files error.
2. **Other in-app links** (`/settings/…`, `/?modal=settings…`, `/activity`,
   `/?modal=activity`, `/?screen=activity`, `/market/…`, `/?modal=market…`,
   `/?chats=archived`, `/?screen=plugin:…`) are accepted by `safeHref()` and open
   in-app without hitting Files or reloading the page.
3. **Settings › Account › Email the makers**: keeps the `mailto:` link on the
   address and adds a 44 px **Copy** button (`icon.copy` → `icon.check` +
   `Copied`) in the same row.

## Plugin app link tapped in chat (390 & 1440)

| View | Before (Files error) | After (App open) | After (Uninstalled ID) |
| --- | --- | --- | --- |
| 390 light | [Before](before-app-tap-390-light.png) | [After](after-app-open-390-light.png) | [Missing](after-app-missing-390-light.png) |
| 390 dark | [Before](before-app-tap-390-dark.png) | [After](after-app-open-390-dark.png) | [Missing](after-app-missing-390-dark.png) |
| 1440 light | [Before](before-app-tap-1440-light.png) | [After](after-app-open-1440-light.png) | [Missing](after-app-missing-1440-light.png) |
| 1440 dark | [Before](before-app-tap-1440-dark.png) | [After](after-app-open-1440-dark.png) | [Missing](after-app-missing-1440-dark.png) |

## Settings › Account › Email the makers

| View | Before | After | Copied |
| --- | --- | --- | --- |
| 390 light | [Before](before-account-390-light-end.png) | [After](account-own-390-light-end.png) | [Copied](account-own-390-light-copied.png) |
| 390 dark | [Before](before-account-390-dark-end.png) | [After](account-own-390-dark-end.png) | [Copied](account-own-390-dark-copied.png) |
| 1440 light | [Before](before-account-1440-light-end.png) | [After](account-own-1440-light-end.png) | [Copied](account-own-1440-light-copied.png) |
| 1440 dark | [Before](before-account-1440-dark-end.png) | [After](account-own-1440-dark-end.png) | [Copied](account-own-1440-dark-copied.png) |

Run `node test/chat-app-links-browser.mjs` and `node test/account-browser.mjs`
with `LOAM_PLAYWRIGHT` and `LOAM_CHROME` set.
