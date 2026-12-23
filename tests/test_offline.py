"""Offline tests for the Azure Log Analytics v2 connector (loopback FakeAzure, no network)."""

from __future__ import annotations

import ast
import json

import pytest
from conftest import CONNECTOR_DIR, GOOD_WORKSPACE_NAME

from ala.connections import AzureClient, ConnectorError, json_object
from ala.connector import AzureLogAnalyticsV2
from ala.operations import operations
from ala.typed import OPERATION_MODELS


def _search_input(**overrides):
    params = {"savedSearchId": "FailedSignIns", "category": "Sign-in hunts",
              "displayName": "Failed sign-ins", "query": "SeedAuth_CL | where ResultCode != 0"}
    params.update(overrides)
    return params


def test_info_json_and_operations_agree():
    info = json.loads((CONNECTOR_DIR / "info.json").read_text())
    declared = {op["operation"] for op in info["operations"]}
    assert declared == set(operations), "info.json and operations.py disagree"
    assert info["name"] == "azure-log-analytics-v2"
    assert info["label"] == "Azure Log Analytics"


def test_client_methods_called_by_operations_exist():
    """Every AzureClient method operations.py calls exists on the class (an AST guard: offline
    mocks hide a renamed method until a live box fails mid-run)."""
    tree = ast.parse((CONNECTOR_DIR / "operations.py").read_text())
    called = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Call) and isinstance(node.func.value.func, ast.Name)
                and node.func.value.func.id == "_client"):
            called.add(node.func.attr)
    assert called, "operations.py should call the client"
    missing = sorted(name for name in called if not callable(getattr(AzureClient, name, None)))
    assert not missing, "operations.py calls missing AzureClient methods: {0}".format(missing)


def test_connector_rejects_unknown_operation(config):
    with pytest.raises(ConnectorError):
        AzureLogAnalyticsV2().execute(config, "no_such_op", {})


# --- authentication ------------------------------------------------------------

def test_check_health_acquires_both_scopes(config, fake):
    assert AzureLogAnalyticsV2().check_health(config) is True
    assert sorted(fake.token_scopes) == sorted(["https://management.azure.com/.default",
                                                "https://api.loganalytics.io/.default"])


def test_one_token_per_scope_is_cached_across_operations(config, fake):
    operations["execute_query"](config, {"query": "print 1"})
    operations["list_saved_searches"](config, {})
    operations["execute_query"](config, {"query": "print 2"})
    assert fake.token_hits == 2, "one management and one Log Analytics token, reused"


def test_expired_token_is_requested_again(config, fake):
    fake.expires_in = 0
    operations["execute_query"](config, {"query": "print 1"})
    operations["execute_query"](config, {"query": "print 2"})
    assert fake.token_hits == 2


def test_wrong_secret_is_refused_without_echoing_it(config, fake):
    config = dict(config, client_secret="not-the-secret")
    with pytest.raises(ConnectorError) as error:
        operations["execute_query"](config, {"query": "print 1"})
    assert "AADSTS7000215" in str(error.value)
    assert "not-the-secret" not in str(error.value)
    assert "Trace ID" not in str(error.value)


def test_a_different_secret_does_not_reuse_a_cached_token(config, fake):
    operations["execute_query"](config, {"query": "print 1"})
    with pytest.raises(ConnectorError, match="AADSTS7000215"):
        operations["execute_query"](dict(config, client_secret="rotated-or-wrong"), {"query": "print 1"})


def test_missing_credentials_are_refused(config):
    with pytest.raises(ConnectorError, match="Tenant ID, Client ID and Client Secret"):
        AzureClient(dict(config, client_id=""))


@pytest.mark.parametrize("host", ["ftp://example.com", "example.com", "https://user:secret@example.com",
                                  "https://example.com?x=1"])
def test_an_endpoint_that_is_not_a_plain_http_url_is_refused(config, host):
    with pytest.raises(ConnectorError, match="http or https URL"):
        AzureClient(dict(config, management_host=host))


# --- Log Analytics query -------------------------------------------------------

