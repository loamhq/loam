# Market front page — dense directory captures

Captured in headless Chromium against a synthetic 12-listing fixture (6 extensions — including one without an icon to exercise the deterministic letter-tile fallback — 1 installed app, 5 themes with covers, and 1 available update).

## Page height (`.market-body` scroll height)

| Viewport | Before | After | Reduction | First-screen fit (12 listings) |
| --- | ---: | ---: | ---: | --- |
| Desktop `1440×1000` (CSS px / visual at 0.9 zoom) | 3402 px (3062 px) | 1274 px (1147 px) | −62.6% | All 12 listings fit (`themesBottom: 930 px <= 989 px`; `"Nothing quite right?"` below fold at `991 px`) |
| Phone `390×844` (CSS px / visual at 0.9 zoom) | 4785 px (4307 px) | 1559 px (1403 px) | −67.4% | Stacked lead + single-column rows + horizontally scrollable Themes strip (`760 px` inside `433 px`) |

All captured views passed `inspectColourFamilies` (0 violations), zero sideways document overflow, and zero page errors across Latte, Foundry, and Autumn in light and dark modes.

## Browse — before vs after (Desktop 1440×1000)

| Mode | Before | After |
| --- | --- | --- |
| Light | ![](before-browse-1440-light.png) | ![](after-browse-1440-light.png) |
| Dark | ![](before-browse-1440-dark.png) | ![](after-browse-1440-dark.png) |

## Browse — before vs after (Phone 390×844)

| Mode | Before | After (top) | After (scrolled to Themes strip & build band) |
| --- | --- | --- | --- |
| Light | ![](before-browse-390-light.png) | ![](after-browse-390-light.png) | ![](after-browse-390-themes-light.png) |
| Dark | ![](before-browse-390-dark.png) | ![](after-browse-390-dark.png) | ![](after-browse-390-themes-dark.png) |

## Installed view (with Updates available)

| Mode | Desktop 1440×1000 | Phone 390×844 |
| --- | --- | --- |
| Light | ![](after-installed-1440-light.png) | ![](after-installed-390-light.png) |
| Dark | ![](after-installed-1440-dark.png) | ![](after-installed-390-dark.png) |

## Search with results

| Mode | Desktop 1440×1000 | Phone 390×844 |
| --- | --- | --- |
| Light | ![](after-search-1440-light.png) | ![](after-search-390-light.png) |
| Dark | ![](after-search-1440-dark.png) | ![](after-search-390-dark.png) |

## Theme token inheritance spot check (Foundry)

| Light | Dark |
| --- | --- |
| ![](theme-foundry-1440-light.png) | ![](theme-foundry-1440-dark.png) |
