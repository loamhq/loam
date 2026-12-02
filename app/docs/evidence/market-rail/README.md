# Desktop: Market in the main navigation rail

Chromium captures before and after registering **Market** as a desktop
`rail.action` entry (`public/page/registrations.js`) below Chats, Files and
Apps, separated by the rail hairline rule and styled a step quieter than the
three primary places. Viewports are 1440 × 900 (Latte default and Foundry,
sidebar open and collapsed) and 390 × 844 (phone unchanged), in light and dark
modes.

## Desktop 1440 — Latte (default theme)

| View | Before | After |
| --- | --- | --- |
| Sidebar open, light | [Before](before-desktop-1440-light-open.png) | [After](after-desktop-1440-light-open.png) |
| Sidebar open, dark | [Before](before-desktop-1440-dark-open.png) | [After](after-desktop-1440-dark-open.png) |
| Sidebar collapsed, light | [Before](before-desktop-1440-light-collapsed.png) | [After](after-desktop-1440-light-collapsed.png) |
| Sidebar collapsed, dark | [Before](before-desktop-1440-dark-collapsed.png) | [After](after-desktop-1440-dark-collapsed.png) |
| Opened from rail, light | — | [After](after-desktop-1440-light-market.png) |
| Opened from rail, dark | — | [After](after-desktop-1440-dark-market.png) |

## Desktop 1440 — Foundry (second theme)

| View | Before | After |
| --- | --- | --- |
| Sidebar open, light | [Before](before-foundry-1440-light-open.png) | [After](after-foundry-1440-light-open.png) |
| Sidebar open, dark | [Before](before-foundry-1440-dark-open.png) | [After](after-foundry-1440-dark-open.png) |
| Sidebar collapsed, light | [Before](before-foundry-1440-light-collapsed.png) | [After](after-foundry-1440-light-collapsed.png) |
| Sidebar collapsed, dark | [Before](before-foundry-1440-dark-collapsed.png) | [After](after-foundry-1440-dark-collapsed.png) |

## Phone 390 — unchanged

| View | Before | After |
| --- | --- | --- |
| Chats list, light | [Before](before-phone-390-light.png) | [After](after-phone-390-light.png) |
| Chats list, dark | [Before](before-phone-390-dark.png) | [After](after-phone-390-dark.png) |

`test/market-rail-browser.mjs` verifies that:
- On desktop (Latte, Foundry and Plain, light and dark), **Chats**, **Files**
  and **Apps** remain the only three entries in `.rail-tabs`, while **Market**
  sits below `.rail-sep` in `.rail-actions` with its four-pointed spark icon
  (`18 px`), medium-weight label (`500`) and secondary ink (`--paper-ink-2`),
  above **Show sidebar** (when collapsed) and `.rail-foot` (**Activity** and
  **Settings**).
- Clicking **Market** in the desktop rail opens the Market surface directly
  (`?modal=market`, `back: null`) with no `< Settings` back button; opening a
  listing shows `< Market`, and dismissing returns straight to the mounted
  workspace with unsaved drafts intact and focus restored to the rail control.
- **Settings › Market** remains at the bottom of Settings on both desktop and
  phone and still carries `< Settings` when opened from there.
- On phone (`390 × 844`), there is no rail or rail action, the bottom pill
  keeps only **Chats**, **Files** and **Apps**, and **Market** remains inside
  Settings.

Run `node test/market-rail-browser.mjs` with `LOAM_PLAYWRIGHT` and
`LOAM_CHROME` set. Set `MARKET_RAIL_EVIDENCE` to save screenshots.
