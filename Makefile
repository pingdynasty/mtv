.PHONY: test smoke conformance check build clean

test:
	python3 -m unittest discover -s tests -v

# mtv's MCP client against a server built on the official MCP SDK (test-only,
# MCP_SDK_PYTHON; no network). The client runs under python3, the server under the SDK's.
conformance:
	@if [ -z "$(MCP_SDK_PYTHON)" ]; then \
	  echo "make conformance: MCP_SDK_PYTHON is not set; set it to the Python of a virtualenv with the official MCP SDK (mcp 2.3.0+, MCP 2026-07-28)" >&2; exit 2; fi
	python3 tests/conformance.py

smoke:
	python3 tests/smoke_browser.py

check: test smoke

build:
	python3 -m pip wheel --no-deps -w dist .

clean:
	rm -rf dist build *.egg-info
