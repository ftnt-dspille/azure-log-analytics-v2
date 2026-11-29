#!/usr/bin/env python3
"""Capture live Azure Log Analytics responses from a FortiSOAR box into the fixtures.

Runs every operation against the real Log Analytics workspace and Azure Resource Manager through the
box's connector configuration, keeps the raw results in a local capture directory (never tracked), and
writes sanitized copies into fixtures/live/. Three passes:

  good    every operation with valid input (creates and removes one probe saved search)
  bad     every operation with an input that Azure refuses (400, 404), on a valid configuration
  auth    the 401 (wrong client secret) and 403 (a subscription the app cannot read) status classes

Usage (credentials are read from the environment, never printed; load them with envrun):
  envrun <env-file> -- python tools/capture_log_analytics.py capture
  python tools/capture_log_analytics.py sanitize-check      # refuses real strings in fixtures/

Environment:
  M365_TENANT_ID, M365_CLIENT_ID, M365_CLIENT_SECRET     the app registration
  LA_SUBSCRIPTION_ID, LA_RESOURCE_GROUP                  the workspace's subscription and resource group
  LA_WORKSPACE_ID, LA_WORKSPACE_NAME                     the workspace (customer ID and name)
  LA_CAPTURE_REAL_STRINGS   optional comma list of extra strings to scrub
  PYFSR_INSTANCE            box alias (default 159)
  LA_CAPTURES               local directory for raw captures (default ./la-captures, gitignored)
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures" / "live"
CONNECTOR = "azure-log-analytics-v2"
VERSION = "3.0.0"
PROBE = "AzureLogAnalyticsV2Probe"
PLACEHOLDER_WORKSPACE = "contoso-workspace"
PLACEHOLDER_GROUP = "contoso-rg"
MISSING_WORKSPACE = "no-such-workspace"
MISSING_SEARCH = "NoSuchSearch"


def _env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit("missing environment variable: " + name)
    return value


def _arm_path(sub: str, group: str, workspace: str, tail: str = "") -> str:
    return ("/subscriptions/{0}/resourceGroups/{1}/providers/Microsoft.OperationalInsights/workspaces/{2}{3}"
            .format(sub, group, workspace, tail))


def real_strings() -> list[str]:
    values = [os.environ.get(n, "") for n in ("M365_TENANT_ID", "M365_CLIENT_ID", "M365_CLIENT_SECRET",
                                                 "LA_SUBSCRIPTION_ID", "LA_WORKSPACE_ID",
                                                 "LA_RESOURCE_GROUP", "LA_WORKSPACE_NAME")]
    values += [x for x in os.environ.get("LA_CAPTURE_REAL_STRINGS", "").split(",") if x.strip()]
    return [v.strip().lower() for v in values if v and v.strip()]


ZERO_GUID = "00000000-0000-0000-0000-000000000000"


def _replacements() -> list[tuple[str, str]]:
    """Real value -> placeholder. Identifiers become the zero GUID, names the documented placeholders."""
    pairs = []
    for name in ("M365_TENANT_ID", "M365_CLIENT_ID", "LA_SUBSCRIPTION_ID", "LA_WORKSPACE_ID"):
        value = os.environ.get(name, "").strip()
        if value:
            pairs.append((value, ZERO_GUID))
    for name, placeholder in (("LA_RESOURCE_GROUP", PLACEHOLDER_GROUP),
                              ("LA_WORKSPACE_NAME", PLACEHOLDER_WORKSPACE),
                              ("M365_CLIENT_SECRET", "redacted-secret")):
        value = os.environ.get(name, "").strip()
        if value:
            pairs.append((value, placeholder))
    pairs += [(x.strip(), "redacted") for x in os.environ.get("LA_CAPTURE_REAL_STRINGS", "").split(",")
              if x.strip()]
    return pairs


def sanitize(text: str) -> str:
    for value, placeholder in _replacements():
        text = re.sub(re.escape(value), placeholder, text, flags=re.I)
    text = re.sub(r"(?i)\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", ZERO_GUID, text)
    text = re.sub(r"20\d{2}-\d{2}-\d{2}", "2000-01-01", text)
    # Any address outside the documentation ranges (workspace sample queries carry some) becomes 203.0.113.1.
    text = re.sub(r"\b(?!203\.0\.113\.|198\.51\.100\.|127\.0\.0\.1\b|0\.0\.0\.0\b)\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b",
                  "203.0.113.1", text)
    text = re.sub(r"T\d{2}(:|%3A)\d{2}(:|%3A)\d{2}", "T00:00:00", text)
    return text


def client():
    from pyfsr.instances import InstanceRegistry
    return InstanceRegistry.load().client(os.environ.get("PYFSR_INSTANCE", "159"))


def config_body(secret: str | None = None, subscription: str | None = None) -> dict:
    return {
        "tenant_id": _env("M365_TENANT_ID"),
        "client_id": _env("M365_CLIENT_ID"),
        "client_secret": secret or _env("M365_CLIENT_SECRET"),
        "subscription_id": subscription or _env("LA_SUBSCRIPTION_ID"),
        "resource_group_name": _env("LA_RESOURCE_GROUP"),
        "workspace_id": _env("LA_WORKSPACE_ID"),
        "workspace_name": _env("LA_WORKSPACE_NAME"),
        "verify_ssl": True,
        "authority_host": "",
        "management_host": "",
        "loganalytics_host": "",
    }


def _only_config(c, name: str, body: dict) -> None:
    """Leave exactly one configuration on the box (it refuses to run while two are marked default)."""
    for row in c.connectors.configurations(CONNECTOR):
        c.connectors.delete_configuration(row.id)
    c.connectors.create_configuration(CONNECTOR, body, name=name, default=True, version=VERSION)
    c.connectors.clear_cache()


def _text_of(error: Exception) -> str:
    return str(error).split("  Connector ::")[0].strip()


def _run(c, config_name: str, params_by_op: dict) -> dict:
    results = {}
    for op, params in params_by_op.items():
        try:
            res = c.connectors.execute(CONNECTOR, op, version=VERSION, config=config_name, params=params)
            results[op] = {"ok": True, "data": res.data}
        except Exception as error:
            results[op] = {"ok": False, "error": _text_of(error)}
        print("OK " if results[op]["ok"] else "ERR", op, "" if results[op]["ok"] else results[op]["error"][:160])
    return results


def _write(path: Path, body) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(sanitize(json.dumps(body, indent=2)) + "\n")


def good_params() -> dict:
    sub, group, ws = _env("LA_SUBSCRIPTION_ID"), _env("LA_RESOURCE_GROUP"), _env("LA_WORKSPACE_NAME")
    return {
        "execute_query": {"query": 'print Probe = "azure-log-analytics-v2", Count = 2 | project Probe, Count'},
        "create_saved_searches": {"savedSearchId": PROBE, "category": "Connector probe",
                                  "displayName": "Connector probe", "query": "print Probe = 1"},
        "get_saved_searches": {"savedSearchId": PROBE},
        "list_saved_searches": {},
        "update_saved_searches": {"savedSearchId": PROBE, "category": "Connector probe",
                                  "displayName": "Connector probe (updated)", "query": "print Probe = 2"},
        "execute_api_request": {"service": "management", "method": "GET",
                                "endpoint": _arm_path(sub, group, ws)},
        "delete_saved_search": {"savedSearchId": PROBE},
    }


def bad_params() -> dict:
    sub, group, ws = _env("LA_SUBSCRIPTION_ID"), _env("LA_RESOURCE_GROUP"), _env("LA_WORKSPACE_NAME")
    return {
        "execute_query": {"query": "BadSyntax !! not kql"},
        "list_saved_searches": {"workspace_name": MISSING_WORKSPACE},
        "get_saved_searches": {"savedSearchId": MISSING_SEARCH},
        "create_saved_searches": {"savedSearchId": PROBE, "workspace_name": MISSING_WORKSPACE,
                                  "category": "Connector probe", "displayName": "Connector probe",
                                  "query": "print Probe = 1"},
        "update_saved_searches": {"savedSearchId": PROBE, "workspace_name": MISSING_WORKSPACE,
                                  "category": "Connector probe", "displayName": "Connector probe",
                                  "query": "print Probe = 1"},
        # ARM answers a DELETE of a missing saved search with success, so the refusal is provoked with a
        # missing workspace instead.
        "delete_saved_search": {"savedSearchId": PROBE, "workspace_name": MISSING_WORKSPACE},
        "execute_api_request": {"service": "management", "method": "GET",
                                "endpoint": _arm_path(sub, group, ws, "/nosuchpath")},
    }


def cmd_capture(c) -> None:
    raw_dir = Path(os.environ.get("LA_CAPTURES", str(ROOT / "la-captures")))
    raw_dir.mkdir(parents=True, exist_ok=True)
    stamp = str(int(time.time()))
    good_name, bad_name, secret_name, sub_name = ("LA capture " + kind + " " + stamp
                                                  for kind in ("good", "bad", "secret", "subscription"))
    # Records outside the lab probe are not captured: the sweep only ever touches PROBE.
    _only_config(c, good_name, config_body())
    try:
        good = _run(c, good_name, good_params())
        # Both error passes must refuse; a pass that returns data is a leak, so the capture stops.
        bad = _run(c, good_name, bad_params())
        leaked = [op for op, outcome in bad.items() if outcome["ok"]]
        if leaked:
            sys.exit("bad-input pass succeeded for " + ", ".join(leaked) + ": refusing to write error fixtures")
        _only_config(c, secret_name, config_body(secret=str(uuid.uuid4())))
        auth_secret = _run(c, secret_name, {"execute_query": {"query": "print 1"}})
        _only_config(c, sub_name, config_body(subscription=str(uuid.uuid4())))
        auth_sub = _run(c, sub_name, {"list_saved_searches": {}})
    finally:
        _only_config(c, good_name, config_body())
    (raw_dir / "sweep-good.json").write_text(json.dumps(good, indent=2, default=str) + "\n")
    (raw_dir / "sweep-bad.json").write_text(json.dumps(bad, indent=2, default=str) + "\n")
    (raw_dir / "sweep-auth.json").write_text(json.dumps({"secret": auth_secret, "subscription": auth_sub},
                                                        indent=2, default=str) + "\n")
    for op, outcome in good.items():
        if outcome["ok"]:
            _write(FIXTURES / (op + ".json"), outcome["data"])
    for op, outcome in bad.items():
        if not outcome["ok"]:
            _write(FIXTURES / "errors" / (op + ".json"),
                   {"op": op, "source": "live", "error": sanitize(outcome["error"]),
                    "path": "invalid input on the live workspace"})
    status_src = {"400": ("execute_query", bad.get("execute_query")),
                  "401": ("execute_query", auth_secret.get("execute_query")),
                  # a workspace name that is not in the resource group is refused with 403 (the RBAC check
                  # runs before the lookup); a subscription the app cannot see answers 404 instead
                  "403": ("list_saved_searches", bad.get("list_saved_searches")),
                  "404": ("get_saved_searches", bad.get("get_saved_searches"))}
    for code, (op, outcome) in status_src.items():
        if outcome and not outcome["ok"]:
            _write(FIXTURES / "status" / (code + ".json"),
                   {"status": code, "op": op, "source": "live", "error": sanitize(outcome["error"]),
                    "path": "live Log Analytics or Resource Manager refusal"})
        else:
            print("status", code, "not provoked:", outcome and outcome.get("ok"))
    print("fixtures written:", sum(o["ok"] for o in good.values()), "success,",
          sum(not o["ok"] for o in bad.values()), "error")


def cmd_sanitize_check() -> None:
    bad = []
    for path in sorted((ROOT / "fixtures").rglob("*.json")):
        text = path.read_text().lower()
        if any(v in text for v in real_strings()):
            bad.append(str(path))
    if bad:
        sys.exit("real strings in: " + ", ".join(bad))
    print("sanitize-check clean")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "sanitize-check":
        cmd_sanitize_check()
    elif command == "capture":
        cmd_capture(client())
    else:
        sys.exit(__doc__)
