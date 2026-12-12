---
name: loam-inline-visuals
description: Draw inline HTML and SVG visuals inside thread replies — charts, diagrams, and depictions of ideas that inherit the owner's active Loam theme and mode, with a preview tool to inspect what you drew before sending.
---

# Inline visuals in replies

**How it appears.** Your visual is drawn in place, between your paragraphs, with no frame, at the width of the text. The person reads it as part of your answer, on a phone as often as a desk.

**What a visual is for.** Words arrive one after another; a picture arrives all at once. Some things are only understood when they are seen together: how one quantity compares with another or changes over time, how the parts of something sit and connect, what an idea looks like once it has a shape. That is the work of a visual. A chart lets the eye catch the pattern before any number is read. A diagram makes the arrangement itself the explanation. A depiction of an idea, like a field, a wave or a trade-off, leaves the person with a picture to think with.

**How to think about one.** Start from what the person should see, not from what you want to say. Ask what a good teacher would draw at this point, or what image the person will carry away. Let the drawing do the work, and let the words inside it only name what is drawn; the explaining stays in your reply. If what you have in mind is the same words arranged more neatly, prose, a list or a Markdown table already does that well.

**You can look.** Call `preview_visual` (on the `engineer` MCP server — `mcp__engineer__preview_visual` on Claude Code) with the body of your block to see it rendered through Loam's real frame in the owner's active theme, at desktop width (`760`) or phone width (`390`), in `light` or `dark`. Look at the image that comes back, and adjust the drawing until it reads cleanly before you send. Where MCP is unavailable (or on an engineer lane), pipe the body into `loam visual [--width 390] [--mode light|dark]` and open the PNG path it returns.

When, what and whether to draw is yours to judge.

When the owner should *answer* or *act* in place (a choice, ranking, approval, saved secret key, or endpoint send), use a live `card` block instead (`loam-inline-cards`).

## How to write one

Put a fenced code block with the info string `visual`, optionally followed by a short plain title on the opening line, anywhere in your reply:

````markdown
```visual Short title
<!-- HTML, inline SVG, and optional <style> -->
```
````

Several blocks in one reply are fine. Ordinary ```` ```html ```` and ```` ```svg ```` blocks still display as code. Give the opening line a short plain title (or include a heading or `<figcaption>`) so surfaces that do not draw visuals — quotes, previews, Files, read-aloud — show a sensible label instead of markup.

## Tokens, tooltips, and base styles

Every visual sits on the reading column's ground and receives the active theme's live tokens (recoloured automatically on light/dark switches, theme changes, and installed plugin themes). Low-specificity base styles format bare `<svg>`, `<figure>`, `<figcaption>`, `<table>`, headings, `<dl>`, `<progress>`, and `<details>` to match Loam; any `<style>` you write overrides them cleanly.

**Design tokens available as `var(...)`:**

- **Surfaces & inks:** `--reading-ground`, `--paper-page`, `--paper-pane`, `--paper-raised`, `--paper-card`, `--paper-hover`, `--paper-highlight`, `--paper-ink`, `--paper-ink-2`, `--paper-ink-3`, `--paper-rule`, `--paper-rule-strong`, `--paper-hover-alpha`
- **Controls & status:** `--latte-foam`, `--latte-coffee`, `--latte-espresso`, `--latte-espresso-ink`, `--signal-crema` (accent), `--success`, `--warning`, `--danger`
- **Series palette** (each also has `-tint` for soft fills): `--persona-slate`, `--persona-olive`, `--persona-rust`, `--persona-plum`, `--persona-teal`, `--persona-rose`, `--persona-gold`, `--persona-blue`, `--persona-taupe`, `--persona-sage`, `--persona-mauve`
- **Type, spacing & radii:** `--font-body`, `--font-display`, `--font-mono`, `--type-caption` (12px), `--type-small` (13px), `--type-body` (15px), `--type-lead` (16px), `--type-title` (24px), `--space-xs` (4px) through `--space-2xl` (32px), `--radius-sm`, `--radius-md`, `--radius-lg`, `--radius-pill`

**Tooltips without JavaScript:** put `data-tip="Label: value"` on any HTML or SVG element — or `<title>Label: value</title>` inside an SVG shape — and Loam renders a themed tooltip on hover, focus, or tap.

## Limits

- **Sealed:** no `<script>` runs and there is no network access (no remote images, external fonts, CDNs, or fetches). Keep everything self-contained inline HTML, CSS, and SVG.
- **Phone & desktop width:** replies are read at 390 px on phones as well as 760 px on desktop. Prefer `viewBox="0 0 W H"` on `<svg>` and omit `width`: Loam renders it at its natural `viewBox` width on desktop and shrinks it proportionally on narrow screens, so SVG labels stay near prose size. Design around 480–640 px wide; set `width="100%"` only when you want full-column stretch. Bare `<table>` elements scroll horizontally if wide.
- **No forced height:** the visual grows to fit its content cleanly without inner scrollbars.

## Examples

These three are illustrations of different kinds of drawing, not a menu.

### A chart where the pattern shows at a glance

