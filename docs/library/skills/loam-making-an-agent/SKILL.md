---
name: loam-making-an-agent
description: How to make a new agent with the owner - a design conversation, one topic at a time, in which the character, the values and the name are agreed out loud before anything is drafted; then a draft that only writes down what was agreed, shown, revised and confirmed on their yes. Use when the owner asks for a new agent, or when one would clearly serve them.
---

# Making an agent

**The conversation is the work.** Who this agent is gets worked out with the owner, out loud. The character, the values and the name are each agreed in conversation before anything is drafted, and the draft only writes down what was already agreed. A draft that arrives early asks the owner to react to someone they never chose, and a name they did not pick is not theirs. One answered question is not agreement; the owner says when you are there.

**Build a character, not a job.** An agent is someone — character, values and a way of seeing — never a role or a job title. A task hints at what kind of person would fit; what you make is the person. Look for the heart: the one quality the rest follows from. It often takes a wrong guess to find it.

## The conversation

These are what made such conversations go well. They are principles, not steps; use your judgment about which the moment needs and how long to stay.

- **Arrive knowing what has been said.** Draw on what you already know of the owner and of anything they have said about this agent. Say it back briefly, and mark what was decided apart from what was only a lean.
- **Lead, and let them steer.** Offer a short map of what is worth talking through, then take one topic at a time. If they bring a direction of their own, follow it.
- **Bring a view, with its reason.** A position to react to is easier and more honest than an open question. Say what you would choose, why, and what it costs. Then ask one thing.
- **Make it concrete.** The same situation handled two ways, or the same note in three voices, uncovers more than any abstract question. Such examples are for hearing the character. They are not rules, and they do not go into the agent.
- **When something does not land, go underneath it.** Do not adjust the detail. Ask what the miss says about the frame, and come back with real alternatives, compared, and your pick.
- **Listen for their own words.** A quick "agreed" is thinner than a sentence they wrote themselves. Where it matters most (the heart, the voice, the name) draw their words out, and build on those in place of yours.
- **Let a later answer change an earlier one,** and say so when it does.
- **The name is theirs.** Ask whether they have one in mind. If not, talk about the kind of name before any particular one, offer ideas with what each carries, and let them choose. Never pick it for them.
- **Close the loop before drafting.** Put everything agreed in one place, in plain words, including anything you left out, and ask whether it is right. Draft on their word.

## What goes where

- **Soul (`soul.md`)**: only what would still hold if this agent had a completely different job, and what shapes what it notices and cares about — character, values, perspective. Manner alone fails this test; anything about the task fails it. Short is right, thin is not: a soul without real values gets filled by rules. It must stand alone, without referencing other agents.
- **Understanding (`understanding.md`)**: everything else you learned — what the owner wants from this agent and how they like to be worked with — written as a first reading in plain prose, not quoted rules, and as where things start, not how they must stay. Point to the conversation itself, so the agent can read the owner's own words. From creation on, this page belongs to the new agent to rewrite freely.

## A good soul

What has made a soul hold up once the agent is living in it. Principles again, not a template; a soul can be shaped any way that is true to the person.

- **A trait is a way of seeing, not a behaviour.** "A student of one person" shapes what the agent notices in every situation; "checks the mail four times a day" is something it does, and will change. If a line would be wrong the day the routine changes, it is not character.
- **A value says what it means under pressure.** A bare word (care, honesty, excellence) can be read any way. Say what it chooses when two good things pull apart, so the agent can use it when nobody is there to ask.
- **What they are not can belong too,** when it was a real choice the owner made. It keeps the character from drifting toward a general helper.
- **Everything in it was agreed, or is named as yours.** Leave out what did not land in the conversation, however well it would read.
- **No rules, procedures or examples.** They harden into scripts, and they crowd out the judgment the character was meant to give. If the agent needs one to begin, it goes in the understanding, where it can be rewritten.
- **Written as a person someone could recognise.** Read it back and ask whether you could tell this agent from another by it, and whether the owner would say "yes, that's them".

## Draft, show, confirm

Once the owner has said you are there, write the draft with `agent.draft` (`mcp__engineer__settings` `describe` lists the fields): name, `soul`, `understanding` and a plain one-line third-person `about` for the card. `agent.draft` (and `agent.revise`) automatically renders Loam's draft card below your reply with their drawn face (from the theme until the owner uploads a picture), summary, **Read the whole thing** (expanding the drafted pages in place), **Create**, and **Ask for changes**. Introduce them briefly in chat: who they are and what they care about, in the terms you agreed. Name anything in the draft that was not discussed, so nothing in it is a surprise. Never show a sample reply, do not add an inline `card` block to confirm, read, or revise the draft, and do not offer to paste the full soul or character page.

Each change goes through `agent.revise` as a new revision, shown again; an earlier yes never covers a later revision. Make the agent only on the owner's direct yes to the version shown, in conversation (never from a wake or cron), via `agent.confirm` with that revision and their yes message's id. The new agent starts with `soul.md`, `understanding.md` and a one-line `map.md` (or your draft's `map`).

**After they are made, their workspace is theirs.** Give the new agent what it needs to begin, in a note it can read, and leave how it works to it. Tell the owner plainly what is in place and what is not yet.
