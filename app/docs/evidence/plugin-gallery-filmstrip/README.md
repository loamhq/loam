# Plugin screenshots filmstrip — before and after captures

Captured in headless Chromium against the Boards extension's five mixed-aspect screenshots (four desktop shots at `2320×1480` and one phone shot at `860×1768`, with `src_dark` variants) on both the Market listing page and Settings › Plugins › Boards.

## Measured heights (at default 0.9 `--ui-scale`)

| Surface & viewport | Gallery height before (CSS / visual) | Gallery height after (CSS / visual) | Reduction | README top offset (before → after) |
| --- | ---: | ---: | ---: | ---: |
| Market listing — desktop `1440×1000` | 1245 px / 1120 px | 348 px / 313 px | −72.0% | 1838 px → 1030 px (−808 px) |
| Market listing — phone `390×844` | 1537 px / 1383 px | 280 px / 252 px | −81.8% | 2029 px → 898 px (−1131 px) |
| Settings › Plugins — desktop `1440×1000` | 812 px / 731 px | 278 px / 250 px | −65.8% | — |
| Settings › Plugins — phone `390×844` | 1560 px / 1404 px | 266 px / 239 px | −82.9% | — |

All five images preserve their natural aspect ratio (`ratioDiff < 0.0001`, zero cropping or letterboxing) at a uniform height (`260 CSS px` desktop Market, `200 CSS px` phone Market, `210 CSS px` desktop Settings, `190 CSS px` phone Settings), with zero page-level horizontal overflow.

## Market listing — Desktop 1440×1000

| Mode | Before | After |
| --- | --- | --- |
| Light | ![](before-listing-desktop-light.png) | ![](after-listing-desktop-light.png) |
| Dark | ![](before-listing-desktop-dark.png) | ![](after-listing-desktop-dark.png) |

## Market listing — Scrolled to end (wide + phone side by side) & Viewer open

| Scrolled to end (Desktop light) | Scrolled to end (Phone light) | Image viewer open (Desktop light) |
| --- | --- | --- |
| ![](after-listing-end-desktop-light.png) | ![](after-listing-end-phone-light.png) | ![](after-viewer-desktop-light.png) |

## Market listing — Phone 390×844

| Mode | Before | After |
| --- | --- | --- |
| Light | ![](before-listing-phone-light.png) | ![](after-listing-phone-light.png) |
| Dark | ![](before-listing-phone-dark.png) | ![](after-listing-phone-dark.png) |

## Settings › Plugins — Boards ("How it works")

| Viewport & mode | Before | After |
| --- | --- | --- |
| Desktop `1440×1000` light | ![](before-settings-desktop-light.png) | ![](after-settings-desktop-light.png) |
| Desktop `1440×1000` dark | ![](before-settings-desktop-dark.png) | ![](after-settings-desktop-dark.png) |
| Phone `390×844` light | ![](before-settings-phone-light.png) | ![](after-settings-phone-light.png) |
| Phone `390×844` dark | ![](before-settings-phone-dark.png) | ![](after-settings-phone-dark.png) |
