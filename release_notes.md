# Release notes

## 3.0.2

- Optional base-URL override fields (leave empty for the real service; set to a mock server for demos and tests). With the fields empty nothing changes.

## 3.0.1

Sample playbooks now cover every operation: 5 per-operation playbooks were added beside the existing use-case playbooks. Each one takes its operation's parameters as typed inputs, makes one connector call and returns a summary. The sample collection is renamed to "Sample - Azure Log Analytics - 3.0.1".

No connector code changed. Verification: offline tests and compile/validate. The new playbooks have not been run against a live box.

## 3.0.0

Azure Log Analytics v2: the next major version of the stock `azure-log-analytics` 2.0.1 connector.

Operations (seven, each with typed input and output models, a live success mock and a live error mock):

- Execute Query (`execute_query`): KQL against a workspace. Returns every result table, the primary table's records as dictionaries, the column names and the row count. The workspace ID comes from the action or the configuration.
- List, Get, Create, Update and Delete Saved Search (`list_saved_searches`, `get_saved_searches`, `create_saved_searches`, `update_saved_searches`, `delete_saved_search`): through Azure Resource Manager. The workspace name comes from the action or the configuration.
- Execute API Request (`execute_api_request`): any endpoint of Azure Resource Manager (management) or the Log Analytics data plane (loganalytics), with the connector's own Entra ID credentials. A full URL is refused, so the token only reaches the configured host.

Authentication: Entra ID client credentials on the v2.0 token endpoint, with one token per Azure service (management and Log Analytics). Tokens are cached in process until shortly before they expire; the cache is keyed by the secret's digest, so a changed secret never reuses an old token.

Behaviour found on live captures:

- A DELETE of a saved search that does not exist returns success (Resource Manager is idempotent). The Delete Saved Search action therefore reports success for a missing ID.
- A workspace name that is not in the resource group is refused with 403 AuthorizationFailed, not 404, because the role check runs before the lookup.

Changes from 2.0.1:

- The configuration carries the subscription ID, resource group, and optional default workspace ID and name. Actions fall back to them when they leave the workspace fields empty.
- Execute Query takes an optional comma-separated list of additional workspaces for a cross-workspace query.
- Optional endpoint hosts in the configuration for sovereign clouds and test doubles; plain http is accepted only for a loopback host.