````markdown
```visual Monthly solar vs. home use
<figure>
  <svg viewBox="0 0 540 198" role="img" aria-label="Monthly solar generation peaking in summer against home electricity use peaking in winter">
    <g stroke="var(--paper-rule)" stroke-width="1">
      <line x1="48" y1="32" x2="452" y2="32" />
      <line x1="48" y1="76" x2="452" y2="76" />
      <line x1="48" y1="120" x2="452" y2="120" />
    </g>
    <line x1="48" y1="164" x2="452" y2="164" stroke="var(--paper-rule-strong)" stroke-width="1" />

    <g font-size="11.5" fill="var(--paper-ink-3)" text-anchor="end">
      <text x="40" y="36">900</text>
      <text x="40" y="80">600</text>
      <text x="40" y="124">300</text>
      <text x="40" y="168">0</text>
    </g>
    <text x="48" y="18" font-size="11.5" fill="var(--paper-ink-3)">kWh / month</text>

    <path d="M 140 107 C 176 68, 212 36, 250 36 C 288 36, 324 68, 360 107 C 324 123, 288 130, 250 130 C 212 130, 176 123, 140 107 Z"
          fill="var(--persona-gold-tint)" />
    <path d="M 48 63 C 80 73, 110 93, 140 107 C 176 123, 212 130, 250 130 C 288 130, 324 123, 360 107 C 390 93, 420 73, 452 63"
          fill="none" stroke="var(--persona-teal)" stroke-width="2.5" stroke-linecap="round" />
    <path d="M 48 149 C 80 142, 110 128, 140 107 C 176 68, 212 36, 250 36 C 288 36, 324 68, 360 107 C 390 128, 420 142, 452 149"
          fill="none" stroke="var(--signal-crema)" stroke-width="2.75" stroke-linecap="round" />

    <circle cx="250" cy="36" r="4.5" fill="var(--signal-crema)"><title>June solar: 870 kWh</title></circle>
    <circle cx="250" cy="130" r="4.5" fill="var(--persona-teal)"><title>June home use: 230 kWh</title></circle>
    <circle cx="48" cy="149" r="4" fill="var(--signal-crema)"><title>January solar: 100 kWh</title></circle>
    <circle cx="48" cy="63" r="4" fill="var(--persona-teal)"><title>January home use: 690 kWh</title></circle>
    <circle cx="452" cy="149" r="4" fill="var(--signal-crema)"><title>December solar: 100 kWh</title></circle>
    <circle cx="452" cy="63" r="4" fill="var(--persona-teal)"><title>December home use: 690 kWh</title></circle>

    <text x="250" y="92" text-anchor="middle" font-size="12" font-weight="600" fill="var(--paper-ink-2)">Surplus</text>
    <text x="462" y="67" font-size="13" font-weight="600" fill="var(--persona-teal)">Home use</text>
    <text x="462" y="153" font-size="13" font-weight="600" fill="var(--signal-crema)">Solar</text>

    <g font-size="12" fill="var(--paper-ink-3)" text-anchor="middle">
      <text x="48" y="186">Jan</text>
      <text x="149" y="186">Mar</text>
      <text x="250" y="186">Jun</text>
      <text x="351" y="186">Sep</text>
      <text x="452" y="186">Dec</text>
    </g>
  </svg>
</figure>
```
````

### A mechanism diagram

