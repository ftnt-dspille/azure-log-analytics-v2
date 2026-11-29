# Test, seed and live targets for azure-log-analytics-v2.
#   make test                                  offline pytest with a coverage gate (no workspace)
#   make seed                                  checks the seed rows in SeedAuth_CL and writes scratch/seed.json
#                                              (needs LA_SUBSCRIPTION_ID, LA_RESOURCE_GROUP, LA_WORKSPACE_NAME,
#                                              LA_CONFIG_NAME and the signed-in az CLI)
#   make live INSTANCE=<alias>                 live run on one box (instance is required)
#   make warm INSTANCE=<alias>                 warms the reference catalog copy the playbook compile reads
# Credentials stay in the box's configuration; an envrun file (LIVE_ENV) can carry the seed inputs.
#   make live INSTANCE=<alias> LIVE_ENV=~/path/to/.env.m365
#   PYFSR="-e /path/to/pyfsr" points the venv at a local pyfsr build that has the live harness.
# Setup: see README "Setting up a test environment".

VENV ?= .venv
PY ?= python3
PYTHON := $(VENV)/bin/python
PYFSR ?= pyfsr
COV_MIN ?= 80
INSTANCE ?=
LIVE_ENV ?=

ENVRUN := $(if $(LIVE_ENV),envrun $(LIVE_ENV) --,)

.PHONY: setup test seed live warm

setup: $(VENV)/.installed

$(VENV)/.installed: requirements.txt
	$(PY) -m venv $(VENV)
	$(VENV)/bin/pip install -q -r requirements.txt pytest pytest-cov $(PYFSR)
	@touch $@

test: setup
	$(PYTHON) -m pytest -q tests --cov=. --cov-config=.coveragerc --cov-report=term --cov-fail-under=$(COV_MIN)

seed: setup
	$(ENVRUN) $(PYTHON) tools/seed_log_analytics.py

live: setup
	@test -n "$(INSTANCE)" || { echo "usage: make live INSTANCE=<pyfsr-alias>" >&2; exit 2; }
	$(ENVRUN) $(PYTHON) -m pyfsr.connector_live --instance $(INSTANCE)

warm: setup
	@test -n "$(INSTANCE)" || { echo "usage: make warm INSTANCE=<pyfsr-alias>" >&2; exit 2; }
	mkdir -p .cache
	PYFSR_INSTANCE=$(INSTANCE) fsrpb warmup --db .cache/fsr_reference.db --label $(INSTANCE)
