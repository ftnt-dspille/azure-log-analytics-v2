"""Operation handlers for the Azure Log Analytics v2 connector."""

from __future__ import annotations

from urllib.parse import quote

from connectors.core.connector import ConnectorError

from .connections import ALLOWED_METHODS, SERVICE_SCOPE, AzureClient, json_object


def _client(config):
    return AzureClient(config)


def _text(params, name):
    return (params.get(name) or '').strip() if isinstance(params.get(name), str) else ''


def _workspace_name(config, params):
    name = _text(params, 'workspace_name') or (config.get('workspace_name') or '').strip()
    if not name:
        raise ConnectorError('Workspace Name is required: set it on the action or in the configuration')
    return name


def _saved_search_collection(config, workspace_name):
    subscription = (config.get('subscription_id') or '').strip()
    group = (config.get('resource_group_name') or '').strip()
    if not (subscription and group):
        raise ConnectorError('Subscription ID and Resource Group Name are required for saved searches')
    return ('/subscriptions/{0}/resourceGroups/{1}/providers/Microsoft.OperationalInsights/'
            'workspaces/{2}/savedSearches').format(subscription, group, quote(workspace_name, safe=''))


def _saved_search_id(params):
    search_id = _text(params, 'savedSearchId')
    if not search_id:
        raise ConnectorError('Saved Search ID is required')
    return search_id


def _query_result(raw):
    """Flattens the Log Analytics answer: every table, the primary table and its records as dicts."""
    tables = raw.get('tables') or []
    primary = tables[0] if tables else {}
    columns = [column.get('name') for column in primary.get('columns') or []]
    records = [dict(zip(columns, row)) for row in primary.get('rows') or []]
    return {'tables': tables, 'primary_table': primary.get('name') or '', 'columns': columns,
            'records': records, 'row_count': len(records)}


def execute_query(config, params, **_):
    query = _text(params, 'query')
    if not query:
        raise ConnectorError('Query is required')
    workspace_id = _text(params, 'workspace_id') or (config.get('workspace_id') or '').strip()
    if not workspace_id:
        raise ConnectorError('Workspace ID is required: set it on the action or in the configuration')
    body = {'query': query}
    timespan = _text(params, 'timespan')
    if timespan:
        body['timespan'] = timespan
    extra = [name.strip() for name in (_text(params, 'workspace_name') or '').split(',') if name.strip()]
    if extra:
        body['workspaces'] = extra
    raw = _client(config).request('loganalytics', 'POST', '/v1/workspaces/{0}/query'.format(
        quote(workspace_id, safe='')), body=body)
    return _query_result(raw)


def list_saved_searches(config, params, **_):
    workspace = _workspace_name(config, params)
    raw = _client(config).request('management', 'GET', _saved_search_collection(config, workspace))
    value = raw.get('value') or []
    return {'value': value, 'count': len(value)}


def get_saved_searches(config, params, **_):
    workspace = _workspace_name(config, params)
    search_id = _saved_search_id(params)
    return _client(config).request('management', 'GET', '{0}/{1}'.format(
        _saved_search_collection(config, workspace), quote(search_id, safe='')))


def _saved_search_payload(params, etag):
    properties = {'category': _text(params, 'category'), 'displayName': _text(params, 'displayName'),
                  'query': _text(params, 'query')}
    missing = [name for name, value in properties.items() if not value]
    if missing:
        raise ConnectorError('Required: ' + ', '.join(missing))
    properties.update(json_object(params.get('additional_fields'), 'Additional Fields'))
    payload = {'properties': properties}
    if etag:
        payload['etag'] = etag
    return payload


def create_saved_searches(config, params, **_):
    workspace = _workspace_name(config, params)
    search_id = _saved_search_id(params)
    payload = _saved_search_payload(params, _text(params, 'etag'))
    return _client(config).request('management', 'PUT', '{0}/{1}'.format(
        _saved_search_collection(config, workspace), quote(search_id, safe='')), body=payload)


def update_saved_searches(config, params, **_):
    workspace = _workspace_name(config, params)
    search_id = _saved_search_id(params)
    payload = _saved_search_payload(params, '*')
    return _client(config).request('management', 'PUT', '{0}/{1}'.format(
        _saved_search_collection(config, workspace), quote(search_id, safe='')), body=payload)


def delete_saved_search(config, params, **_):
    workspace = _workspace_name(config, params)
    search_id = _saved_search_id(params)
    _client(config).request('management', 'DELETE', '{0}/{1}'.format(
        _saved_search_collection(config, workspace), quote(search_id, safe='')))
    return {'result': 'Deleted saved search {0} successfully'.format(search_id), 'savedSearchId': search_id}


def execute_api_request(config, params, **_):
    service = (_text(params, 'service') or 'management').lower()
    if service not in SERVICE_SCOPE:
        raise ConnectorError('Service must be management or loganalytics')
    method = (_text(params, 'method') or 'GET').upper()
    if method not in ALLOWED_METHODS:
        raise ConnectorError('Method must be one of: ' + ', '.join(ALLOWED_METHODS))
    endpoint = _text(params, 'endpoint')
    if not endpoint:
        raise ConnectorError('Endpoint is required')
    query_params = json_object(params.get('query_params'), 'Query Parameters')
    body = json_object(params.get('request_body'), 'Request Body') or None
    response = _client(config).request(service, method, endpoint, query_params=query_params or None, body=body)
    return {'service': service, 'method': method, 'endpoint': endpoint, 'response': response}


operations = {
    'execute_query': execute_query,
    'list_saved_searches': list_saved_searches,
    'get_saved_searches': get_saved_searches,
    'create_saved_searches': create_saved_searches,
    'update_saved_searches': update_saved_searches,
    'delete_saved_search': delete_saved_search,
    'execute_api_request': execute_api_request,
}
