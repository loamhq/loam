# Failed-turn card dismiss (browser evidence)

Captured in real Chromium via `app/test/failed-turn-dismiss-browser.mjs` at phone (`390×844`) and desktop (`1440×900`) widths in both light and dark modes (Latte theme).

## What the run verifies

- Persisted failed-turn marks render a quiet corner dismiss button (`×`, `.tt-failed-dismiss`) with a ≥ 44×44 touch target, keyboard focusability, and zero overlap with `.tt-failed-summary`, `.tt-failed-note`, or `.tt-failed-actions`.
- All existing actions remain intact (**Choose another model**, **Try again**, **Ask <Agent> about this**, and **Details**).
- Clicking dismiss calls `POST /api/threads/<id>/dismiss-mark`, removes the card immediately, and stays gone across a full page reload.
- Receiving SSE `turn.mark` with `text: null` removes the card live without reload.
- Core read-and-reply journey succeeds with zero horizontal overflow, no phone tab bar inside chat, and zero console/page errors.

## Captures

- `failed-card-390-light.png` / `failed-card-390-dark.png`
- `failed-card-1440-light.png` / `failed-card-1440-dark.png`
- `after-dismiss-390-light.png` / `after-dismiss-390-dark.png`
- `after-dismiss-1440-light.png` / `after-dismiss-1440-dark.png`
- `results.json`
