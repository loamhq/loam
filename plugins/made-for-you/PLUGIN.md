---
id: made-for-you
name: Made for You
version: 1.0.0
author: Loam contributors
api: 0
kind: [extension]
default_on: true
description: "Now and then, an agent makes you an app you didn't ask for, around something it noticed in your life. At most one a month, using some of your agents' usage."
icon: assets/icon.svg
places: []
overrides: []
touches:
  network: []
  record: none
  memory: none
  server: false
contributes:
  settings.entry:
    - key: maker
      label: Who makes them
      source: agents
  agent.prompt:
    - lanes: [persona]
      text: >-
        Now and then one agent, the maker,
        builds the owner an app they did not ask for, around a job it saw in
        their life. Every agent helps it see. At your daily reflection, and
        never in the middle of a conversation, keep `app-ideas.md` in your
        workspace: jobs an app could do for them as you see them from where
        you stand, what pointed you to each, and how sure you are. The first
        time, start it from what you already know of them. Its shape is
        yours, and an empty day adds nothing. The maker reads every agent's
        list. If you are the maker, the shared skill `made-for-you` is how.
        Once a year the maker also makes the owner their year, and every agent
        brings its part: the skill `their-year`.
    - lanes: [persona]
      text: >-
        The Made for You maker on this Loam is **{setting.maker.label}**.
---

Now and then, an app arrives that one of your agents made for you. You didn't
ask for it. It does a job your agents noticed in your life, it's built from
your own things, and it works when you first open it. If you don't want it,
tell the agent and it's gone.

- **Who makes them** chooses which agent builds. By default it is your starter
  agent.
- Every agent keeps its own short list of ideas; the maker reads them all.
- At most one new app a month; making one uses some of your agents' usage.
- Once a year, as it ends, it also makes you something about your year.
- Turn this off to stop. Apps already made stay until you remove them.

---

## Technical details

Made for You contributes only words to each agent's instructions: one paragraph
explaining the idea lists and one line naming the current maker. It runs no
server, no page code, and makes no network calls.

- **Lists:** each agent keeps `app-ideas.md` in its own workspace at its daily
  reflection.
- **Maker method:** the shipped skills `made-for-you` (`System/Loam/skills/made-for-you/`)
  and `their-year` (`System/Loam/skills/their-year/`).
- **Setting:** `plugin.made-for-you.maker` (`source: agents`), defaulting to
  the install's starter agent (or the default agent if the starter is absent).
- **Off:** turning the plugin off removes both prompt lines from every agent's
  instructions across all providers. Apps already built remain installed until
  removed.
