"""Azure Blob Storage service for original and translated SRT files."""

from __future__ import annotations

import os
from typing import Any

from azure.core.exceptions import AzureError, ResourceExistsError, ResourceNotFoundError
from azure.storage.blob import BlobServiceClient, ContentSettings


class StorageConfigError(RuntimeError):
    """Raised when required Azure Blob Storage configuration is missing."""


class StorageServiceError(RuntimeError):
    """Raised when Azure Blob Storage upload or download fails."""


def is_storage_configured() -> bool:
    """Return True when the Azure Storage connection string is configured."""
    return bool(os.environ.get("AZURE_STORAGE_CONNECTION_STRING", "").strip())


class AzureBlobStorageService:
    """Wrapper around Azure Blob Storage containers for SRT persistence."""

    def __init__(
        self,
        connection_string: str | None = None,
        upload_container: str | None = None,
        output_container: str | None = None,
        blob_service_client: Any | None = None,
    ) -> None:
        self.connection_string = (
            connection_string
            if connection_string is not None
            else os.environ.get("AZURE_STORAGE_CONNECTION_STRING", "").strip()
        )
        self.upload_container = (
            upload_container
            or os.environ.get("AZURE_STORAGE_UPLOAD_CONTAINER", "uploads").strip()
            or "uploads"
        )
        self.output_container = (
            output_container
            or os.environ.get("AZURE_STORAGE_OUTPUT_CONTAINER", "translated").strip()
            or "translated"
        )
        self._client = blob_service_client

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.connection_string:
            raise StorageConfigError(
                "Azure Blob Storage is not configured. Set AZURE_STORAGE_CONNECTION_STRING in your environment."
            )
        try:
            self._client = BlobServiceClient.from_connection_string(self.connection_string)
        except ValueError as exc:
            raise StorageConfigError(
                "AZURE_STORAGE_CONNECTION_STRING is invalid. Check your Azure Storage connection string."
            ) from exc
        return self._client

    def _ensure_container(self, container_name: str) -> None:
        client = self._get_client()
        try:
            client.create_container(container_name)
        except ResourceExistsError:
            pass
        except AzureError as exc:
            raise StorageServiceError(
                f"Failed to access Azure Blob container '{container_name}'."
            ) from exc

    def upload_bytes(self, container_name: str, blob_name: str, data: bytes) -> str:
        """Upload raw SRT bytes to the target Azure Blob container."""
        self._ensure_container(container_name)
        client = self._get_client()
        try:
            blob_client = client.get_blob_client(container=container_name, blob=blob_name)
            content_settings = ContentSettings(content_type="application/x-subrip; charset=utf-8")
            blob_client.upload_blob(data, overwrite=True, content_settings=content_settings)
            return blob_name
        except AzureError as exc:
            raise StorageServiceError(
                f"Failed to upload '{blob_name}' to container '{container_name}'."
            ) from exc

    def download_bytes(self, container_name: str, blob_name: str) -> bytes:
        """Download raw SRT bytes from the specified Azure Blob container."""
        client = self._get_client()
        try:
            blob_client = client.get_blob_client(container=container_name, blob=blob_name)
            return blob_client.download_blob().readall()
        except ResourceNotFoundError as exc:
            raise FileNotFoundError(
                f"Translated file '{blob_name}' was not found in storage."
            ) from exc
        except AzureError as exc:
            raise StorageServiceError(
                f"Failed to download '{blob_name}' from container '{container_name}'."
            ) from exc

    def upload_original(self, blob_name: str, data: bytes) -> str:
        """Store an uploaded original SRT file in the uploads container."""
        return self.upload_bytes(self.upload_container, blob_name, data)

    def upload_translated(self, blob_name: str, data: bytes) -> str:
        """Store a translated SRT file in the translated container."""
        return self.upload_bytes(self.output_container, blob_name, data)

    def download_translated(self, blob_name: str) -> bytes:
        """Retrieve a translated SRT file from the translated container."""
        return self.download_bytes(self.output_container, blob_name)
