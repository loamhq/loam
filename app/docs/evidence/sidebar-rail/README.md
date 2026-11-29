# Desktop: Show sidebar control in the left rail

Chromium captures before and after moving the desktop **Show sidebar** control
from the main pane header into the left rail (above Activity and Settings, as a
keyed `.railround` icon button). Viewports are 1180 × 900, 1440 × 900,
1920 × 900, and 390 × 844 (phone unchanged) at 100% interface size, in light and
dark modes.

## Sidebar hidden (thread with Back arrow)

| View | Before | After |
| --- | --- | --- |
| 1180 light | [Before](before-hidden-1180-light.png) | [After](after-hidden-1180-light.png) |
| 1180 dark | [Before](before-hidden-1180-dark.png) | [After](after-hidden-1180-dark.png) |
| 1440 light | [Before](before-hidden-1440-light.png) | [After](after-hidden-1440-light.png) |
| 1440 dark | [Before](before-hidden-1440-dark.png) | [After](after-hidden-1440-dark.png) |
| 1920 light | [Before](before-hidden-1920-light.png) | [After](after-hidden-1920-light.png) |
| 1920 dark | [Before](before-hidden-1920-dark.png) | [After](after-hidden-1920-dark.png) |

## Side panel open (auto-tuck below 1700, manual hide at 1920)

| View | Before | After | Revealed from rail |
| --- | --- | --- | --- |
| 1180 light | [Before](before-autotuck-1180-light.png) | [After](after-autotuck-1180-light.png) | [Revealed](after-autotuck-revealed-1180-light.png) |
| 1180 dark | [Before](before-autotuck-1180-dark.png) | [After](after-autotuck-1180-dark.png) | [Revealed](after-autotuck-revealed-1180-dark.png) |
| 1440 light | [Before](before-autotuck-1440-light.png) | [After](after-autotuck-1440-light.png) | [Revealed](after-autotuck-revealed-1440-light.png) |
| 1440 dark | [Before](before-autotuck-1440-dark.png) | [After](after-autotuck-1440-dark.png) | [Revealed](after-autotuck-revealed-1440-dark.png) |
| 1920 light | [Before](before-side-hidden-1920-light.png) | [After](after-side-hidden-1920-light.png) | — |
| 1920 dark | [Before](before-side-hidden-1920-dark.png) | [After](after-side-hidden-1920-dark.png) | — |

## Phone unchanged (390 × 844)

| View | Before | After |
| --- | --- | --- |
| 390 light | [Before](before-phone-thread-390-light.png) | [After](after-phone-thread-390-light.png) |
| 390 dark | [Before](before-phone-thread-390-dark.png) | [After](after-phone-thread-390-dark.png) |

`test/sidebar-rail-browser.mjs` verifies that:
- Hiding the desktop sidebar removes no padding or alignment stability from the
  main pane header (Back arrow, avatar, title, Apps toolbar, and live HTML
  header keep their exact leading offsets) and never renders `.showbar` inside
  `[data-panel="main"]`.
- **Show sidebar** appears in `.rail` (outside `.rail-foot`, matching
  `.railround` geometry, with `title="Show sidebar"` and
  `aria-label="Show sidebar"`), and clicking it reveals the sidebar.
- Below 1700 px with a side panel open, automatic tuck shows the rail control,
  and clicking it overrides the tuck while keeping the side panel open.
- Main threads (DOM node and unsaved composer draft) and embedded app iframes
  (DOM node, load count, and live script state) are never remounted or reloaded
  across sidebar toggles or auto-tuck reveals.
- Phone has no rail and no `.showbar`, and remains unchanged.

Run `node test/sidebar-rail-browser.mjs` with `LOAM_PLAYWRIGHT` and
`LOAM_CHROME` set. Set `SIDEBAR_RAIL_EVIDENCE` to save screenshots.
