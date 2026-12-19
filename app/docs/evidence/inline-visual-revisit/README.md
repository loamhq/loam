# Inline visual revisit captures

Captured against the real web app (`app/src/server.js`) with a loopback synthetic broker in headless Chromium.

Each capture opens the **Coffee grinders** thread (two inline visuals: a table and an SVG bar chart), navigates to **Weekend notes**, mutates `document.documentElement` and fires `window.resize` while the first thread is detached, and navigates back to **Coffee grinders**.

## Before fix (inline visuals blank at their old height after returning)

- Desktop 1440×900, light: `before-revisit-1440-light.png`
- Desktop 1440×900, dark: `before-revisit-1440-dark.png`
- Phone 390×844, light: `before-revisit-390-light.png`
- Phone 390×844, dark: `before-revisit-390-dark.png`

## After fix (inline visuals re-render cleanly on return)

- Desktop 1440×900, light: `after-revisit-1440-light.png`
- Desktop 1440×900, dark: `after-revisit-1440-dark.png`
- Phone 390×844, light: `after-revisit-390-light.png`
- Phone 390×844, dark: `after-revisit-390-dark.png`
