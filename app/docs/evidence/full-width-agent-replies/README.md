# Full-width agent replies in the chat column

Chromium before-and-after captures (`390×844` phone and `1440×900` desktop,
light and dark, default `100%` app size with `--ui-scale: 0.9`) showing an
owner bubble, a multi-line agent reply (paragraphs, bullet list, and action
footer with the read-aloud speaker icon), an intermediary working note, and
the composer.

## What changed

- **Removed the inner `56ch` prose cap on agent replies (`public/style.css`):**
  `.msgcol` (`max-width: 760px` on desktop, full width on phone) sets the
  reading column directly. Removing `max-width: 56ch` from
  `.say.agent > p/ul/ol/blockquote/hr/h1..h6` and
  `.say.agent > .tt-prose-content > p/ul/ol/blockquote/hr/h1..h6` lets every
  prose block align cleanly with the right edge of `.msgcol` — matching tables,
  code blocks, the reply action footer (including the speaker icon), and the
  composer.
- **Matched expanded working-note prose (`public/threads.css`):** removed
  `max-width: 56ch` from `.tt-message .fold-body .tt-step-said` so expanded
  working-note prose inside step folds aligns with the same full column width.
- **Left user bubbles and non-reply caps untouched:** `.line.right` keeps its
  `56px` left inset, `.say.user` stays right-aligned, `.reply-caption` keeps
  its `62ch` caption cap, and non-chat surfaces (Files preview, Settings help
  text, empty states) are unchanged.

## Measured metrics (`1440×900`, `100%` app size, `--ui-scale: 0.9`)

| Element | Before (`latte`) | After (`latte`) | Before (`plain`) | After (`plain`) |
| --- | ---: | ---: | ---: | ---: |
| `.msgcol` width (`offsetWidth` / rendered right) | `760px` / `1260px` | `760px` / `1260px` | `760px` / `1260px` | `760px` / `1260px` |
| Agent paragraph (`p`) | `622px` / `1136px` | `760px` / `1260px` | `544px` / `1065.5px` | `760px` / `1260px` |
| Agent list (`ul`) | `622px` / `1136px` | `760px` / `1260px` | `544px` / `1065.5px` | `760px` / `1260px` |
| Agent blockquote (`blockquote`) | `622px` / `1136px` | `760px` / `1260px` | `544px` / `1065.5px` | `760px` / `1260px` |
| Intermediary note (`.tt-interim`) | `560px` / `1080px` | `760px` / `1260px` | `512px` / `1037px` | `760px` / `1260px` |
| Expanded fold note (`.tt-step-said`) | `560px` / `1080px` | `760px` / `1260px` | `512px` / `1037px` | `760px` / `1260px` |
| Action footer & speaker icon right edge | `1260px` | `1260px` | `1260px` | `1260px` |
| Composer right edge | `1260px` | `1260px` | `1260px` | `1260px` |
| User bubble (`.say.user`, `padding-left: 56px`) | `704px` / `1260px` | `704px` / `1260px` | `704px` / `1260px` | `704px` / `1260px` |

## Before and after captures

| View | Before | After |
| --- | --- | --- |
| Phone `390×844` light | [Before](before-latte-390-light.png) | [After](after-latte-390-light.png) |
| Phone `390×844` dark | [Before](before-latte-390-dark.png) | [After](after-latte-390-dark.png) |
| Desktop `1440×900` light | [Before](before-latte-1440-light.png) | [After](after-latte-1440-light.png) |
| Desktop `1440×900` dark | [Before](before-latte-1440-dark.png) | [After](after-latte-1440-dark.png) |

Run `node test/full-width-agent-replies-browser.mjs` with `LOAM_PLAYWRIGHT` and
`LOAM_CHROME` set to verify Latte and Plain across phone and desktop, light and
dark, plus read/reply and desktop Files round-trip journeys. Pass
`FULL_WIDTH_EVIDENCE=<dir>` to write captures.
