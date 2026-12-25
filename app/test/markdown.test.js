// The renderer, read back node by node.
//
// The rule this file exists to hold is that **no reply ever becomes HTML**.
// `markdown.js` builds elements and text nodes and never a string of markup,
// so the two payloads below — an `<img onerror=…>` and a `<script>` — come out
// as characters in a text node. That is asserted twice: that the characters are
// on the screen, and that no `img` or `script` element exists anywhere in the
// tree. The second is the one that would catch a future rewrite that reached
// for `innerHTML`.
//
// What is fixture: the DOM is `test/fakedom.js`, so nothing here proves how a
// browser paints a heading. What it proves is which nodes the page is handed.

import test from 'node:test'
import assert from 'node:assert/strict'

import { installDom } from './fakedom.js'

installDom()
const { markdown, strip, safeHref, imageRefs, setVaultUrls, fileRef } = await import('../public/markdown.js')

// A tree small enough to read in a failure message: `p(strong("x"))`.
function shape(node) {
  if (node.nodeType === 3) return JSON.stringify(node.nodeValue)
  const attrs = node.attributes
    .filter((a) => a.name !== 'class')
    .map((a) => `${a.name}=${a.value}`)
    .join(' ')
  const cls = node.getAttribute('class')
  const head = `${node.tag}${cls ? `.${cls}` : ''}${attrs ? `[${attrs}]` : ''}`
  return `${head}(${node.childNodes.map(shape).join(',')})`
}

const draw = (src) => markdown(src).map(shape).join(' ')
const words = (src) => markdown(src).map((n) => n.textContent ?? n.nodeValue).join('\n')

// Every element in the tree, by tag, so "there is no script element" is a thing
// a test can say.
function tagsIn(nodes, out = []) {
  for (const node of nodes) {
    if (node.nodeType !== 1) continue
    out.push(node.tag)
    tagsIn(node.childNodes, out)
  }
  return out
}

// ------------------------------------------------------------------- safety

test('an HTML tag in a reply is characters on the screen, not a tag', () => {
  const nodes = markdown('Here is one: <img src=x onerror=alert(1)>')
  assert.equal(words('Here is one: <img src=x onerror=alert(1)>'), 'Here is one: <img src=x onerror=alert(1)>')
  assert.deepEqual(tagsIn(nodes), ['p'], 'a tag in a reply became an element')
})

test('a script in a reply is characters on the screen, not a script', () => {
  const src = '<script>alert("xss")</script>'
  const nodes = markdown(src)
  assert.equal(words(src), src)
  assert.deepEqual(tagsIn(nodes), ['p'], 'a script in a reply became an element')
})

test('markup inside a code fence is code, and still not markup', () => {
  const nodes = markdown('```html\n<script>alert(1)</script>\n```')
  assert.equal(shape(nodes[0]), 'pre(code.lang-html("<script>alert(1)</script>"))')
  assert.deepEqual(tagsIn(nodes), ['pre', 'code'])
})

test('only http, https and mailto become links', () => {
  assert.equal(safeHref('https://example.com/a?b=c#d'), 'https://example.com/a?b=c#d')
  assert.equal(safeHref('HTTP://EXAMPLE.COM'), 'HTTP://EXAMPLE.COM')
  assert.equal(safeHref('mailto:someone@example.com'), 'mailto:someone@example.com')
  assert.equal(safeHref('javascript:alert(1)'), null)
  assert.equal(safeHref('data:text/html,<script>alert(1)</script>'), null)
  assert.equal(safeHref('vbscript:msgbox(1)'), null)
  // The tab is the trick: a check that only looked at the first characters
  // would let this through, and a browser would strip the tab and run it.
  assert.equal(safeHref('java\tscript:alert(1)'), null)
  assert.equal(safeHref(' \n javascript:alert(1)'), null)
  // No scheme at all is not a link either: a relative path is the agent
  // talking about a file, and this page cannot follow one.
  assert.equal(safeHref('./notes/readme.md'), null)
  assert.equal(safeHref('//example.com'), null)
})

