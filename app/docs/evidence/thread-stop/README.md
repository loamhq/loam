# Stop a running agent from its Thinking line

Chromium opened the Loam web app against a loopback fixture at phone (390 px)
and desktop (1440 px) widths in light and dark themes.

| Width | Theme | Two agents running (two Stops) | One stopped (`■ Stopped`), other still Thinking |
| --- | --- | --- | --- |
| 390 px | Light | [both-running-390-light.png](both-running-390-light.png) | [one-stopped-390-light.png](one-stopped-390-light.png) |
| 390 px | Dark | [both-running-390-dark.png](both-running-390-dark.png) | [one-stopped-390-dark.png](one-stopped-390-dark.png) |
| 1440 px | Light | [both-running-1440-light.png](both-running-1440-light.png) | [one-stopped-1440-light.png](one-stopped-1440-light.png) |
| 1440 px | Dark | [both-running-1440-dark.png](both-running-1440-dark.png) | [one-stopped-1440-dark.png](one-stopped-1440-dark.png) |

Long-name 390 px checks (32-character agent name, zero horizontal overflow):
- [long-name-390-light.png](long-name-390-light.png)
- [long-name-390-dark.png](long-name-390-dark.png)

## Measured geometry (`metrics.json`)

- **Stop pill square centering**: `square.centerY - pill.centerY = 0.00 px` on
  every Stop pill across 390 and 1440, light and dark (button hit target
  `66 × 44` CSS px, visual pill `59.38 × 25.19` px at default `0.9` `--ui-scale`).
- **Stopped mark square centering**: `square.centerY - label.centerY = -0.01 px`
  across all four viewports/themes.
- **390 px long agent name**: pill right edge at `377.41 / 390` px,
  `labelHeight = 11.25` px (single line), `scrollWidth - innerWidth = 0`.

Run from `app/`:

```sh
THREAD_STOP_EVIDENCE=docs/evidence/thread-stop \
LOAM_PLAYWRIGHT=<path-to-playwright-core/index.mjs> \
LOAM_CHROME=/usr/bin/chromium-headless-shell \
node test/thread-stop-browser.mjs
```
