# Loam — guidance for coding agents

- Read [ARCHITECTURE.md](ARCHITECTURE.md) first for the map of subsystems,
  message flow, common change locations, and compatibility contracts.
- Follow [CONTRIBUTING.md](CONTRIBUTING.md) for the bar (one purpose, tests,
  phone/desktop light/dark screenshots for screen changes, library/map updates,
  no personal data, and on pull requests to `loamhq/loam`, both `Signed-off-by:`
  for [DCO](DCO) 1.1 and `Contributor-agreement: CLA-1.0 <name> <<email>>` for
  [CLA.md](CLA.md)).
- **Never agree for a person.** Both the DCO `Signed-off-by:` line and the
  `Contributor-agreement: CLA-1.0` line are a human contributor's explicit yes.
  An agent must never add either trailer on a person's behalf without their
  direct action or yes. By hand, the contributor commits with:
  `git commit -s --trailer "Contributor-agreement: CLA-1.0 $(git config user.name) <$(git config user.email)>"`
  (from a running Loam install, `loam report pr` leaves commits unsigned and
  adds both lines only when the owner taps **Send** on the offer card).
- Run `python3 tests/run-all` for runtime changes and `npm test` in `app/` for
  web app changes (`npm start` in `app/` serves a sample-data preview at
  `http://localhost:8080/?threads=fixture`).
- For deeper context on past decisions and edge cases, read
  [engineer/memory/MEMORY.md](engineer/memory/MEMORY.md) and
  [app/memory/MEMORY.md](app/memory/MEMORY.md).
- If you are running as a Loam install's own engineer, your role and project
  files govern how work lands on that install; commits landing on the install's
  own `main` do not need `Signed-off-by:` or `Contributor-agreement:` (both are
  for pull requests to `loamhq/loam`).
