# Take a photo: a camera row in the + sheet

The composer's + sheet on a phone has a **Take a photo** row ("Opens your
camera") directly under **Photo or video**, whose subtitle is now "From your
library". The new row opens a third hidden chooser (`#pick-camera`, or
`#side-pick-camera` in the side panel) with `accept="image/*"`,
`capture="environment"` and no `multiple`. The library chooser is unchanged
(no `capture`, images and video, several at once). The reason for the extra
row is Android Chrome. It sends a mixed image-and-video `accept` with
`multiple` to the system photo picker, which often has no camera.

The row is drawn only when the page's device kind is `phone`. That is a coarse
primary pointer, written as `data-device-kind` by `public/theme-boot.js`. A
desktop ignores `capture` and would open a second file picker, so a desktop
popover, including a narrow desktop window, has no new row.
A photo from the row goes through `host.picked` like any other picked image.

| | before | after |
|---|---|---|
| 390 light | ![](before-plus-390-light.png) | ![](after-plus-390-light.png) |
| 390 dark | ![](before-plus-390-dark.png) | ![](after-plus-390-dark.png) |
| 1440 light | ![](before-plus-1440-light.png) | ![](after-plus-1440-light.png) |
| 1440 dark | ![](before-plus-1440-dark.png) | ![](after-plus-1440-dark.png) |

`after-taken-390-light.png` shows a file set on the camera chooser in a
browser test, after it joined the draft as an attachment chip.

Headless Chromium cannot open a real camera. Whether a device opens the camera
from this row has to be checked on a phone.

## Reproduce

```sh
CAMERA_ROW_EVIDENCE=docs/evidence/take-a-photo \
  LOAM_PLAYWRIGHT=/path/to/playwright-core/index.mjs \
  LOAM_CHROME=/usr/bin/chromium-headless-shell \
  node test/camera-row-browser.mjs
```

Run the same script in a `git archive` of the commit before to get the
"before" pictures. `test/camera-row.test.js` is the unit check, and it runs
in `npm test`.
