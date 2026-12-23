"""The endpoint fields (authority, management, Log Analytics): empty keeps the real hosts, a URL goes to a stub."""

import importlib
import importlib.util
import json
import logging
import re
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

PACKAGE_DIR = Path(__file__).resolve().parent.parent
ALIAS = 'connector_under_test'


def _install_sdk_stub():
    if 'connectors.core.connector' in sys.modules:
        return

    class ConnectorError(Exception):
        pass

    class Connector:
        def __init__(self, *args, **kwargs):
            pass

    module = types.ModuleType('connectors.core.connector')
    module.Connector = Connector
    module.ConnectorError = ConnectorError
    module.get_logger = logging.getLogger
    for name in ('connectors', 'connectors.core'):
        sys.modules.setdefault(name, types.ModuleType(name))
    sys.modules['connectors.core.connector'] = module



@pytest.fixture(scope='session')
def package():
    """The connector package imported under a fixed name (its folder name has dashes)."""
    _install_sdk_stub()  # here, not at import: the other test modules install their own stand-in first
    spec = importlib.util.spec_from_file_location(
        ALIAS, PACKAGE_DIR / '__init__.py' if (PACKAGE_DIR / '__init__.py').exists() else PACKAGE_DIR / 'connector.py',
        submodule_search_locations=[str(PACKAGE_DIR)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[ALIAS] = module
    spec.loader.exec_module(module)
    return module


class StubServer:
    """Records every request; routes are (method, path regex) -> (status, json body)."""

    def __init__(self):
        self.requests = []
        self.routes = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _serve(self):
                length = int(self.headers.get('Content-Length') or 0)
                body = self.rfile.read(length).decode() if length else ''
                outer.requests.append({'method': self.command, 'path': self.path.split('?')[0], 'query': self.path,
                                       'headers': dict(self.headers), 'body': body})
                for method, pattern, status, payload in outer.routes:
                    if method == self.command and re.fullmatch(pattern, self.path.split('?')[0]):
                        data = json.dumps(payload).encode()
                        self.send_response(status)
                        self.send_header('Content-Type', 'application/json')
                        self.send_header('Content-Length', str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return
                self.send_response(404)
                self.send_header('Content-Length', '0')
                self.end_headers()

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _serve

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = 'http://127.0.0.1:%d' % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def route(self, method, pattern, payload, status=200):
        self.routes.append((method, pattern, status, payload))

    def paths(self):
        return [(r['method'], r['path']) for r in self.requests]

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def stub():
    server = StubServer()
    server.route('POST', r'.*/oauth2/v2\.0/token', {'access_token': 'stub-token', 'expires_in': 3600, 'token_type': 'Bearer'})
    yield server
    server.close()


CONFIG = {'tenant_id': 'tenant-1', 'client_id': 'app', 'client_secret': 'secret-1',
          'subscription_id': 'sub-1', 'resource_group_name': 'rg-example', 'workspace_name': 'ws-example'}


@pytest.fixture
def conn(package):
    return importlib.import_module(package.__name__ + '.connections')


def test_defaults_unchanged_without_override_fields(conn):
    client = conn.AzureClient(dict(CONFIG))
    assert client.authority == 'https://login.microsoftonline.com'
    assert client.hosts == {'management': 'https://management.azure.com', 'loganalytics': 'https://api.loganalytics.io'}
    blank = conn.AzureClient({**CONFIG, 'authority_host': '', 'management_host': ' ', 'loganalytics_host': None})
    assert (blank.authority, blank.hosts) == (client.authority, client.hosts)
    assert conn.MANAGEMENT_SCOPE == 'https://management.azure.com/.default'
    assert conn.LOGANALYTICS_SCOPE == 'https://api.loganalytics.io/.default'


def test_operation_reaches_stub_server(package, stub):
    ops = importlib.import_module(package.__name__ + '.operations')
    stub.route('GET', r'/arm/subscriptions/.*/savedSearches', {'value': [{'id': 's1'}]})
    config = {**CONFIG, 'authority_host': stub.url + '/login', 'management_host': stub.url + '/arm/',
              'loganalytics_host': stub.url + '/la'}
    assert ops.operations['list_saved_searches'](config, {})['count'] == 1
    assert ('POST', '/login/tenant-1/oauth2/v2.0/token') in stub.paths()
    assert any(p.startswith('/arm/subscriptions/sub-1/') for _, p in stub.paths())


def test_error_from_stub_surfaces(package, stub):
    ops = importlib.import_module(package.__name__ + '.operations')
    stub.route('GET', r'/arm/.*', {'error': {'code': 'ResourceNotFound', 'message': 'nope'}}, status=404)
    config = {**CONFIG, 'authority_host': stub.url, 'management_host': stub.url + '/arm'}
    with pytest.raises(Exception, match='ResourceNotFound'):
        ops.operations['list_saved_searches'](config, {})


@pytest.mark.parametrize('bad', ['ftp://host', 'http://user' + ':pw@host', 'http://host/?a=b', 'not a url'])
def test_malformed_override_rejected(conn, bad):
    from connectors.core.connector import ConnectorError
    with pytest.raises(ConnectorError):
        conn.AzureClient({**CONFIG, 'management_host': bad})
