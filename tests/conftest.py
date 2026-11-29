"""Test fixtures for the Azure Log Analytics connector.

- Stubs the FortiSOAR connector SDK so the connector imports standalone.
- Registers the hyphenated connector directory as the importable virtual package ``ala``.
- Serves a FakeAzure on a loopback ephemeral port with the standard library only: the Entra ID token
  endpoint (one token per scope, a wrong secret is refused), the Log Analytics query endpoint, and the
  ARM saved-search endpoints. Each service accepts only its own scope's token.
"""

from __future__ import annotations

import json
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

CONNECTOR_DIR = Path(__file__).resolve().parent.parent

# --- stub the FortiSOAR SDK so the connector imports standalone ----------
if "connectors" not in sys.modules:
    _connectors = types.ModuleType("connectors")
    _connectors.__path__ = []
    _core = types.ModuleType("connectors.core")
    _core.__path__ = []
    _connector_mod = types.ModuleType("connectors.core.connector")

    class ConnectorError(Exception):
        pass

    import logging

    def get_logger(name):
        return logging.getLogger(name)

    class Connector:
        pass

    _connector_mod.ConnectorError = ConnectorError
    _connector_mod.get_logger = get_logger
    _connector_mod.Connector = Connector
    _core.connector = _connector_mod
    _connectors.core = _core
    sys.modules["connectors"] = _connectors
    sys.modules["connectors.core"] = _core
    sys.modules["connectors.core.connector"] = _connector_mod

# --- make the hyphenated dir importable as the 'ala' package ---------------
if "ala" not in sys.modules:
    _pkg = types.ModuleType("ala")
    _pkg.__path__ = [str(CONNECTOR_DIR)]
    sys.modules["ala"] = _pkg

from ala.connections import AzureClient, _token_cache  # noqa: E402

GOOD_SUBSCRIPTION = "sub-good"
GOOD_GROUP = "rg-test"
GOOD_WORKSPACE_NAME = "ws-good"
GOOD_WORKSPACE_ID = "ws-guid-test"
ARM_PREFIX = "/subscriptions/{0}/resourceGroups/{1}/providers/Microsoft.OperationalInsights/workspaces/".format(
    GOOD_SUBSCRIPTION, GOOD_GROUP)
SECRET = "app-secret"
CLIENT_ID = "app-client-id"
SCOPE_TOKEN = {"https://management.azure.com/.default": "token-management",
               "https://api.loganalytics.io/.default": "token-loganalytics"}


class FakeAzure:
    def __init__(self):
        self.port = 0
        self.reset()

    def reset(self):
        self.requests = []          # (method, path) for every call
        self.token_hits = 0         # token endpoint POSTs
        self.token_scopes = []      # scope of each token POST
        self.expires_in = 3600      # set to 0 to force a token refresh on every use
        self.searches = {}          # (workspace, id) -> saved search object
        self.counter = 0

    @property
    def base(self):
        return "http://127.0.0.1:{0}".format(self.port)


