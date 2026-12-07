# Loam — guidance for coding agents

- Read [ARCHITECTURE.md](ARCHITECTURE.md) first for the map of subsystems,
  message flow, common change locations, and compatibility contracts.
- Follow [CONTRIBUTING.md](CONTRIBUTING.md) for the bar (one purpose, tests,
  phone/desktop light/dark screenshots for screen changes, library/map updates,
  no personal data, and `git commit -s` DCO sign-off on pull requests to
  `loamhq/loam`).
- Run `python3 tests/run-all` for runtime changes and `npm test` in `app/` for
  web app changes (`npm start` in `app/` serves a sample-data preview at
  `http://localhost:8080/?threads=fixture`).
- For deeper context on past decisions and edge cases, read
  [engineer/memory/MEMORY.md](engineer/memory/MEMORY.md) and
  [app/memory/MEMORY.md](app/memory/MEMORY.md).
- If you are running as a Loam install's own engineer, your role and project
  files govern how work lands on that install; commits landing on the install's
  own `main` do not need `git commit -s` sign-off (sign-off is for pull
  requests to `loamhq/loam`).
