.PHONY: test smoke conformance parity check build clean

# The unit tests, in parallel worker processes (tests/run.py): JOBS=N workers (default: the
# CPUs, at least 2; JOBS=1 for one test at a time), TIMEOUT=secs per test (default 300).
JOBS ?=
TIMEOUT ?=
test:
	python3 tests/run.py $(if $(JOBS),-j $(JOBS)) $(if $(TIMEOUT),--timeout $(TIMEOUT))

# mtv's MCP client against a server built on the official MCP SDK (test-only,
# MCP_SDK_PYTHON; no network). The client runs under python3, the server under the SDK's.
conformance:
	@if [ -z "$(MCP_SDK_PYTHON)" ]; then \
	  echo "make conformance: MCP_SDK_PYTHON is not set; set it to the Python of a virtualenv with the official MCP SDK (mcp 2.3.0+, MCP 2026-07-28)" >&2; exit 2; fi
	python3 tests/conformance.py

# Parity (spec §6): mtv's client drives a real `10km mcp` (TENKM, else the sibling ../10km) on
# every fixture loop; every golden file must equal the server's output. Exit 2 without a 10km.
parity:
	python3 tests/parity.py

smoke:
	python3 tests/smoke_browser.py

check: test smoke

build:
	python3 -m pip wheel --no-deps -w dist .

clean:
	rm -rf dist build *.egg-info
