---
name: loam-designing-an-app
description: A few principles for designing and testing an app you build for the owner, so it is a pleasure to use for its job and works the first time. Use before you design or build any app, and again before you tell the owner it is ready.
---

# Designing an app well

An app you build is judged the way the owner judges every app on their phone. These are the few things that decide it. The rest is your judgment.

**Start from the moment it is used.** Who is holding it, where, with how many hands, in what minute of their day, wanting what. Design for that moment, not for the data you happen to have. Then design it again for every other screen it will be opened on, phone, tablet and desktop, each as if it were the only one.

**Earn being an app.** If it only shows the same words more neatly, it is a page. An app holds state, answers a tap, shows one thing at a time, explains on demand, remembers, and looks across days. Find which of those the job needs before you draw anything.

**Know the best there is.** Find the best app in the world for this kind of job, use or study it, and say what makes it a pleasure every day. Hold yours to that, not to "it works".

**Do less, completely.** One job. Every state of it finished: the first open, the empty day, the mistake undone, the thing already done, tomorrow. Cut a feature before you cut the finish of one.

**Show, never instruct.** Every control shows its result where the eye already is. Every link opens what it names. Nothing answers a tap with a sentence about what to do.

**Theirs from the first screen.** Their real things, their words for them, their theme, light and dark. No sample data, nothing to set up, no explaining itself.

**One moment of delight.** Decide the one place it should make them smile, and make that.

**Installable on its own.** A plugin app under `/x/<id>/` gets a web app manifest, PNG icons, and a floating install card from Loam automatically (no plugin changes needed), and on installs with wildcard DNS Loam also serves it on its own subdomain origin (`app-<id>.<domain>/x/<id>/`, with `/` redirecting to `/x/<id>/`) behind the same login so Android Chrome installs it separately from Loam's own scope. When opened from **Install as app**, the card appears in the owner's active theme with one-tap install wherever the browser supports `beforeinstallprompt` or `navigator.install()`, or exact context-specific menu steps (such as `⋮ › Install app` in Android's out-of-scope overlay, Firefox, or iOS) when it does not, and stays hidden on normal visits, inside Apps' frame, or once installed. If the plugin ships its own manifest (for example with `share_target`, `shortcuts`, `orientation`, or custom colours), Loam serves the plugin's own fields (resolving URLs on the alias origin) and fills in only missing installability fields and PNG icons Chrome requires. Calls to `/api/*`, `/x/*`, theme assets, `loam.open`, and `loam.draft` work from the alias origin too, with Loam links reaching main Loam automatically. A subdomain or container app serves its own HTML, so include a web app manifest (`crossorigin="use-credentials"`, `display: standalone`, and 192 and 512 px PNG icons including a maskable one) to make it installable on its own.

**Use it before they do.** Built is not done; used is. Open it where they will (in Apps, on every screen you designed it for, light and dark) and use it for its job on their real things, operating every control and every state rather than looking at screens. Then, because nobody sees their own gaps, give it to a fresh agent that has not seen the code, ask it to use it as the owner would and try to break it, fix what it finds, and send another. It is ready when a pass finds nothing. Say plainly to the owner what was never tried.

**Keep learning from it.** Decide what you want to learn from its use, have the app keep that in its own data, and improve it once you have seen how it is really used.
