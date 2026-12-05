# Thread reading type: open agent prose and restored desktop measure

Chromium before-and-after captures (`390×844` phone and `1440×900` desktop,
light and dark, default `100%` app size with `--ui-scale: 0.9`) showing the
same long agent reply (opening paragraphs, bold label lines, `h2`/`h3`/`h4`
headings, bulleted list, blockquote, horizontal rule, inline code, fenced code
block, and table) plus an owner bubble above it.

## What changed

- **Agent reply reading type (`public/style.css`):** `.say.agent` moves from
  `16px / 1.35` (`14.4px / 19.44px` effective at `0.9` scale) to `17px / 1.62`
  (`15.3px / 24.79px` effective). Vertical rhythm is driven via `--md-*` custom
  properties scoped to `.say.agent` so `.md > :first-child` / `:last-child` and
  `.tt-prose-content > :first-child` / `:last-child` keep winning on specificity:
  - paragraphs: `0.95em` (`16.15px` CSS, `14.5px` effective) below;
  - lists: `0.5em` top / `0.95em` bottom (collapses with preceding paragraphs to
    paragraph spacing while staying snug beneath headings), `1.35em` indent,
    `6.5px` between items, and `li > p:last-child { margin-bottom: 0 }`;
  - headings: `line-height: 1.28`, `1.45em` above / `0.45em` below (> 3:1
    above-to-below ratio), with `h4` (`1.06em`), `h5` (`1em`), and `h6`
    (`0.94em`) scaled so `h4`/`h5` never shrink below body prose;
  - blockquotes (`1em` vertical margin, `2px 0 2px 14px` padding, first/last
    child margin reset so the vertical bar aligns cleanly with the text) and
    horizontal rules (`1.35em` vertical margin);
  - inline code `0.85em` (`14.45px`) beside `17px` prose, while fenced code
    blocks (`12.5px`) and tables (`15px`) keep their own sizes with matching
    outer vertical rhythm (`0.95em` / `1em`).
- **Desktop measure applied to progressive prose (`public/style.css`):**
  completed thread replies wrap markdown inside `.say.agent > .tt-prose-content`,
  so the previous `.say.agent > p` rule missed them and desktop lines spanned
  all `760px` (`108` characters in Latte, `101` in Plain). Both direct children
  and `.tt-prose-content` children now share `max-width: 56ch` (including `hr`,
  leaving tables, code blocks, cards, and visuals full-width), landing at `78`
  characters per line in Latte (Figtree) and `63` in Plain (`system-ui`).
- **Owner bubble and other `.md` surfaces:** `.say` loosens to `line-height:
  1.45` (keeping `16px` and compact `.md` margins) with `.say.user.clamped::after`
  adjusted from `4.05em` to `4.35em` (`3 × 1.45`) so the 3-line fade stays
  matched. `.tool-children .say.agent` keeps tool-row subagent output compact
  (`13.5px / 1.45`). `.fs-preview.md` (`16px / 1.6`), draft cards, and plugin
  guides keep their existing defaults with no regression.

## Measured metrics (`100%` app size, `--ui-scale: 0.9`)

| Metric | Before (`latte`) | After (`latte`) | After (`plain`) |
| --- | ---: | ---: | ---: |
| Agent font size (CSS / effective) | `16px` / `14.4px` | `17px` / `15.3px` | `17px` / `15.3px` |
| Agent line height (CSS / effective) | `21.6px` / `19.44px` (`1.35`) | `27.54px` / `24.79px` (`1.62`) | `27.54px` / `24.79px` (`1.62`) |
| Paragraph gap (`margin-bottom` / visual) | `8px` / `7.2px` | `16.15px` / `14.5px` | `16.15px` / `14.5px` |
| List item gap / list bottom | `3px` / `8px` | `6.5px` / `16.15px` | `6.5px` / `16.15px` |
| `h2` margin (top / bottom) | `30px` / `10.8px` | `34.8px` / `10.8px` | `34.8px` / `10.8px` |
| Blockquote / `hr` margin | `8px` / `10px` | `17px` / `22.95px` | `17px` / `22.95px` |
| Desktop first-line characters (`1440px`) | `108` (`760px` full col) | `78` (`56ch`, `609px`) | `63` (`56ch`, `544px`) |
| Owner bubble (`font-size` / `line-height`) | `16px` / `21.6px` (`1.35`) | `16px` / `23.2px` (`1.45`) | `16px` / `23.2px` (`1.45`) |
| Files `.fs-preview.md` | `16px` / `25.6px` (`1.6`) | `16px` / `25.6px` (`1.6`) | `16px` / `25.6px` (`1.6`) |

## Before and after captures

| View | Paragraphs & bold labels (before) | Paragraphs & bold labels (after) | Heading, list, quote & blocks (before) | Heading, list, quote & blocks (after) |
| --- | --- | --- | --- | --- |
| Phone `390×844` light | [Before](before-latte-390-light-top.png) | [After](after-latte-390-light-top.png) | [Before](before-latte-390-light-lower.png) | [After](after-latte-390-light-lower.png) |
| Phone `390×844` dark | [Before](before-latte-390-dark-top.png) | [After](after-latte-390-dark-top.png) | [Before](before-latte-390-dark-lower.png) | [After](after-latte-390-dark-lower.png) |
| Desktop `1440×900` light | [Before](before-latte-1440-light-top.png) | [After](after-latte-1440-light-top.png) | [Before](before-latte-1440-light-lower.png) | [After](after-latte-1440-light-lower.png) |
| Desktop `1440×900` dark | [Before](before-latte-1440-dark-top.png) | [After](after-latte-1440-dark-top.png) | [Before](before-latte-1440-dark-lower.png) | [After](after-latte-1440-dark-lower.png) |

Run `node test/thread-reading-type-browser.mjs` with `LOAM_PLAYWRIGHT` and
`LOAM_CHROME` set to verify Latte and Plain across phone and desktop, light and
dark, plus `.fs-preview.md`. Pass `THREAD_TYPE_EVIDENCE=<dir>` to write captures.
