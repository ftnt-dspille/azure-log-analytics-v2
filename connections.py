"""Entra ID client credentials and HTTP for the Azure Log Analytics connector.

Two Azure services sit behind one connector: Azure Resource Manager (management.azure.com) for
saved searches and any management endpoint, and the Log Analytics data plane (api.loganalytics.io)
for KQL queries. Each service has its own token scope. Tokens are cached in process until shortly
before they expire, so one configuration can serve several operations without re-authenticating.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from urllib.parse import urlsplit

import requests

from connectors.core.connector import ConnectorError

PUBLIC_AUTHORITY = 'https://login.microsoftonline.com'
PUBLIC_MANAGEMENT = 'https://management.azure.com'
PUBLIC_LOGANALYTICS = 'https://api.loganalytics.io'
MANAGEMENT_SCOPE = 'https://management.azure.com/.default'
LOGANALYTICS_SCOPE = 'https://api.loganalytics.io/.default'

SERVICE_SCOPE = {'management': MANAGEMENT_SCOPE, 'loganalytics': LOGANALYTICS_SCOPE}
#: api-version sent when the caller does not give one (saved searches and the query endpoint need these)
SERVICE_API_VERSION = {'management': '2020-08-01', 'loganalytics': '2022-10-27_Preview'}
ALLOWED_METHODS = ('GET', 'POST', 'PUT', 'PATCH', 'DELETE')
EXPIRY_MARGIN = 120

_token_cache: dict = {}
_token_lock = threading.Lock()


def _bool(value, default):
    if value is None or value == '':
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('true', '1', 'yes', 'on')


def _override(value, default: str, label: str) -> str:
    """The base URL of an optional override field. Empty means the real service (``default``); anything else
    must be an http(s) URL with no credentials, query or fragment, so a mock server or proxy can stand in."""
    value = str(value or '').strip()
    if not value:
        return default
    try:
        parts = urlsplit(value)
        valid = (parts.scheme in ('http', 'https') and bool(parts.hostname) and not parts.username
                 and not parts.password and not parts.query and not parts.fragment)
    except ValueError:
        valid = False
    if not valid:
        raise ConnectorError('%s must be an http or https URL without credentials, query or fragment: %r'
                             % (label, value))
    return value.rstrip('/')


def _host(value, default):
    """A configured endpoint (empty = the real service). A full http(s) URL is accepted so a sovereign cloud,
    a proxy or a mock server can stand in; credentials, query and fragment are refused."""
    return _override(value, default, 'Endpoint URL')


def json_object(value, label):
    """A JSON object from a dict or a JSON string; empty input gives an empty dict."""
    if value is None or value == '':
        return {}
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            raise ConnectorError('{0} must be a JSON object'.format(label))
    if not isinstance(value, dict):
        raise ConnectorError('{0} must be a JSON object'.format(label))
    return value


def _entra_message(response):
    try:
        body = response.json()
        text = body.get('error_description') or body.get('error') or ''
    except (ValueError, AttributeError):
        text = response.text or ''
    return str(text).split(' Trace ID')[0].strip()[:300]


def _api_error(method, path, response):
    code, message = '', ''
    try:
        error = response.json().get('error') or {}
        code = error.get('code') or ''
        message = error.get('message') or ''
    except (ValueError, AttributeError):
        message = (response.text or '')[:300]
    return 'Request {0} {1} returned HTTP {2} {3}: {4}'.format(
        method, path, response.status_code, code, message).rstrip(' :')


class AzureClient(object):
    def __init__(self, config):
        self.tenant_id = (config.get('tenant_id') or '').strip()
        self.client_id = (config.get('client_id') or '').strip()
        self.client_secret = config.get('client_secret') or ''
        if not (self.tenant_id and self.client_id and self.client_secret):
            raise ConnectorError('Tenant ID, Client ID and Client Secret are required in the configuration')
        self.verify_ssl = _bool(config.get('verify_ssl'), True)
        self.timeout = int(config.get('timeout') or 30)
        self.authority = _host(config.get('authority_host'), PUBLIC_AUTHORITY)
        self.hosts = {
            'management': _host(config.get('management_host'), PUBLIC_MANAGEMENT),
            'loganalytics': _host(config.get('loganalytics_host'), PUBLIC_LOGANALYTICS),
        }

    def token(self, scope):
        # The secret's digest is part of the key: a different secret must never reuse a cached token.
        secret_digest = hashlib.sha256(self.client_secret.encode('utf-8')).hexdigest()
        key = (self.authority, self.tenant_id, self.client_id, secret_digest, scope)
        with _token_lock:
            cached = _token_cache.get(key)
        if cached and cached[1] - EXPIRY_MARGIN > time.time():
            return cached[0]
        url = '{0}/{1}/oauth2/v2.0/token'.format(self.authority, self.tenant_id)
        data = {'grant_type': 'client_credentials', 'client_id': self.client_id,
                'client_secret': self.client_secret, 'scope': scope}
        try:
            response = requests.post(url, data=data, verify=self.verify_ssl, timeout=self.timeout)
        except requests.exceptions.SSLError:
            raise ConnectorError('An SSL error occurred while requesting an access token')
        except requests.exceptions.RequestException:
            raise ConnectorError('A connection error occurred while requesting an access token')
        if response.status_code != 200:
            raise ConnectorError('Could not get an access token: HTTP {0}: {1}'.format(
                response.status_code, _entra_message(response)))
        body = response.json()
        token = body.get('access_token')
        if not token:
            raise ConnectorError('The token endpoint returned no access token')
        with _token_lock:
            lifetime = body.get('expires_in')
            lifetime = 3600 if lifetime is None else int(lifetime)
            _token_cache[key] = (token, time.time() + lifetime)
        return token

    def request(self, service, method, path, query_params=None, body=None):
        if service not in SERVICE_SCOPE:
            raise ConnectorError('Unknown service: {0}'.format(service))
        method = (method or 'GET').upper()
        if method not in ALLOWED_METHODS:
            raise ConnectorError('Unsupported HTTP method: {0}'.format(method))
        if not path or not path.startswith('/') or '://' in path or '..' in path:
            raise ConnectorError('Endpoint must be a path such as /subscriptions/... (no full URL, no ..)')
        headers = {'Authorization': 'Bearer ' + self.token(SERVICE_SCOPE[service]),
                   'Content-Type': 'application/json'}
        params = dict(query_params or {})
        params.setdefault('api-version', SERVICE_API_VERSION[service])
        try:
            response = requests.request(method, self.hosts[service] + path, headers=headers, params=params,
                                        json=body, verify=self.verify_ssl, timeout=self.timeout)
        except requests.exceptions.SSLError:
            raise ConnectorError('An SSL error occurred')
        except requests.exceptions.Timeout:
            raise ConnectorError('The request timed out')
        except requests.exceptions.ConnectionError:
            raise ConnectorError('A connection error occurred')
        except requests.exceptions.RequestException:
            raise ConnectorError('There was an error while handling the request')
        if response.status_code >= 400:
            raise ConnectorError(_api_error(method, path, response))
        if not (response.text or '').strip():
            return {}
        try:
            return response.json()
        except ValueError:
            return {'text': response.text}
