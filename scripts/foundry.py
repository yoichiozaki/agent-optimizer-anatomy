"""Minimal client for the Foundry project data-plane API that keeps raw JSON."""

from __future__ import annotations

import os
import time

import requests
from azure.identity import DefaultAzureCredential

SCOPE = "https://ai.azure.com/.default"


class Foundry:
    def __init__(self, endpoint: str | None = None, api_version: str = "v1") -> None:
        endpoint = endpoint or os.environ.get("FOUNDRY_PROJECT_ENDPOINT")
        if not endpoint:
            raise SystemExit("Set FOUNDRY_PROJECT_ENDPOINT (see `azd env get-values`).")
        self.endpoint = endpoint.rstrip("/")
        self.api_version = api_version
        self.credential = DefaultAzureCredential()
        self._token = None

    def _headers(self) -> dict:
        if self._token is None or self._token.expires_on - 300 < time.time():
            self._token = self.credential.get_token(SCOPE)
        return {"Authorization": f"Bearer {self._token.token}"}

    def request(self, method: str, path: str, *, params: dict | None = None, json_body=None) -> requests.Response:
        query = {"api-version": self.api_version, **(params or {})}
        response = requests.request(method, f"{self.endpoint}{path}", params=query, json=json_body,
                                    headers=self._headers(), timeout=120)
        if not response.ok:
            # The body carries the service's reason (for example, a subscription missing from the allowlist).
            raise requests.HTTPError(f"{response.status_code} {method} {path}: {response.text[:2000]}",
                                     response=response)
        return response

    def get_json(self, path: str, **params):
        return self.request("GET", path, params=params).json()

    def post_json(self, path: str, body: dict, **params):
        return self.request("POST", path, params=params, json_body=body).json()

    def list_all(self, path: str, **params) -> list:
        """Follow `after` cursors until the list is exhausted."""
        items: list = []
        after = None
        while True:
            page = self.get_json(path, **params, **({"after": after} if after else {}))
            items.extend(page.get("data", []))
            if not page.get("has_more"):
                return items
            after = page.get("last_id") or (items[-1].get("id") if items else None)
            if after is None:
                return items