test('a link this app will not follow is left as the markdown it was written as', () => {
  assert.equal(draw('[click me](javascript:alert(1))'), 'p("[click me](javascript:alert(1))")')
  assert.equal(draw('see [the file](./src/app.js) for it'), 'p("see [the file](./src/app.js) for it")')
})

test('a link opens in a new tab and takes nothing with it', () => {
  assert.equal(
    draw('[the docs](https://example.com/docs)'),
    'p(a[href=https://example.com/docs target=_blank rel=noopener noreferrer]("the docs"))',
  )
})

test('an autolink is a link, and an angle bracket that is not one is text', () => {
  assert.equal(draw('<https://example.com>'), 'p(a[href=https://example.com target=_blank rel=noopener noreferrer]("https://example.com"))')
  assert.equal(draw('<javascript:alert(1)>'), 'p("<javascript:alert(1)>")')
})

test('an image is the link it points at, and nothing is fetched', () => {
  const nodes = markdown('![a diagram](https://example.com/d.png)')
  assert.deepEqual(tagsIn(nodes), ['p', 'a'])
  assert.equal(words('![a diagram](https://example.com/d.png)'), 'a diagram')
})

// The rule stated as a property rather than as examples: whatever an agent
// says, the page can only end up with these elements and these attributes, and
// an `href` can only ever be one of three schemes. The text is nonsense on
// purpose and the generator is deterministic, so a failure is reproducible.
test('no reply, however it is written, can produce anything but these nodes', () => {
  const bits = [
    '*', '**', '_', '~', '~~', '`', '[', ']', '(', ')', '<', '>', '#', '-', '1.', ' ', '\n', '\\', '!', 'x', '"', "'",
    'javascript:alert(1)', 'JaVaScRiPt:x', 'data:text/html,x', 'java\tscript:alert(1)',
    'https://ok', '//evil.example', '<img src=x onerror=alert(1)>', '<script>', '</script>', '```', 'onerror=',
    // The table's own characters, so the block added on 2026-09-22 is inside
    // this rule and not beside it.
    '|', '---', ':--', '--:', '| a |',
  ]
  const ALLOWED = new Set(['p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'pre', 'code', 'ul', 'ol', 'li', 'blockquote', 'hr', 'a', 'strong', 'em', 'del', 'br', 'div', 'table', 'thead', 'tbody', 'tr', 'th', 'td'])
  const ATTRS = new Set(['class', 'href', 'target', 'rel', 'data-col', 'data-wrap', 'data-nowrap'])

  let seed = 20260918
  const next = (n) => {
    seed ^= (seed << 13) & 0xffffffff
    seed >>>= 0
    seed ^= seed >>> 17
    seed ^= (seed << 5) & 0xffffffff
    seed >>>= 0
    return seed % n
  }

  const tags = new Set()
  const attrs = new Set()
  const hrefs = new Set()
  const walk = (node) => {
    if (node.nodeType !== 1) return
    tags.add(node.tag)
    for (const attr of node.attributes) {
      attrs.add(attr.name)
      if (attr.name === 'href') hrefs.add(attr.value)
    }
    for (const child of node.childNodes) walk(child)
  }

  for (let i = 0; i < 4000; i += 1) {
    let src = ''
    for (let j = 0, len = 1 + next(25); j < len; j += 1) src += bits[next(bits.length)]
    for (const node of markdown(src)) walk(node)
  }

  assert.deepEqual([...tags].filter((t) => !ALLOWED.has(t)), [], 'an element the page never asked for')
  assert.deepEqual([...attrs].filter((a) => !ATTRS.has(a)), [], 'an attribute the page never asked for')
  assert.deepEqual([...hrefs].filter((h) => !/^(https?|mailto):/i.test(h)), [], 'a link this app said it would not follow')
  // The generator is only worth anything if it actually reached the interesting
  // shapes, so it says what it drew.
  assert.equal(tags.has('a'), true)
  assert.equal(tags.has('pre'), true)
  assert.equal(tags.has('strong'), true)
  assert.equal(tags.has('table'), true)
})

// -------------------------------------------------------------------- blocks

test('paragraphs are paragraphs and a line break inside one is a break', () => {
  assert.equal(draw('one\ntwo\n\nthree'), 'p("one",br(),"two") p("three")')
})

test('a document (soft) joins hard-wrapped lines with a space', () => {
  const soft = (src) => markdown(src, { soft: true }).map(shape).join(' ')
  assert.equal(soft('in light and in dark, with\nFraunces for its headings.'), 'p("in light and in dark, with"," ","Fraunces for its headings.")')
  // A chat reply keeps its newline as a break.
  assert.equal(draw('one\ntwo'), 'p("one",br(),"two")')
})

test('headings come out at their level', () => {
  assert.equal(draw('# One\n\n## Two\n\n###### Six'), 'h1("One") h2("Two") h6("Six")')
  // A hash with no space is a hash.
  assert.equal(draw('#tag'), 'p("#tag")')
})

test('bold, italic, both, and struck through', () => {
  assert.equal(draw('**Shaun, Monday.**'), 'p(strong("Shaun, Monday."))')
  assert.equal(draw('*soft*'), 'p(em("soft"))')
  assert.equal(draw('_soft_'), 'p(em("soft"))')
  assert.equal(draw('***both***'), 'p(strong(em("both")))')
  assert.equal(draw('~~gone~~'), 'p(del("gone"))')
  assert.equal(draw('a **b** c'), 'p("a ",strong("b")," c")')
})

test('a star that is not a delimiter is a star', () => {
  assert.equal(draw('2 * 3 * 4'), 'p("2 * 3 * 4")')
  assert.equal(draw('an_identifier_name'), 'p("an_identifier_name")')
  assert.equal(draw('\\*not bold\\*'), 'p("*not bold*")')
})

test('inline code is code, and the marks inside it are not marks', () => {
  assert.equal(draw('run `npm test` now'), 'p("run ",code("npm test")," now")')
  assert.equal(draw('`**not bold**`'), 'p(code("**not bold**"))')
  // A double-backtick span can hold a backtick.
  assert.equal(draw('``a ` b``'), 'p(code("a ` b"))')
  // An unclosed backtick is a backtick.
  assert.equal(draw('a ` b'), 'p("a ` b")')
})

test('a fenced block keeps its lines, and its language is a class', () => {
  assert.equal(draw('```js\nconst a = 1\nconst b = 2\n```'), 'pre(code.lang-js("const a = 1\\nconst b = 2"))')
  assert.equal(draw('```\nplain\n```'), 'pre(code("plain"))')
  // The fence's info string is an agent's word and is never trusted further.
  assert.equal(draw('```js onerror="x"\nq\n```'), 'pre(code.lang-js("q"))')
})

test('a fence that has not closed yet is already a code block', () => {
  // This is what a message mid-stream looks like.
  assert.equal(draw('```py\nimport os'), 'pre(code.lang-py("import os"))')
})

test('lists, ordered and not, and one inside another', () => {
  assert.equal(draw('- one\n- two'), 'ul(li("one"),li("two"))')
  assert.equal(draw('1. one\n2. two'), 'ol(li("one"),li("two"))')
  assert.equal(draw('3. three\n4. four'), 'ol[start=3](li("three"),li("four"))')
  assert.equal(draw('- one\n  - deeper\n- two'), 'ul(li("one",ul(li("deeper"))),li("two"))')
  assert.equal(draw('- a **bold** item'), 'ul(li("a ",strong("bold")," item"))')
})

test('a list with air in it keeps the air, and stays one list', () => {
  assert.equal(draw('- one\n\n- two'), 'ul(li(p("one")),li(p("two")))')
})

test('a list can start straight after a paragraph, the way an agent writes one', () => {
  assert.equal(draw('I did three things:\n- one\n- two'), 'p("I did three things:") ul(li("one"),li("two"))')
})

test('a quote is a quote, and a line in it that forgot its mark is still in it', () => {
  assert.equal(draw('> it said this\n> and this'), 'blockquote(p("it said this",br(),"and this"))')
  assert.equal(draw('> it said this\nand this'), 'blockquote(p("it said this",br(),"and this"))')
})

test('a rule is a rule and three dashes are not a list', () => {
  assert.equal(draw('a\n\n---\n\nb'), 'p("a") hr() p("b")')
})

// ------------------------------------------------------------------ tables
//
// The owner, 2026-09-22: "render tables in the chat beautifully". They were the
// one thing agents write often that this renderer left as the pipes it was
// written with. What is fixture here is the same as everywhere else in this
// file: these are the nodes the page is handed, and the padding, the rule
// between the rows and the sideways scroll are read out of the stylesheet in
// `test/style.test.js` instead.

test('a three-column table is a table, header and body apart', () => {
  const src = ['| Agent | Chats | Spend |', '| --- | --- | --- |', '| Scout | 12 | $3.40 |', '| Sable | 3 | $0.18 |'].join('\n')
  assert.equal(
    draw(src),
    'div.tablewrap(' +
      'table(' +
      'thead(tr(th[data-col=compact]("Agent"),th.ta-right[data-col=compact]("Chats"),th.ta-right[data-col=compact]("Spend")))' +
      ',tbody(' +
      'tr(td[data-col=compact]("Scout"),td.ta-right[data-col=compact]("12"),td.ta-right[data-col=compact]("$3.40"))' +
      ',tr(td[data-col=compact]("Sable"),td.ta-right[data-col=compact]("3"),td.ta-right[data-col=compact]("$0.18"))' +
      ')))',
  )
})

test('columns classify compact, medium, prose, short cells in mixed columns, and long headers', () => {
  const src = [
    '| Operation | Time | What happened during this rollout |',
    '| --- | --- | --- |',
    '| Build image | 4 min 10 s | Rebuilt the worker image and pushed layers to the registry. |',
    '| Health check | Waiting for probe reply | OK |',
  ].join('\n')
  const table = markdown(src)[0].childNodes[0]
  const ths = table.childNodes[0].childNodes[0].childNodes
  assert.deepEqual(ths.map((n) => n.getAttribute('data-col')), ['compact', 'medium', 'prose'])
  assert.deepEqual(ths.map((n) => n.hasAttribute('data-wrap')), [false, false, true])

  const row1 = table.childNodes[1].childNodes[0].childNodes
  const row2 = table.childNodes[1].childNodes[1].childNodes
  assert.deepEqual(row1.map((n) => n.hasAttribute('data-nowrap')), [false, true, false])
  assert.deepEqual(row2.map((n) => n.hasAttribute('data-nowrap')), [false, false, true])
})

test('the dashes say how a column lines up, and a column of numbers says so itself', () => {
  // Asked for: left, centre, right. The fourth column asks for nothing and is
  // all numbers, so it is lined up on the right without being told.
  const src = ['| a | b | c | d |', '| :-- | :-: | --: | --- |', '| one | two | three | 4 |'].join('\n')
  const head = markdown(src)[0].childNodes[0].childNodes[0].childNodes[0]
  assert.deepEqual(
    head.childNodes.map((cell) => cell.getAttribute('class')),
    ['ta-left', 'ta-center', 'ta-right', 'ta-right'],
  )
  // And one cell of prose in a column is a column of prose: nothing in it is
  // moved to the right, because the guess is only ever made when it is safe.
  const mixed = ['| a | b |', '| --- | --- |', '| one | 4 |', '| two | later |'].join('\n')
  const row = markdown(mixed)[0].childNodes[0].childNodes[1].childNodes[0]
  assert.deepEqual(row.childNodes.map((cell) => cell.getAttribute('class')), [null, null])
})

test('a cell is markdown, and a pipe a writer meant is a pipe', () => {
  const src = ['| what | how |', '| --- | --- |', '| **bold** and `code` | a \\| b |'].join('\n')
  assert.equal(
    draw(src),
    'div.tablewrap(table(' +
      'thead(tr(th[data-col=compact]("what"),th[data-col=compact]("how")))' +
      ',tbody(tr(td[data-col=compact](strong("bold")," and ",code("code")),td[data-col=compact]("a | b"))))' +
      ')',
  )
})

test('a long cell is one cell, and a short row is padded to the header', () => {
  const long = 'a cell with a great deal of prose in it, which is what makes a table wider than a phone'
  const src = ['| one | two | three |', '| --- | --- | --- |', `| ${long} | b |`].join('\n')
  const body = markdown(src)[0].childNodes[0].childNodes[1]
  assert.equal(body.childNodes.length, 1, 'the row was split')
  assert.deepEqual(body.childNodes[0].childNodes.map((c) => c.textContent), [long, 'b', ''])
})

test('a table can follow a sentence with no blank line, and ends where it ends', () => {
  const src = ['Here is what ran:', '| a | b |', '| --- | --- |', '| 1 | 2 |', 'and that was all.'].join('\n')
  assert.equal(
    draw(src),
    'p("Here is what ran:") ' +
      'div.tablewrap(table(thead(tr(th.ta-right[data-col=compact]("a"),th.ta-right[data-col=compact]("b"))),tbody(tr(td.ta-right[data-col=compact]("1"),td.ta-right[data-col=compact]("2"))))) ' +
      'p("and that was all.")',
  )
})

test('pipes that are not a table are still the characters they were', () => {
  // No delimiter row, so it is a paragraph — which is what it was before
  // tables existed and what it has to stay.
  assert.equal(draw('| a | b |\n| c | d |'), 'p("| a | b |",br(),"| c | d |")')
  // And a table's own markup can still never become an element of the page's
  // choosing: the cells are text nodes like everything else here.
  const nodes = markdown('| a |\n| --- |\n| <script>x</script> |')
  assert.deepEqual(tagsIn(nodes), ['div', 'table', 'thead', 'tr', 'th', 'tbody', 'tr', 'td'])
})

test('the status box gets a table as its words, not as its pipes', () => {
  assert.equal(strip('| a | b |\n| --- | --- |\n| 1 | 2 |'), 'a b 1 2')
})

test('four spaces after a blank line is code; a wrapped sentence is not', () => {
  assert.equal(draw('    indented()'), 'pre(code("indented()"))')
  assert.equal(draw('a sentence\n    that wrapped'), 'p("a sentence",br(),"that wrapped")')
})

test('nothing in, nothing out', () => {
  assert.deepEqual(markdown(''), [])
  assert.deepEqual(markdown('   \n\n  '), [])
  assert.deepEqual(markdown(null), [])
})

// ------------------------------------------------------------------- stripped

test('the status box gets the words without the marks', () => {
  assert.equal(strip('**Shaun, Monday.** The build is green.'), 'Shaun, Monday. The build is green.')
  assert.equal(strip('# Done\n\n- one\n- two'), 'Done one two')
  assert.equal(strip('see `src/app.js`'), 'see src/app.js')
  assert.equal(strip('[the docs](https://example.com)'), 'the docs')
  assert.equal(strip('a line\nand another'), 'a line and another')
  assert.equal(strip(null), null)
  assert.equal(strip(''), '')
})

// ------------------------------------------------------- the copy buttons
//
// A code block and a table are handed to the page's `copy` with their source —
// the code as written, the table as the rows it was written in — and the node it
// answers goes in the block's corner. Without `copy` nothing is wrapped, which is
// the person's own bubble.
test('a code block and a table carry their source to the copy button, and nothing else does', () => {
  const asked = []
  const copy = (source, what) => {
    asked.push([what, source])
    return document.createElement('button')
  }
  const src = ['Here:', '', '```js', 'const a = 1', '  const b = 2', '```', '', '  | a | b |', '  |---|---|', '  | 1 | **2** |', '', '- a list', '', '  ```', '  inside', '  ```'].join('\n')
  const nodes = markdown(src, { copy })
  assert.deepEqual(asked, [
    ['code', 'const a = 1\n  const b = 2'],
    ['table', '| a | b |\n|---|---|\n| 1 | **2** |'],
    ['code', 'inside'],
  ])
  const frames = nodes.filter((n) => n.nodeName === 'DIV')
  assert.deepEqual(frames.map((n) => n.getAttribute('class')), ['block code-frame', 'block table-frame'])
  assert.deepEqual(frames.map((n) => n.childNodes.map((c) => c.nodeName)), [['PRE', 'BUTTON'], ['DIV', 'BUTTON']])

  const plain = markdown(src)
  assert.deepEqual(plain.map((n) => n.nodeName), ['P', 'PRE', 'DIV', 'UL'])
  assert.equal(plain[2].getAttribute('class'), 'tablewrap')
})

// --------------------------------------------------- parse cache isolation

function elementsOf(nodes, out = []) {
  for (const node of nodes) {
    if (node.nodeType !== 1) continue
    out.push(node)
    elementsOf(node.childNodes, out)
  }
  return out
}

const fileLinksIn = (nodes) =>
  elementsOf(nodes).filter((n) => n.tag === 'a' && (n.getAttribute('class') ?? '').split(' ').includes('filelink'))

test('parse cache does not poison wiki-links, path links or embeds after imageRefs() or strip()', () => {
  const onLink = () => {}

  const withImage = 'Rebuilt [[Notes/guide.html|Getting started]], see [plan](/files/vault/plan.md), `/srv/notes/a.md` and ![[shot.png]].\n\n![preview](Images/shot.png)'
  assert.deepEqual(imageRefs(withImage), [{ alt: 'preview', dest: 'Images/shot.png' }])
  const afterImages = markdown(withImage, { onLink, chatLinks: true })
  assert.deepEqual(
    fileLinksIn(afterImages).map((a) => a.textContent),
    ['Getting started', 'plan', '/srv/notes/a.md', 'shot.png'],
  )

  const latest = 'Updated [[Notes/handbook.md|the handbook]] and [summary](/files/vault/summary.md).'
  assert.equal(strip(latest), latest)
  const afterStrip = markdown(latest, { onLink, chatLinks: true })
  assert.deepEqual(
    fileLinksIn(afterStrip).map((a) => a.textContent),
    ['the handbook', 'summary'],
  )

  // Calling without linking after linking must not inherit filelinks from the cache.
  assert.equal(fileLinksIn(markdown(latest)).length, 0)
  assert.equal(strip(latest), latest)
})

test('parse cache keeps linking.from, vaultUrls, images, soft breaks, vault mode and anchors independent', () => {
  const onLink = () => {}

  // Relative links depend on `from` (Files preview vs chat).
  const rel = 'Read [next](../b.md) and [[Notes/a|Note A]].'
  assert.deepEqual(fileLinksIn(markdown(rel, { onLink })).map((a) => a.textContent), ['Note A'])
  assert.deepEqual(
    fileLinksIn(markdown(rel, { onLink, from: { root: 'vault', path: 'Notes/a.md' } })).map((a) => a.textContent),
    ['next', 'Note A'],
  )
  assert.deepEqual(fileLinksIn(markdown(rel, { onLink })).map((a) => a.textContent), ['Note A'])

  // Vault URLs can arrive after a message was already parsed.
  const vaultLink = 'Open [the doc](https://notes.example.org/doc.md).'
  setVaultUrls([])
  try {
    assert.equal(fileLinksIn(markdown(vaultLink, { onLink })).length, 0)
    setVaultUrls(['https://notes.example.org'])
    assert.deepEqual(fileLinksIn(markdown(vaultLink, { onLink })).map((a) => a.textContent), ['the doc'])
    setVaultUrls([])
    assert.equal(fileLinksIn(markdown(vaultLink, { onLink })).length, 0)
  } finally {
    setVaultUrls([])
  }

  // `images`, `soft`, `vault` and `anchors` apply cleanly across repeated parses of identical text.
  const imgText = 'See [[Notes/pic|the pic]] ![alt](/files/vault/pic.png)'
  assert.deepEqual(imageRefs(imgText), [{ alt: 'alt', dest: '/files/vault/pic.png' }])
  const drawn = markdown(imgText, {
    onLink,
    chatLinks: true,
    images: {
      draw: (alt) => {
        const el = document.createElement('figure')
        el.setAttribute('data-alt', alt)
        return el
      },
      group: (list) => {
        const wrap = document.createElement('div')
        wrap.setAttribute('class', 'reply-figures')
        for (const el of list) wrap.appendChild(el)
        return wrap
      },
    },
  })
  assert.equal(elementsOf(drawn).filter((n) => n.tag === 'figure').length, 1)
  assert.deepEqual(fileLinksIn(drawn).map((a) => a.textContent), ['the pic'])
  const fallback = markdown(imgText, { onLink, chatLinks: true })
  assert.equal(elementsOf(fallback).filter((n) => n.tag === 'figure').length, 0)
  assert.deepEqual(fileLinksIn(fallback).map((a) => a.textContent), ['the pic', 'alt'])

  const wrapped = 'first line\nsecond line'
  assert.equal(markdown(wrapped, { soft: true }).map(shape).join(' '), 'p("first line"," ","second line")')
  assert.equal(markdown(wrapped).map(shape).join(' '), 'p("first line",br(),"second line")')
  assert.equal(markdown(wrapped, { soft: true }).map(shape).join(' '), 'p("first line"," ","second line")')

  const note = '## Next steps\n\n- [ ] task #plan ![[shot.png]] [rel](../b.md)'
  strip(note)
  const chatNodes = markdown(note, { onLink, chatLinks: true })
  assert.equal(elementsOf(chatNodes).find((n) => n.tag === 'h2').getAttribute('data-anchor'), null)
  assert.equal(elementsOf(chatNodes).filter((n) => n.getAttribute('class') === 'md-tag').length, 0)
  assert.equal(elementsOf(chatNodes).find((n) => n.tag === 'input').hasAttribute('disabled'), true)
  assert.deepEqual(fileLinksIn(chatNodes).map((a) => a.textContent), ['shot.png'])

  const previewNodes = markdown(note, {
    onLink,
    from: { root: 'vault', path: 'Notes/a.md' },
    anchors: true,
    vault: true,
    onTask: () => {},
    embed: (target) => {
      const el = document.createElement('img')
      el.setAttribute('data-embed', target)
      return el
    },
  })
  assert.equal(elementsOf(previewNodes).find((n) => n.tag === 'h2').getAttribute('data-anchor'), 'next-steps')
  assert.deepEqual(elementsOf(previewNodes).filter((n) => n.getAttribute('class') === 'md-tag').map((n) => n.textContent), ['#plan'])
  assert.equal(elementsOf(previewNodes).find((n) => n.tag === 'input').hasAttribute('disabled'), false)
  assert.equal(elementsOf(previewNodes).filter((n) => n.getAttribute('data-embed') === 'shot.png').length, 1)
  assert.deepEqual(fileLinksIn(previewNodes).map((a) => a.textContent), ['rel'])
  // File links in previews match chats: one inline link with no side-panel button or Open-in-Files tooltip.
  const prevWidth = globalThis.innerWidth
  globalThis.innerWidth = 1440
  try {
    const widePreview = markdown('Read [[Notes/plan|the plan]] and [site](https://example.org/docs).', { onLink, from: { root: 'vault', path: 'Notes/a.md' } })
    assert.equal(elementsOf(widePreview).filter((n) => (n.getAttribute('class') ?? '').includes('filelink-side')).length, 0)
    const links = fileLinksIn(widePreview)
    assert.equal(links.length, 1)
    assert.equal(links[0].getAttribute('title'), null)
  } finally {
    globalThis.innerWidth = prevWidth
  }
})

test('safeHref accepts plugin app paths (/x/<id>/…) and in-app settings/market/activity routes without falling through to fileRef', () => {
  for (const href of [
    '/x/property-preview/',
    '/x/property-preview',
    '/x/property-preview/listings/42?city=lisbon#results',
    '/x/property-preview?sort=price#top',
    '/settings',
    '/settings/plugins',
    '/settings/plugins/read-aloud',
    '/settings/connections',
    '/activity',
    '/market',
    '/market/pocket-sync',
    '/?modal=settings',
    '/?modal=settings&section=plugins&provider=read-aloud',
    '/?modal=market&listing=pocket-sync',
    '/?modal=activity',
    '/?screen=activity',
    '/?chats=archived',
  ]) {
    assert.equal(safeHref(href), href, `expected safeHref to accept ${href}`)
  }
  for (const rejected of [
    '/x/',
    '/x/property-preview/../secret',
    '/x/property-preview/./index.html',
    '/settings/..',
    '/market/../etc',
    '/files/vault/Notes/plan.md',
    '/home/user/notes.md',
    '/',
    '/?unrelated=1',
    '//example.com/x/app/',
  ]) {
    assert.equal(safeHref(rejected), null, `expected safeHref to reject ${rejected}`)
  }

  const fileCalls = []
  const onLink = (ref) => fileCalls.push(ref)
  const nodes = markdown(
    'Try [Property Search](/x/property-preview/listings/42?city=lisbon#top), check [Plugins](/settings/plugins) or [Connections](/?modal=settings&section=connections), and read [the plan](/files/vault/Notes/plan.md).',
    { onLink },
  )
  const anchors = []
  const walk = (n) => {
    if (n.nodeType !== 1) return
    if (n.tag === 'a') anchors.push(n)
    for (const c of n.childNodes) walk(c)
  }
  for (const n of nodes) walk(n)
  assert.equal(anchors.length, 4)
  assert.equal(anchors[0].getAttribute('href'), '/x/property-preview/listings/42?city=lisbon#top')
  assert.equal(anchors[0].getAttribute('class'), null)
  assert.equal(anchors[0].getAttribute('target'), null)
  assert.equal(anchors[1].getAttribute('href'), '/settings/plugins')
  assert.equal(anchors[1].getAttribute('class'), null)
  assert.equal(anchors[2].getAttribute('href'), '/?modal=settings&section=connections')
  assert.equal(anchors[2].getAttribute('class'), null)
  assert.equal(anchors[3].getAttribute('class'), 'filelink')
  anchors[3].fire('click')
  assert.deepEqual(fileCalls, ['/files/vault/Notes/plan.md'])
})

test('fileRef reads a file:// URL as the absolute path it names, left encoded for the host', () => {
  assert.equal(fileRef('file:///example/vault/Boards/Chat%20board.md'), '/example/vault/Boards/Chat%20board.md')
  assert.equal(fileRef('file://localhost/example/vault/a.md'), '/example/vault/a.md')
  assert.equal(fileRef('file://otherhost/path/file.py'), null)
  assert.equal(safeHref('file:///example/vault/a.md'), null)
})

test('fileRef strips local file:// fragments and keeps an encoded # in the name', () => {
  assert.equal(fileRef('file:///path/file.py#L541-L562'), '/path/file.py')
  assert.equal(fileRef('file://localhost/path/file.py#L3'), '/path/file.py')
  assert.equal(fileRef('file:///path/file%20name.py#L3'), '/path/file%20name.py')
  assert.equal(fileRef('file:///path/file%23name.py#L3'), '/path/file%23name.py')
  assert.equal(fileRef('file:///path/what%3F.md'), '/path/what%3F.md')
  assert.equal(fileRef('file://otherhost/path/file.py#L3'), null)
  assert.equal(fileRef('file:///path/file.py?view=text#L3'), null)
  assert.equal(fileRef('file:///path/file.py#L\t3'), null)
  assert.equal(fileRef('file:///path/file%00.py#L3'), null)
  assert.equal(safeHref('file:///path/file.py#L3'), null)
})

test('a local file:// link with a line fragment opens the file from chat', () => {
  const refs = []
  const nodes = markdown('[source](file:///path/file.py#L541-L562)', {
    onLink: (ref) => refs.push(ref),
    chatLinks: true,
  })
  const [link] = fileLinksIn(nodes)
  assert.equal(link?.textContent, 'source')
  assert.equal(link.getAttribute('href'), '#')
  link.fire('click')
  assert.deepEqual(refs, ['/path/file.py'])
})
