# AGENTS.md

Guidance for agents working on mtv, the web console for [10km](https://github.com/pingdynasty/10km)
loops. [README.md](README.md) describes what it does, its settings and its security model.

- Python 3.9+, standard library only, by default. These can be relaxed (a dependency, a newer
  Python) when keeping to them costs more than it gives; say so in your report so the operator
  is told, without stopping the loop. The page (`mtv/static/`) bundles its libraries and works
  offline; no CDNs.
- Run `make test` before every commit: the unit tests, in parallel processes, well under a
  minute. Inside a 10km loop, run tests only through `scripts/isolated` (`scripts/isolated make
  test`), which hides the live loop from them. CI also runs `make smoke` (the browser test; needs
  Playwright and Chromium, optional locally), `make parity` (needs 10km's main at `../10km`) and
  `make conformance` (needs `MCP_SDK_PYTHON`), on Python 3.9 and 3.14; run the ones a change
  touches (the page: smoke; the MCP client or golden files: parity, conformance) when you can.
  Tests run in any order and alongside each other: keep each to its own temporary directory and
  a free port (port 0).
- Layout: `mtv/client.py` is the MCP client, `mtv/loops.py` keeps one per loop (the loop's own
  `10km mcp`), `mtv/actions.py` maps actions to write tools, `mtv/server.py` serves the page and
  the JSON API, `mtv/cli.py` the command line, `mtv/config.py` the settings. Server tests use fake MCP
  servers (`tests/fake_loop_server.py`) answering from the golden files of `tests/fixtures.py`'s
  synthetic loops.
- Never let a test touch a real loop: tests use fixture loops in temporary directories, and must
  not inherit `LOOP_ROOT`, `MSM_DB` or `LOOP_SESSION`, or call a `10km` or `msm` on `PATH`.
- mtv changes a loop only through 10km and msm commands, never by writing its files or database.
- Security defaults stay as they are: listen on 127.0.0.1, require a token on other addresses,
  refuse cross-origin actions, keep actions off unless enabled. Raise any change to these with
  the operator rather than making it.
- Examples, fixtures and docs use generic names (loops `alpha` and `beta` under `~/loops`,
  operator `alice`), never real projects, paths or usernames.
- Update `CHANGELOG.md` and `README.md` when behaviour or settings change.
