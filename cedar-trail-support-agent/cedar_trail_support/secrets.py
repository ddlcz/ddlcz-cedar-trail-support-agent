"""Secret retrieval via Google Cloud Secret Manager with local env-var fallback."""

from __future__ import annotations

import logging
import os
from typing import Any, Literal

logger = logging.getLogger(__name__)


class SecretLoader:
    """Loads runtime secrets without hardcoding credentials in source control."""

    def __init__(
        self,
        *,
        provider: Literal["env", "secret_manager"] = "env",
        client: Any | None = None,
    ) -> None:
        self._provider = provider
        self._client = client

    def _get_client(self) -> Any:
        if self._client is None:
            from google.cloud import secretmanager  # type: ignore[import-untyped]

            self._client = secretmanager.SecretManagerServiceClient()
        return self._client

    def access_secret_version(self, secret_resource: str) -> str:
        """Fetches a secret version payload from Google Cloud Secret Manager.

        Args:
            secret_resource: Full resource name, e.g.
                ``projects/{project}/secrets/{name}/versions/latest``.
        """
        if not secret_resource.startswith("projects/") or "/secrets/" not in secret_resource:
            raise ValueError(
                "secret_resource must match 'projects/{project}/secrets/{name}/versions/{version}'."
            )
        response = self._get_client().access_secret_version(
            request={"name": secret_resource}
        )
        return str(response.payload.data.decode("utf-8"))

    def get_secret(
        self,
        *,
        env_var: str,
        secret_resource: str | None = None,
        required: bool = False,
    ) -> str | None:
        """Resolves a secret from Secret Manager (when enabled) or an env var."""
        if self._provider == "secret_manager" and secret_resource:
            logger.info(
                "Loading secret from Google Cloud Secret Manager.",
                extra={"event_type": "secret_loaded", "env_var": env_var},
            )
            return self.access_secret_version(secret_resource)

        value = os.getenv(env_var)
        if value is not None:
            stripped = value.strip()
            if stripped:
                return stripped

        if required:
            raise RuntimeError(
                f"Required secret '{env_var}' is not configured. Supply it via "
                "Secret Manager (SECRET_PROVIDER=secret_manager) or the environment."
            )
        return None
