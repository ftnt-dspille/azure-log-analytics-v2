"""Pydantic models for every Azure Log Analytics operation: the input a playbook sends and the output
it gets back.

``OPERATION_MODELS`` maps each operation to ``(InputModel, OutputModel)``. The connector returns plain
dicts; these models are the contract. Output models allow extra keys so a field Azure adds later does
not break a playbook.
"""
from __future__ import annotations

from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field


class _Model(BaseModel):
    model_config = ConfigDict(extra="allow")


# --- inputs -------------------------------------------------------------------

class ExecuteQueryInput(_Model):
    query: str = Field(min_length=1, description="KQL query text.")
    workspace_id: Optional[str] = Field(default=None, description="Workspace (customer) ID.")
    timespan: Optional[str] = Field(default=None, description="ISO 8601 duration, for example PT12H.")
    workspace_name: Optional[str] = Field(default=None, description="Comma-separated extra workspaces.")


class ListSavedSearchesInput(_Model):
    workspace_name: Optional[str] = None


class GetSavedSearchInput(_Model):
    savedSearchId: str = Field(min_length=1)
    workspace_name: Optional[str] = None


class CreateSavedSearchInput(_Model):
    savedSearchId: str = Field(min_length=1)
    workspace_name: Optional[str] = None
    category: str = Field(min_length=1)
    displayName: str = Field(min_length=1)
    query: str = Field(min_length=1)
    etag: Optional[str] = None
    additional_fields: Optional[Union[dict[str, Any], str]] = None


class UpdateSavedSearchInput(_Model):
    savedSearchId: str = Field(min_length=1)
    workspace_name: Optional[str] = None
    category: str = Field(min_length=1)
    displayName: str = Field(min_length=1)
    query: str = Field(min_length=1)
    additional_fields: Optional[Union[dict[str, Any], str]] = None


class DeleteSavedSearchInput(_Model):
    savedSearchId: str = Field(min_length=1)
    workspace_name: Optional[str] = None


class ApiRequestInput(_Model):
    service: Literal["management", "loganalytics"] = "management"
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    endpoint: str = Field(min_length=1, description="Path on the chosen service.")
    query_params: Optional[Union[dict[str, Any], str]] = None
    request_body: Optional[Union[dict[str, Any], str]] = None


# --- outputs ------------------------------------------------------------------

class QueryOutput(_Model):
    tables: list[dict[str, Any]] = []
    primary_table: str = ""
    columns: list[str] = []
    records: list[dict[str, Any]] = []
    row_count: int = 0


class SavedSearch(_Model):
    id: str
    name: Optional[str] = None
    etag: Optional[str] = None
    type: Optional[str] = None
    properties: dict[str, Any] = {}


class SavedSearchList(_Model):
    value: list[SavedSearch] = []
    count: int = 0


class DeleteOutput(_Model):
    result: str
    savedSearchId: str


class ApiRequestOutput(_Model):
    service: str
    method: str
    endpoint: str
    response: Optional[Any] = None


OPERATION_MODELS: dict[str, tuple[type[BaseModel], type[BaseModel]]] = {
    "execute_query": (ExecuteQueryInput, QueryOutput),
    "list_saved_searches": (ListSavedSearchesInput, SavedSearchList),
    "get_saved_searches": (GetSavedSearchInput, SavedSearch),
    "create_saved_searches": (CreateSavedSearchInput, SavedSearch),
    "update_saved_searches": (UpdateSavedSearchInput, SavedSearch),
    "delete_saved_search": (DeleteSavedSearchInput, DeleteOutput),
    "execute_api_request": (ApiRequestInput, ApiRequestOutput),
}