````markdown
```visual How a heat pump moves heat
<figure>
  <svg viewBox="0 0 540 232" role="img" aria-label="Heat pump loop moving heat from outdoor air to an indoor room">
    <defs>
      <marker id="hp-warm" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto">
        <path d="M 1 1.5 L 8.5 5 L 1 8.5 Z" fill="var(--persona-rust)" />
      </marker>
      <marker id="hp-cool" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto">
        <path d="M 1 1.5 L 8.5 5 L 1 8.5 Z" fill="var(--persona-teal)" />
      </marker>
    </defs>

    <rect x="16" y="18" width="166" height="196" rx="14" fill="var(--persona-teal-tint)" stroke="var(--paper-rule)" />
    <rect x="358" y="18" width="166" height="196" rx="14" fill="var(--persona-rust-tint)" stroke="var(--paper-rule)" />

    <text x="99" y="42" text-anchor="middle" font-size="12" font-weight="600" fill="var(--persona-teal)">OUTDOORS</text>
    <text x="441" y="42" text-anchor="middle" font-size="12" font-weight="600" fill="var(--persona-rust)">INDOORS</text>

    <path d="M 116 74 L 214 74" fill="none" stroke="var(--persona-teal)" stroke-width="2.5" marker-end="url(#hp-cool)" />
    <path d="M 322 74 L 418 74" fill="none" stroke="var(--persona-rust)" stroke-width="2.5" marker-end="url(#hp-warm)" />

    <path d="M 424 74 C 454 74, 454 94, 424 94 C 394 94, 394 114, 424 114 C 454 114, 454 134, 424 134 C 394 134, 394 154, 424 154 L 424 166"
          fill="none" stroke="var(--persona-rust)" stroke-width="2.75" stroke-linecap="round" />
    <text x="441" y="196" text-anchor="middle" font-size="13" font-weight="600" fill="var(--paper-ink)">Heat released</text>

    <path d="M 424 166 L 326 166" fill="none" stroke="var(--persona-rust)" stroke-width="2.5" marker-end="url(#hp-warm)" />
    <path d="M 218 166 L 122 166" fill="none" stroke="var(--persona-teal)" stroke-width="2.5" marker-end="url(#hp-cool)" />

    <path d="M 116 166 L 116 154 C 86 154, 86 134, 116 134 C 146 134, 146 114, 116 114 C 86 114, 86 94, 116 94 C 146 94, 146 74, 116 74"
          fill="none" stroke="var(--persona-teal)" stroke-width="2.75" stroke-linecap="round" />
    <text x="99" y="196" text-anchor="middle" font-size="13" font-weight="600" fill="var(--paper-ink)">Heat absorbed</text>

    <path d="M 38 114 L 72 114" fill="none" stroke="var(--persona-teal)" stroke-width="2" marker-end="url(#hp-cool)" />
    <path d="M 468 114 L 502 114" fill="none" stroke="var(--persona-rust)" stroke-width="2" marker-end="url(#hp-warm)" />

    <rect x="220" y="52" width="100" height="44" rx="22" fill="var(--paper-raised)" stroke="var(--paper-rule-strong)" stroke-width="1.5" />
    <text x="270" y="72" text-anchor="middle" font-size="13" font-weight="600" fill="var(--paper-ink)">Compressor</text>
    <text x="270" y="87" text-anchor="middle" font-size="11.5" fill="var(--persona-rust)">raises temp</text>

    <rect x="220" y="144" width="100" height="44" rx="22" fill="var(--paper-raised)" stroke="var(--paper-rule-strong)" stroke-width="1.5" />
    <text x="270" y="164" text-anchor="middle" font-size="13" font-weight="600" fill="var(--paper-ink)">Valve</text>
    <text x="270" y="179" text-anchor="middle" font-size="11.5" fill="var(--persona-teal)">drops temp</text>
  </svg>
</figure>
```
````

### A depiction of an idea

````markdown
```visual Wave interference
<figure>
  <svg viewBox="0 0 540 222" role="img" aria-label="Wave interference: two aligned waves add to a taller wave, while two opposite waves cancel to a flat line">
    <text x="132" y="20" text-anchor="middle" font-size="13.5" font-weight="600" fill="var(--paper-ink)">In phase</text>
    <text x="132" y="37" text-anchor="middle" font-size="12" fill="var(--paper-ink-3)">crest meets crest</text>

    <line x1="24" y1="120" x2="240" y2="120" stroke="var(--paper-rule-strong)" stroke-width="1" />
    <path d="M 24 120 C 48 76, 72 76, 96 120 C 120 164, 144 164, 168 120 C 192 76, 216 76, 240 120"
          fill="none" stroke="var(--persona-teal)" stroke-width="1.8" stroke-dasharray="4 4" />
    <path d="M 24 124 C 48 80, 72 80, 96 124 C 120 168, 144 168, 168 124 C 192 80, 216 80, 240 124"
          fill="none" stroke="var(--persona-blue)" stroke-width="1.8" stroke-dasharray="4 4" />
    <path d="M 24 120 C 48 36, 72 36, 96 120 C 120 204, 144 204, 168 120 C 192 36, 216 36, 240 120"
          fill="none" stroke="var(--signal-crema)" stroke-width="3" stroke-linecap="round" />
    <text x="132" y="206" text-anchor="middle" font-size="12.5" font-weight="600" fill="var(--signal-crema)">Reinforce</text>

    <line x1="270" y1="26" x2="270" y2="196" stroke="var(--paper-rule)" stroke-width="1" />

    <text x="408" y="20" text-anchor="middle" font-size="13.5" font-weight="600" fill="var(--paper-ink)">Out of phase</text>
    <text x="408" y="37" text-anchor="middle" font-size="12" fill="var(--paper-ink-3)">crest meets trough</text>

    <line x1="300" y1="120" x2="516" y2="120" stroke="var(--paper-rule-strong)" stroke-width="1" />
    <path d="M 300 120 C 324 76, 348 76, 372 120 C 396 164, 420 164, 444 120 C 468 76, 492 76, 516 120"
          fill="none" stroke="var(--persona-teal)" stroke-width="1.8" stroke-dasharray="4 4" />
    <path d="M 300 120 C 324 164, 348 164, 372 120 C 396 76, 420 76, 444 120 C 468 164, 492 164, 516 120"
          fill="none" stroke="var(--persona-blue)" stroke-width="1.8" stroke-dasharray="4 4" />
    <line x1="300" y1="120" x2="516" y2="120" stroke="var(--signal-crema)" stroke-width="3" stroke-linecap="round" />
    <text x="408" y="206" text-anchor="middle" font-size="12.5" font-weight="600" fill="var(--signal-crema)">Cancel</text>
  </svg>
</figure>
```
````
