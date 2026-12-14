# Setpiece top-level build.
#   make            build the C core -> build/setpiece_core (+ build record for `setpiece doctor`)
#   make portable   same, without -march=native (runs on any x86-64-v2 CPU / any ARM64)
#   make test       fast self-checks: doctor, MCP protocol test, one tiny render
#   make package    dist/setpiece-<version>.tar.gz (+ dist/setpiece-showcase-models.tar.gz)
#   make install    ./install.sh (build + Python deps + doctor)
#   make clean      remove build outputs (build/obj, build/setpiece_core, dist/, __pycache__)
# Variables: CC, SETPIECE_PORTABLE=1, SETPIECE_CFLAGS="..." (replaces the default flags), JOBS=N, PYTHON=python3
PYTHON ?= python3
B      := build
VERSION := $(shell cat VERSION 2>/dev/null || echo 0.0.0)

all: core

core:
	@sh scripts/build_core.sh

portable:
	@SETPIECE_PORTABLE=1 sh scripts/build_core.sh

install:
	./install.sh

doctor:
	$(PYTHON) -m setpiece doctor >/dev/null

test: core
	$(PYTHON) -m setpiece doctor >/dev/null
	SETPIECE_THREADS=$${SETPIECE_THREADS:-2} $(PYTHON) tests/mcp_client_test.py
	@echo "make test: OK"

package:
	sh scripts/package.sh

cleanroom: package
	sh tests/pkg_cleanroom.sh

# copy the built core next to the Python package, so that a non-editable `pip install .` ships it
bundle-core: core
	cp $(B)/setpiece_core setpiece/setpiece_core
	-cp $(B)/setpiece_core.buildinfo.json setpiece/setpiece_core.buildinfo.json

clean:
	rm -rf $(B)/obj $(B)/setpiece_core $(B)/setpiece_core.buildinfo.json dist setpiece.egg-info setpiece/setpiece_core setpiece/setpiece_core.buildinfo.json
	find . -name __pycache__ -type d -not -path "./.git/*" -prune -exec rm -rf {} + 2>/dev/null || true

.PHONY: all core portable install doctor test package cleanroom bundle-core clean
