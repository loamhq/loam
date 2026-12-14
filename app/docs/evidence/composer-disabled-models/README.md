# Composer disabled models and Persian list caret evidence

Captured in headless Chromium against the synthetic fixture host (`test/composer-disabled-models-browser.mjs` and `test/composer-bidi-list-browser.mjs`).

## Disabled and refused models in the composer picker

- **Personal-scope thread (`composer-personal-disabled-{390,1440}-{light,dark}.png`)**: Work-only models (`Houshcode`) are grayed out (`opacity: .52`, `--paper-ink-3`), non-interactive via mouse, touch, and keyboard, and display `"Work threads only · mark this thread as work in its details"`.
- **Work-scope thread (`composer-work-refused-{390,1440}-{light,dark}.png`)**: Eligible work-only models (`Opus`, `GLM-5.3`) remain selectable while refused models (`Sonnet`) are grayed out, disabled, and show `"Refused by Houshcode (403) · try again in a few minutes"`.

## Persian numbered lists and caret placement

- **RTL list item continuation (`composer-rtl-list-caret-{390,1440}-{light,dark}.png`)**: Typing `1. سلام world` and pressing Enter places the caret inside the new empty `<li><br></li>` on the RTL side (`|.2`) with logical `padding-inline-start: 20px`.
- **Bidi plugin repro (`composer-bidi-repro-flip-1440-light.png`)**: With `bidi-text` v1.3.0 enabled, `1. سلام API test` + Enter flips `#draft` to `dir="ltr"` because LTR words outnumber RTL words in `directionOf()`, and exiting a Persian list into `<div class="ln"><br></div>` flips `#draft` to LTR because `markEditor()` filters direct children by `DIV|P|LI` and ignores `<ol>`.
