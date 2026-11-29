# App actions: Refresh

Chromium captures of the embedded app viewer's **App actions** menu before and
after adding **Refresh** above **Open in browser** and **Copy link**. Viewport
sizes are 390 × 844 and 1440 × 900, at 100% interface size, in light and dark
mode.

| View | Before | After |
| --- | --- | --- |
| 390 light | [Before](before-menu-390-light.png) | [After](after-menu-390-light.png) |
| 390 dark | [Before](before-menu-390-dark.png) | [After](after-menu-390-dark.png) |
| 1440 light | [Before](before-menu-1440-light.png) | [After](after-menu-1440-light.png) |
| 1440 dark | [Before](before-menu-1440-dark.png) | [After](after-menu-1440-dark.png) |
| 1440 side panel, light | [Before](before-side-menu-1440-light.png) | [After](after-side-menu-1440-light.png) |
| 1440 side panel, dark | [Before](before-side-menu-1440-dark.png) | [After](after-side-menu-1440-dark.png) |

`test/app-refresh-browser.mjs` verifies that:
- **Refresh** appears first in App actions and closes the menu immediately.
- Same-origin embedded apps reload in place, preserving an in-app sub-route
  without reloading the parent shell or altering panel Back history.
- Cross-origin embedded apps remount cleanly by key with zero page or console
  errors.
- Waking / unavailable plugin states retry cleanly on Refresh.
- Side-panel Refresh reloads only the side iframe while leaving the main panel
  untouched, and main-panel Refresh leaves an open side chat untouched.

Run `node test/app-refresh-browser.mjs` with `LOAM_PLAYWRIGHT` pointing to an
installed Playwright module and `LOAM_CHROME` to a Chromium executable. Set
`APP_REFRESH_EVIDENCE` to save screenshots.
