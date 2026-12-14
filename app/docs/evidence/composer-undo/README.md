# Composer undo after a redraw

In a fixture thread, place the caret after `Review the`, press **Shift+Enter**,
then press **Ctrl+Z**. Before the fix, the split survives undo. After the fix,
the composer restores `Review the draft` on one line.

| View | Width and mode | Before | After |
| --- | --- | --- | --- |
| Inline composer | 390px light | [Before](composer-390-light-before.jpg) | [After](composer-390-light-after.jpg) |
| Inline composer | 390px dark | [Before](composer-390-dark-before.jpg) | [After](composer-390-dark-after.jpg) |
| Inline composer | 1440px light | [Before](composer-1440-light-before.jpg) | [After](composer-1440-light-after.jpg) |
| Inline composer | 1440px dark | [Before](composer-1440-dark-before.jpg) | [After](composer-1440-dark-after.jpg) |
| Expanded editor | 390px light | [Before](editor-390-light-before.jpg) | [After](editor-390-light-after.jpg) |
| Expanded editor | 390px dark | [Before](editor-390-dark-before.jpg) | [After](editor-390-dark-after.jpg) |
| Expanded editor | 1440px light | [Before](editor-1440-light-before.jpg) | [After](editor-1440-light-after.jpg) |
| Expanded editor | 1440px dark | [Before](editor-1440-dark-before.jpg) | [After](editor-1440-dark-after.jpg) |

To regenerate from `app/`, set `COMPOSER_UNDO_BASELINE` to a ref before the fix,
`COMPOSER_UNDO_EVIDENCE` to an output directory, and `LOAM_PLAYWRIGHT` and
`LOAM_CHROME` to Playwright and Chromium. Run
`node tools/capture-composer-undo.mjs`. It uses the pre-fix `compose.js` for the
before shots and checks the draft value with each capture.
