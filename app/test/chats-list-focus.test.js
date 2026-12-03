import { test } from 'node:test'
import assert from 'node:assert/strict'
import { installDom } from './fakedom.js'
import { createThreads } from '../public/threads.js'

test('showArchived only requests list focus on an actual interactive transition', () => {
  installDom()
  let redraws = 0
  const threads = createThreads({
    api: async () => ({ threads: [], agents: [] }),
    redraw() { redraws++ },
    agents: () => [],
  })

  // Initial state: not archived, no focus requested.
  assert.equal(Boolean(threads.st.archived), false)
  assert.equal(Boolean(threads.st.focusList), false)

  // No-op showArchived(false) (e.g. initial boot or returning to Chats from Files/a thread).
  threads.showArchived(false)
  assert.equal(Boolean(threads.st.archived), false)
  assert.equal(Boolean(threads.st.focusList), false)
  assert.equal(redraws, 0)

  // Booting directly onto /?chats=archived suppresses focus restoration.
  threads.showArchived(true, { focus: false })
  assert.equal(threads.st.archived, true)
  assert.equal(Boolean(threads.st.focusList), false)
  assert.equal(redraws, 1)

  // No-op showArchived(true) while already archived.
  threads.showArchived(true)
  assert.equal(threads.st.archived, true)
  assert.equal(Boolean(threads.st.focusList), false)
  assert.equal(redraws, 1)

  // Real transition Archived -> Chats requests focus on Thread list actions.
  threads.showArchived(false)
  assert.equal(threads.st.archived, false)
  assert.equal(threads.st.focusList, true)
  assert.equal(redraws, 2)

  // Real transition Chats -> Archived requests focus on Back to Chats.
  threads.st.focusList = false
  threads.showArchived(true)
  assert.equal(threads.st.archived, true)
  assert.equal(threads.st.focusList, true)
  assert.equal(redraws, 3)
})
