# Plain `<textarea>` composer with auto-lists

Row one of the composer (`#draft`) and the expanded editor (`#editor-draft`)
are plain `<textarea>` elements wired through `composeField()` in
`public/compose.js`. Markdown formatting (`**bold**`, `` `code` ``, lists)
renders in the sent message (`public/markdown.js`) and stays plain text while
typing so native undo, IME composition, RTL, spellcheck and autocorrect come
from the browser.

Pressing the newline key (`Enter` where Enter makes a line, `Shift+Enter` where
Enter sends, and Android's `beforeinput` `insertLineBreak` / `insertParagraph`
path under IME composition) continues `- `, `* `, `1. ` and `1) ` lists with
preserved indentation and ends a list on an empty item. Edits apply through
`document.execCommand` (with `setRangeText` fallback) so a single `Ctrl/Cmd+Z`
undoes a continuation or restores an ended list marker with a collapsed caret.

## Composer before and after

| | before (`contenteditable`) | after (`<textarea>`) |
|---|---|---|
| 390 light | ![](before-composer-390-light.png) | ![](after-composer-390-light.png) |
| 390 dark | ![](before-composer-390-dark.png) | ![](after-composer-390-dark.png) |
| 1440 light | ![](before-composer-1440-light.png) | ![](after-composer-1440-light.png) |
| 1440 dark | ![](before-composer-1440-dark.png) | ![](after-composer-1440-dark.png) |

## Expanded editor before and after

| | before (`contenteditable`) | after (`<textarea>`) |
|---|---|---|
| 390 light | ![](before-editor-390-light.png) | ![](after-editor-390-light.png) |
| 390 dark | ![](before-editor-390-dark.png) | ![](after-editor-390-dark.png) |
| 1440 light | ![](before-editor-1440-light.png) | ![](after-editor-1440-light.png) |
| 1440 dark | ![](before-editor-1440-dark.png) | ![](after-editor-1440-dark.png) |

## Reproduce

```sh
PLAIN_COMPOSER_EVIDENCE=docs/evidence/plain-composer \
  LOAM_PLAYWRIGHT=/path/to/playwright/index.mjs \
  LOAM_CHROME=/usr/bin/chromium-headless-shell \
  node test/compose-browser.mjs
```