STATE = FakeAzure()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, status, body=None):
        payload = b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        if payload:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _read(self):
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length).decode() if length else ""

    def _dispatch(self, method):
        raw = self._read()
        parsed = urlparse(self.path)
        STATE.requests.append((method, parsed.path))
        if parsed.path.endswith("/oauth2/v2.0/token"):
            self._token(parse_qs(raw))
            return
        body = None
        if raw:
            try:
                body = json.loads(raw)
            except ValueError:
                body = raw
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        auth = (self.headers.get("Authorization") or "")
        if parsed.path.startswith("/throttle"):
            self._send(429, {"error": {"code": "TooManyRequests", "message": "Rate limit exceeded"}})
            return
        if parsed.path in ("/echo", "/v1/echo"):
            scope = "management" if parsed.path == "/echo" else "loganalytics"
            if auth != "Bearer " + SCOPE_TOKEN[_scope_of(scope)]:
                self._send(401, {"error": {"code": "InvalidAuthenticationToken", "message": "bad token"}})
                return
            self._send(200, {"method": method, "query": query, "body": body})
            return
        if parsed.path.startswith("/v1/workspaces/"):
            if auth != "Bearer token-loganalytics":
                self._send(401, {"error": {"code": "InvalidAuthenticationToken", "message": "bad token"}})
                return
            self._query(parsed.path, method, body)
            return
        if parsed.path.startswith("/subscriptions/"):
            if auth != "Bearer token-management":
                self._send(401, {"error": {"code": "InvalidAuthenticationToken", "message": "bad token"}})
                return
            self._arm(method, parsed.path, body)
            return
        self._send(404, {"error": {"code": "PathNotFound", "message": "No such endpoint"}})

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_PATCH(self):
        self._dispatch("PATCH")

    def do_DELETE(self):
        self._dispatch("DELETE")

    # --- endpoints ---------------------------------------------------------

    def _token(self, form):
        STATE.token_hits += 1
        values = {k: v[0] for k, v in form.items()}
        scope = values.get("scope", "")
        STATE.token_scopes.append(scope)
        if values.get("grant_type") != "client_credentials" or values.get("client_id") != CLIENT_ID:
            self._send(400, {"error": "unauthorized_client", "error_description": "AADSTS700016: bad client"})
            return
        if values.get("client_secret") != SECRET:
            self._send(401, {"error": "invalid_client",
                             "error_description": "AADSTS7000215: Invalid client secret provided. "
                                                  "Trace ID: 00000000-0000-0000-0000-000000000000"})
            return
        if scope not in SCOPE_TOKEN:
            self._send(400, {"error": "invalid_scope", "error_description": "AADSTS700043: invalid scope"})
            return
        self._send(200, {"access_token": SCOPE_TOKEN[scope], "expires_in": STATE.expires_in,
                         "token_type": "Bearer"})

    def _query(self, path, method, body):
        parts = path.split("/")
        workspace = parts[3] if len(parts) > 3 else ""
        if method != "POST" or not path.endswith("/query"):
            self._send(404, {"error": {"code": "PathNotFound", "message": "No such endpoint"}})
            return
        if workspace != GOOD_WORKSPACE_ID:
            self._send(404, {"error": {"code": "WorkspaceNotFound",
                                       "message": "The requested workspace could not be found"}})
            return
        query = (body or {}).get("query", "") if isinstance(body, dict) else ""
        if "BadSyntax" in query:
            self._send(400, {"error": {"code": "BadArgumentError",
                                       "message": "Syntax error: unexpected token 'BadSyntax'"}})
            return
        rows = [] if "NoRows" in query else [["alice@example.com", 50126], ["bob@example.com", 50140]]
        self._send(200, {"tables": [{"name": "PrimaryResult",
                                     "columns": [{"name": "Account", "type": "string"},
                                                 {"name": "ResultCode", "type": "int"}],
                                     "rows": rows}]})

    def _arm(self, method, path, body):
        if not path.startswith(ARM_PREFIX):
            self._send(403, {"error": {"code": "AuthorizationFailed",
                                       "message": "The client does not have authorization"}})
            return
        rest = path[len(ARM_PREFIX):]
        workspace, _, tail = rest.partition("/")
        if workspace != GOOD_WORKSPACE_NAME:
            self._send(404, {"error": {"code": "ResourceNotFound", "message": "Workspace not found"}})
            return
        if tail == "savedSearches" and method == "GET":
            value = [obj for (ws, _), obj in STATE.searches.items() if ws == workspace]
            self._send(200, {"value": value})
            return
        if not tail.startswith("savedSearches/"):
            self._send(404, {"error": {"code": "PathNotFound", "message": "No such endpoint"}})
            return
        search_id = tail.split("/", 1)[1]
        key = (workspace, search_id)
        if method == "GET":
            if key not in STATE.searches:
                self._send(404, {"error": {"code": "NotFound", "message": "The saved search was not found"}})
                return
            self._send(200, STATE.searches[key])
        elif method == "PUT":
            props = (body or {}).get("properties") or {}
            if not all(props.get(k) for k in ("category", "displayName", "query")):
                self._send(400, {"error": {"code": "BadRequest", "message": "category, displayName and query "
                                                                            "are required"}})
                return
            expected = (body or {}).get("etag")
            current = STATE.searches.get(key, {}).get("etag")
            if expected not in (None, "*") and current is not None and expected != current:
                self._send(412, {"error": {"code": "PreconditionFailed", "message": "ETag mismatch"}})
                return
            STATE.counter += 1
            stored_props = dict(props)
            stored_props["version"] = 2
            obj = {"id": path, "name": search_id, "etag": "etag-{0}".format(STATE.counter),
                   "type": "Microsoft.OperationalInsights/workspaces/savedSearches", "properties": stored_props}
            STATE.searches[key] = obj
            self._send(200, obj)
        elif method == "DELETE":
            if key not in STATE.searches:
                self._send(404, {"error": {"code": "NotFound", "message": "The saved search was not found"}})
                return
            del STATE.searches[key]
            self._send(200)
        else:
            self._send(405, {"error": {"code": "MethodNotAllowed", "message": "method not supported"}})


def _scope_of(service):
    return {"management": "https://management.azure.com/.default",
            "loganalytics": "https://api.loganalytics.io/.default"}[service]


@pytest.fixture()
def fake():
    STATE.reset()
    _token_cache.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    STATE.port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield STATE
    server.shutdown()
    server.server_close()


@pytest.fixture()
def config(fake):
    return {
        "tenant_id": "tenant-test",
        "client_id": CLIENT_ID,
        "client_secret": SECRET,
        "subscription_id": GOOD_SUBSCRIPTION,
        "resource_group_name": GOOD_GROUP,
        "workspace_id": GOOD_WORKSPACE_ID,
        "workspace_name": GOOD_WORKSPACE_NAME,
        "verify_ssl": False,
        "timeout": "5",
        "authority_host": fake.base,
        "management_host": fake.base,
        "loganalytics_host": fake.base,
    }


def make_client(config, **overrides):
    merged = dict(config)
    merged.update(overrides)
    return AzureClient(merged)
