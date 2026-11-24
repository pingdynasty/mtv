# Changelog

## Unreleased

- `scripts/isolated <command>`: runs a command (such as `make test`) cut off from any live 10km
  loop, with its tests in `make test`.
- `mtv/client.py`: an MCP (revision 2026-07-28) stdio client for a loop's `10km mcp`, with
  pipelined calls, per-call time-outs, clear errors for an old 10km, a revision mismatch, a
  crash, a missing tool and protocol errors, and restart with backoff. Not used by the server
  yet. Tested against a fake server (`make test`) and a server built on the official MCP SDK
  (`make conformance`, needs `MCP_SDK_PYTHON`).
- `make parity`: a real `10km mcp` (`$TENKM`, else `../10km`), driven by `mtv/client.py`, must
  give mtv 0.1's output (the golden files) on every fixture loop, and every read tool must have
  a golden file with content.

## 0.1.0 (2026-11-23)

First release as mtv (previously the 10km console).

- Watches one or more loops in local folders or shared volumes, with a loop switcher.
- Dashboard with escalations first, loop controls, current cycle, repositories and sessions.
- History of cycles and issues (paged, searchable), audits, goals and plan, status report.
- Cost and metrics per month, day, hour or cycle; Kiro credits shown beside dollars; sessions
  timeline from the last hour to project start.
- Actions run each loop's own 10km (central/loop/bin, host.env sourced), with an action log;
  "tenkm" overrides the installation for all loops.
- Token for non-local access, generated and printed at startup when $MTV_TOKEN isn't set; settings in JSON.
- Charts with Apache ECharts, bundled for offline use (replaces Highcharts).
- Sessions timeline with a range slider, worker lanes; per-hour axes with dates.
- Loop controls stop, kill, start, resume and dispatch, each confirmed.
- 'Needs you' counts only escalations assigned to the operator.
- MIT licence; pip-installable with an `mtv` command.