def test_execute_query_returns_records_and_primary_table(config):
    result = operations["execute_query"](config, {"query": "SeedAuth_CL | take 2"})
    assert result["row_count"] == 2
    assert result["columns"] == ["Account", "ResultCode"]
    assert result["records"][0] == {"Account": "alice@example.com", "ResultCode": 50126}
    assert result["primary_table"] == "PrimaryResult"


def test_execute_query_with_no_rows(config):
    result = operations["execute_query"](config, {"query": "SeedAuth_CL | where NoRows"})
    assert result["row_count"] == 0
    assert result["records"] == []


def test_execute_query_bad_kql_is_normalized(config):
    with pytest.raises(ConnectorError, match="HTTP 400 BadArgumentError"):
        operations["execute_query"](config, {"query": "BadSyntax !!"})


def test_execute_query_unknown_workspace_is_404(config):
    with pytest.raises(ConnectorError, match="HTTP 404 WorkspaceNotFound"):
        operations["execute_query"](config, {"query": "print 1", "workspace_id": "not-a-workspace"})


def test_execute_query_needs_a_query_and_a_workspace(config):
    with pytest.raises(ConnectorError, match="Query is required"):
        operations["execute_query"](config, {"query": "  "})
    with pytest.raises(ConnectorError, match="Workspace ID is required"):
        operations["execute_query"](dict(config, workspace_id=""), {"query": "print 1"})


def test_execute_query_sends_timespan_and_extra_workspaces(config, fake):
    operations["execute_query"](config, {"query": "print 1", "timespan": "PT1H",
                                         "workspace_name": "one, two"})
    assert ("POST", "/v1/workspaces/ws-guid-test/query") in fake.requests


# --- saved searches -------------------------------------------------------------

def test_saved_search_round_trip(config):
    created = operations["create_saved_searches"](config, _search_input())
    assert created["properties"]["displayName"] == "Failed sign-ins"
    assert created["name"] == "FailedSignIns"

    fetched = operations["get_saved_searches"](config, {"savedSearchId": "FailedSignIns"})
    assert fetched["properties"]["query"] == "SeedAuth_CL | where ResultCode != 0"

    listed = operations["list_saved_searches"](config, {})
    assert listed["count"] == 1

    updated = operations["update_saved_searches"](config, _search_input(displayName="Renamed"))
    assert updated["properties"]["displayName"] == "Renamed"

    deleted = operations["delete_saved_search"](config, {"savedSearchId": "FailedSignIns"})
    assert deleted["savedSearchId"] == "FailedSignIns"
    assert operations["list_saved_searches"](config, {})["count"] == 0


def test_create_merges_additional_fields_from_json_text(config):
    created = operations["create_saved_searches"](
        config, _search_input(additional_fields='{"functionAlias": "FailedSignIns"}'))
    assert created["properties"]["functionAlias"] == "FailedSignIns"


def test_create_with_stale_etag_is_refused(config):
    operations["create_saved_searches"](config, _search_input())
    with pytest.raises(ConnectorError, match="HTTP 412"):
        operations["create_saved_searches"](config, _search_input(etag="stale"))


def test_update_overwrites_whatever_the_etag(config):
    operations["create_saved_searches"](config, _search_input())
    updated = operations["update_saved_searches"](config, _search_input(displayName="Overwritten"))
    assert updated["properties"]["displayName"] == "Overwritten"


def test_get_missing_saved_search_is_404(config):
    with pytest.raises(ConnectorError, match="HTTP 404 NotFound"):
        operations["get_saved_searches"](config, {"savedSearchId": "NoSuchSearch"})


def test_delete_missing_saved_search_is_404(config):
    with pytest.raises(ConnectorError, match="HTTP 404 NotFound"):
        operations["delete_saved_search"](config, {"savedSearchId": "NoSuchSearch"})


def test_saved_search_needs_a_workspace_name(config):
    with pytest.raises(ConnectorError, match="Workspace Name is required"):
        operations["list_saved_searches"](dict(config, workspace_name=""), {})


def test_saved_search_needs_the_subscription(config):
    with pytest.raises(ConnectorError, match="Subscription ID and Resource Group"):
        operations["list_saved_searches"](dict(config, subscription_id=""), {"workspace_name": GOOD_WORKSPACE_NAME})


