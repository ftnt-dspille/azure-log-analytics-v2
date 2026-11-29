# Azure Log Analytics v2 - FortiSOAR connector

A FortiSOAR connector for Azure Log Analytics: run KQL queries against a workspace, manage saved
searches through Azure Resource Manager, and call any endpoint of either service with the connector's
own Entra ID credentials. This is the next major version of the stock `azure-log-analytics` 2.0.1
connector; install it alongside the stock one, which is left as it is.

Authentication is a Microsoft Entra ID app registration (client credentials: tenant ID, client ID,
client secret). Tokens are requested on the v2.0 token endpoint, one per Azure service, and cached in
the integrations worker until shortly before they expire.

## Operations

- **Execute Query** (`execute_query`): POST /v1/workspaces/{id}/query. Returns every result table, the
  primary table's records as dictionaries, the column names and the row count. An optional
  comma-separated list of additional workspaces makes a cross-workspace query.
- **List / Get / Create / Update / Delete Saved Search** (`list_saved_searches`, `get_saved_searches`,
  `create_saved_searches`, `update_saved_searches`, `delete_saved_search`): saved searches of a
  workspace through Azure Resource Manager. Create replaces a saved search with the same ID.
  Update overwrites whatever the ETag.
- **Execute API Request** (`execute_api_request`): any endpoint on `management` (management.azure.com)
  or `loganalytics` (api.loganalytics.io), with a method, query parameters and a JSON body. A full URL
  is refused, so the token only reaches the configured host. The api-version defaults to the one the
  service needs.

Behaviour to know about (found on live captures):

- Deleting a saved search that does not exist succeeds: Resource Manager treats DELETE as idempotent.
- A workspace name that is not in the resource group is refused with **403 AuthorizationFailed**, not
  404, because the role check runs before the lookup.

## Configuration

| Field | Value |
|---|---|
| Tenant ID | `<tenant-id>` |
| Client ID | `<client-id>` |
| Client Secret | the app's secret value |
| Subscription ID | `<subscription-id>` (saved searches) |
| Resource Group Name | `<resource-group>` (saved searches) |
| Default Workspace ID | optional; Execute Query uses it when the action leaves the workspace ID empty |
| Default Workspace Name | optional; the saved-search actions use it when the action leaves the name empty |
| Verify SSL | on |

Leave the authority, management and Log Analytics host fields empty for the public cloud. They exist for
sovereign clouds and test doubles, and accept https only (plain http for a loopback host).

## Entra ID setup

1. Entra ID > App registrations > New registration (single tenant).
2. Certificates & secrets > New client secret; copy the secret Value.
3. Grant the app on the workspace: **Log Analytics Reader** to query, **Log Analytics Contributor** to
   create, update and delete saved searches (Log Analytics Contributor also covers reads).

## Setting up a test environment

Placeholders in angle brackets; never commit real IDs.

```bash
az login
az account set --subscription <subscription-id>

az group create -n <resource-group> -l eastus
az monitor log-analytics workspace create -g <resource-group> -n <workspace-name> -l eastus \
  --retention-time 30

# Grant the app (use the app's object ID from Entra ID)
az role assignment create --assignee-object-id <app-object-id> --assignee-principal-type ServicePrincipal \
  --role "Log Analytics Reader" \
  --scope /subscriptions/<subscription-id>/resourceGroups/<resource-group>/providers/Microsoft.OperationalInsights/workspaces/<workspace-name>
az role assignment create --assignee-object-id <app-object-id> --assignee-principal-type ServicePrincipal \
  --role "Log Analytics Contributor" \
  --scope /subscriptions/<subscription-id>/resourceGroups/<resource-group>/providers/Microsoft.OperationalInsights/workspaces/<workspace-name>
```

**Seed data.** The live hunts read a custom table (`SeedAuth_CL`: TimeGenerated, Account, IPAddress,
Action, ResultCode, Severity, Host). The test environment fills it through a data collection endpoint and
rule with placeholder rows (example.com accounts, 203.0.113.0/24 addresses). The connector does not
create tables.

**Connector configuration** (FortiSOAR > Connectors > Azure Log Analytics): the table above.

## Tests

```
python -m pip install -r tests/requirements.txt
pytest                 # offline: loopback FakeAzure (Entra ID, Log Analytics, ARM), coverage gate
```

The success and error mocks in `fixtures/live/` are captured from a live workspace by
`tools/capture_log_analytics.py capture` and sanitized (zeroed GUIDs, placeholder names, fixed
timestamps). The 400, 401, 403 and 404 status mocks are live; the 429 is synthetic because Azure
throttling cannot be provoked on demand. `fixtures/registry.py` says so.

The coverage gate fails when an operation lacks its models, a mock that validates, an error mock or an
offline test; when a status class is missing; when a tracked file carries a lab address, a capture date, or
an en or em dash.

### Make targets

- `make test`: offline suite with the coverage gate (`COV_MIN`, default 80). No workspace.
- `make seed`: checks that `SeedAuth_CL` holds the seed rows (written by the Sentinel connector's `make seed`) and
  writes `scratch/seed.json` (the workspace ARM path and the configuration name). Needs `LA_SUBSCRIPTION_ID`,
  `LA_RESOURCE_GROUP`, `LA_WORKSPACE_NAME`, `LA_CONFIG_NAME` and a signed-in `az`.
- `make warm INSTANCE=<alias>`: writes `.cache/fsr_reference.db`, the box's catalog copy that `fsrpb` needs to
  compile the playbooks. Run it once per box.
- `make live INSTANCE=<alias>`: installs the staged connector if the box does not serve it yet, compiles
  `playbooks/playbooks.yaml`, deploys the collection, and runs every operation and branch in `live.yaml`.
  Writes `docs/live-record.json`. Add `LIVE_ENV=<envrun file>` to load the seed inputs, and
  `PYFSR="-e /path/to/pyfsr"` for a local pyfsr build with the live harness; the box alias is the pyfsr registry name.

## Packaging

`scripts/package.sh` builds `dist/azure-log-analytics-v2-<version>.tgz` (single top-level
`azure-log-analytics-v2/` directory). It prefers git-tracked files and falls back to the working tree
excluding tests, scripts, dist and caches.
