# Thread cards: one calm surface, no inner white box

Chromium before-and-after captures (`390×844` phone and `1440×900` desktop, light
and dark, with opposing OS `prefers-color-scheme`) verifying that interactive
thread cards render as a single continuous surface with no opaque inner iframe
rectangle.

## Root cause

Under CSS Color Adjustment Level 1, a browser paints an opaque `Canvas` backdrop
(`#FFFFFF` in light mode, `#121212` in dark mode) behind any `<iframe>` whose
used `color-scheme` differs from its embedded document's root `color-scheme`,
even when both set `background: transparent`.

Cards use a two-layer sandbox (`iframe.thread-card-frame` → `/card-host.html` →
child `<iframe>` → `/card-frame.html`). Previously:
- `.thread-card-frame` in `public/style.css` did not set `color-scheme`, so it
  inherited `<meta name="color-scheme" content="light dark">` (OS preference).
- `/card-host.html` (`src/card-frame.js`) also inherited OS preference on both
  its root and its child `<iframe>`.
- `/card-frame.html` set `document.documentElement.style.colorScheme = mode`
  from Loam's active `data-theme`.

Whenever the OS scheme opposed Loam's theme (e.g. a phone in dark mode viewing
Loam in light/Sun-daytime mode, or a light desktop viewing Loam in dark mode),
the mismatch forced an opaque square white or black rectangle inset by
`14px 14px 12px` inside `.thread-card`.

## What changed

- **Lockstep `color-scheme` across all three layers** (`public/style.css`,
  `public/reply-cards.js`, `src/card-frame.js`): `.thread-card-frame` follows
  `:root[data-theme]`, `mountCardFrame()` passes `&m=light|dark` in the hash,
  `/card-host.html` sets `colorScheme` on both its `<html>` and child `<iframe>`
  at boot and on every relayed `theme`/`render` message, and `/card-frame.html`
  mirrors it on boot and in `applyTheme()`.
- **One surface, padding in one place** (`public/style.css`,
  `public/card-doc.js`, `public/reply-cards.js`, `src/card-frame.js`):
  `.thread-card` keeps the single `--paper-raised` surface, `--paper-rule`
  border, `16px` radius, `padding: 0`, and `overflow: hidden` so the iframe
  fills edge-to-edge with rounded clipping. `#stage` inside the card owns the
  single body padding (`14px 14px 12px`, `padding-top: 4px` below
  `.thread-card-head`/`.thread-card-kicker`), and `html[data-inset-close="1"]`
  reserves right clearance for the floating `×`.
- **Matching folded state** (`public/style.css`): `.thread-card-aside` (`You
  closed this · open again`, `Not answered`, etc.) uses the same
  `--paper-raised` surface, `1px solid var(--paper-rule)` border, `16px` radius,
  and `14px` horizontal padding with a 44 px reopen touch target.

## Plain `data-loam-reply` radio card & folded state

| View | Before (thread) | After (thread) | Before (card) | After (card) |
| --- | --- | --- | --- | --- |
| 390 light (OS dark) | [Before](before-radio-390-light.png) | [After](after-radio-390-light.png) | [Before](before-radio-card-390-light.png) | [After](after-radio-card-390-light.png) |
| 390 dark (OS light) | [Before](before-radio-390-dark.png) | [After](after-radio-390-dark.png) | [Before](before-radio-card-390-dark.png) | [After](after-radio-card-390-dark.png) |
| 1440 light (OS dark) | [Before](before-radio-1440-light.png) | [After](after-radio-1440-light.png) | [Before](before-radio-card-1440-light.png) | [After](after-radio-card-1440-light.png) |
| 1440 dark (OS light) | [Before](before-radio-1440-dark.png) | [After](after-radio-1440-dark.png) | [Before](before-radio-card-1440-dark.png) | [After](after-radio-card-1440-dark.png) |

## Multi-card demo thread (ranking, secret key, Leaves Loam, folded)

| View | Top cards before | Top cards after | Leaves Loam + folded before | Leaves Loam + folded after |
| --- | --- | --- | --- | --- |
| 390 light (OS dark) | [Before](before-demo-top-390-light.png) | [After](after-demo-top-390-light.png) | [Before](before-demo-bottom-390-light.png) | [After](after-demo-bottom-390-light.png) |
| 390 dark (OS light) | [Before](before-demo-top-390-dark.png) | [After](after-demo-top-390-dark.png) | [Before](before-demo-bottom-390-dark.png) | [After](after-demo-bottom-390-dark.png) |
| 1440 light (OS dark) | [Before](before-demo-top-1440-light.png) | [After](after-demo-top-1440-light.png) | [Before](before-demo-bottom-1440-light.png) | [After](after-demo-bottom-1440-light.png) |
| 1440 dark (OS light) | [Before](before-demo-top-1440-dark.png) | [After](after-demo-top-1440-dark.png) | [Before](before-demo-bottom-1440-dark.png) | [After](after-demo-bottom-1440-dark.png) |

Run `node test/card-surface-browser.mjs` with `LOAM_PLAYWRIGHT` and
`LOAM_CHROME` set to reproduce the compositor-pixel checks (Latte and Plain
themes, light and dark). Set `CARD_SURFACE_EVIDENCE=<dir>` to write captures.