def test_saved_search_in_another_subscription_is_403(config):
    with pytest.raises(ConnectorError, match="HTTP 403 AuthorizationFailed"):
        operations["list_saved_searches"](dict(config, subscription_id="sub-other"), {})


def test_create_needs_category_and_query(config):
    with pytest.raises(ConnectorError, match="category"):
        operations["create_saved_searches"](config, _search_input(category=""))


def test_additional_fields_must_be_an_object(config):
    with pytest.raises(ConnectorError, match="JSON object"):
        operations["create_saved_searches"](config, _search_input(additional_fields="[1, 2]"))


# --- generic endpoint ------------------------------------------------------------

def test_api_request_management_echo_carries_default_api_version(config, fake):
    result = operations["execute_api_request"](config, {
        "service": "management", "method": "GET", "endpoint": "/echo",
        "query_params": {"$top": "5"}})
    assert result["service"] == "management"
    assert result["response"]["query"]["api-version"] == "2020-08-01"
    assert result["response"]["query"]["$top"] == "5"


def test_api_request_loganalytics_echo_posts_a_body(config, fake):
    result = operations["execute_api_request"](config, {
        "service": "loganalytics", "method": "POST", "endpoint": "/v1/echo",
        "request_body": {"query": "print 1"}})
    assert result["response"]["body"] == {"query": "print 1"}
    assert result["response"]["query"]["api-version"] == "2022-10-27_Preview"


def test_api_request_refuses_a_full_url(config):
    with pytest.raises(ConnectorError, match="path such as"):
        operations["execute_api_request"](config, {"endpoint": "https://example.com/echo"})


def test_api_request_refuses_traversal(config):
    with pytest.raises(ConnectorError, match="path such as"):
        operations["execute_api_request"](config, {"endpoint": "/subscriptions/../echo"})


def test_api_request_refuses_an_unknown_service_or_method(config):
    with pytest.raises(ConnectorError, match="management or loganalytics"):
        operations["execute_api_request"](config, {"service": "graph", "endpoint": "/echo"})
    with pytest.raises(ConnectorError, match="Method must be"):
        operations["execute_api_request"](config, {"endpoint": "/echo", "method": "TRACE"})


def test_api_request_throttling_is_normalized(config):
    with pytest.raises(ConnectorError, match="HTTP 429"):
        operations["execute_api_request"](config, {"endpoint": "/throttle"})


def test_json_object_accepts_dict_text_and_empty():
    assert json_object({"a": 1}, "X") == {"a": 1}
    assert json_object('{"a": 1}', "X") == {"a": 1}
    assert json_object("", "X") == {}
    with pytest.raises(ConnectorError):
        json_object("[1]", "X")


# --- models -----------------------------------------------------------------------

def test_offline_outputs_validate_against_their_models(config):
    """Each operation's real output (against the fake) validates against its output model."""
    operations["create_saved_searches"](config, _search_input())
    outputs = {
        "execute_query": operations["execute_query"](config, {"query": "SeedAuth_CL | take 2"}),
        "list_saved_searches": operations["list_saved_searches"](config, {}),
        "get_saved_searches": operations["get_saved_searches"](config, {"savedSearchId": "FailedSignIns"}),
        "update_saved_searches": operations["update_saved_searches"](config, _search_input(displayName="Again")),
        "execute_api_request": operations["execute_api_request"](config, {"endpoint": "/echo"}),
        "delete_saved_search": operations["delete_saved_search"](config, {"savedSearchId": "FailedSignIns"}),
    }
    assert set(outputs) | {"create_saved_searches"} == set(operations)
    for op, result in outputs.items():
        OPERATION_MODELS[op][1].model_validate(result)
    OPERATION_MODELS["create_saved_searches"][1].model_validate(
        operations["create_saved_searches"](config, _search_input(savedSearchId="Second")))


def test_input_models_accept_the_playbook_shapes():
    OPERATION_MODELS["execute_query"][0].model_validate({"query": "print 1"})
    OPERATION_MODELS["create_saved_searches"][0].model_validate(_search_input(etag=""))
    OPERATION_MODELS["execute_api_request"][0].model_validate({"endpoint": "/echo", "service": "loganalytics"})

