"""Unit and route tests for the Azure Subtitle Translator application."""

from __future__ import annotations

import io
from unittest.mock import MagicMock

import pytest

from app import create_app
from services.storage import AzureBlobStorageService
from services.translator import (
    SRTValidationError,
    TranslatorConfigError,
    build_srt,
    parse_srt,
    translate_srt,
)

SAMPLE_SRT = (
    "1\n"
    "00:00:01,000 --> 00:00:03,500\n"
    "Hello, welcome to Azure!\n"
    "\n"
    "2\n"
    "00:00:04,000 --> 00:00:07,250\n"
    "Cloud computing makes\n"
    "scaling effortless.\n"
)


class InMemoryBlobStorage(AzureBlobStorageService):
    """In-memory stand-in for AzureBlobStorageService during Flask route tests."""

    def __init__(self) -> None:
        super().__init__(
            connection_string="UseDevelopmentStorage=true",
            upload_container="uploads",
            output_container="translated",
            blob_service_client=MagicMock(),
        )
        self.uploads: dict[str, bytes] = {}
        self.translated: dict[str, bytes] = {}

    def upload_original(self, blob_name: str, data: bytes) -> str:
        self.uploads[blob_name] = data
        return blob_name

    def upload_translated(self, blob_name: str, data: bytes) -> str:
        self.translated[blob_name] = data
        return blob_name

    def download_translated(self, blob_name: str) -> bytes:
        if blob_name not in self.translated:
            raise FileNotFoundError(blob_name)
        return self.translated[blob_name]


@pytest.fixture
def storage_stub() -> InMemoryBlobStorage:
    return InMemoryBlobStorage()


@pytest.fixture
def client(storage_stub: InMemoryBlobStorage, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AZURE_TRANSLATOR_KEY", "test-key")
    monkeypatch.setenv("AZURE_TRANSLATOR_ENDPOINT", "https://api.cognitive.microsofttranslator.com")
    monkeypatch.setenv("AZURE_TRANSLATOR_REGION", "eastus")
    monkeypatch.setenv("AZURE_STORAGE_CONNECTION_STRING", "UseDevelopmentStorage=true")
    app = create_app(storage_service=storage_stub)
    app.config["TESTING"] = True
    with app.test_client() as test_client:
        yield test_client


def test_parse_and_build_srt_preserves_timestamps_and_bom():
    srt_with_bom = "\ufeff" + SAMPLE_SRT.replace("\n", "\r\n")
    cues = parse_srt(srt_with_bom)

    assert len(cues) == 2
    assert cues[0].index == "1"
    assert cues[0].timestamp == "00:00:01,000 --> 00:00:03,500"
    assert cues[0].lines == ["Hello, welcome to Azure!"]
    assert cues[1].lines == ["Cloud computing makes", "scaling effortless."]

    rebuilt = build_srt(cues)
    assert rebuilt == SAMPLE_SRT


def test_parse_srt_rejects_invalid_content():
    with pytest.raises(SRTValidationError):
        parse_srt("")

    with pytest.raises(SRTValidationError):
        parse_srt("This is just plain text without SRT timestamps.")


def test_translate_srt_requires_key(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("AZURE_TRANSLATOR_KEY", raising=False)
    with pytest.raises(TranslatorConfigError):
        translate_srt(SAMPLE_SRT, target_language="hi")


def test_translate_srt_calls_azure_and_preserves_structure(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AZURE_TRANSLATOR_KEY", "secret-key")
    monkeypatch.setenv("AZURE_TRANSLATOR_ENDPOINT", "https://api.cognitive.microsofttranslator.com")
    monkeypatch.setenv("AZURE_TRANSLATOR_REGION", "centralindia")

    captured: dict = {}

    def fake_post(url, params=None, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["params"] = params
        captured["headers"] = headers
        captured["json"] = json
        captured["timeout"] = timeout

        mock_resp = MagicMock()
        mock_resp.raise_for_status.return_value = None
        mock_resp.json.return_value = [
            {"translations": [{"text": "नमस्ते, Azure में आपका स्वागत है!"}]},
            {"translations": [{"text": "क्लाउड कंप्यूटिंग\nस्केलिंग को आसान बनाती है।"}]},
        ]
        return mock_resp

    monkeypatch.setattr("services.translator.requests.post", fake_post)

    output, cue_count = translate_srt(SAMPLE_SRT, target_language="hi", source_language="en")

    assert cue_count == 2
    assert captured["url"] == "https://api.cognitive.microsofttranslator.com/translate"
    assert captured["params"] == {"api-version": "3.0", "to": "hi", "from": "en"}
    assert captured["headers"]["Ocp-Apim-Subscription-Key"] == "secret-key"
    assert captured["headers"]["Ocp-Apim-Subscription-Region"] == "centralindia"
    assert "00:00:01,000 --> 00:00:03,500" in output
    assert "00:00:04,000 --> 00:00:07,250" in output
    assert "नमस्ते, Azure में आपका स्वागत है!" in output


def test_health_endpoint(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["status"] == "ok"
    assert data["translator_configured"] is True
    assert data["storage_configured"] is True


def test_index_renders_upload_form(client):
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "Subtitle Translator" in html
    assert 'name="file"' in html
    assert 'name="target_language"' in html


def test_translate_rejects_missing_or_non_srt_file(client):
    resp_missing = client.post(
        "/translate",
        data={"target_language": "hi"},
        headers={"Accept": "application/json"},
    )
    assert resp_missing.status_code == 400

    resp_txt = client.post(
        "/translate",
        data={
            "target_language": "hi",
            "file": (io.BytesIO(b"hello"), "notes.txt"),
        },
        content_type="multipart/form-data",
        headers={"Accept": "application/json"},
    )
    assert resp_txt.status_code == 400
    assert "Only .srt" in resp_txt.get_json()["error"]


def test_translate_rejects_malformed_srt(client):
    resp = client.post(
        "/translate",
        data={
            "target_language": "hi",
            "file": (io.BytesIO(b"Not valid SRT content"), "bad.srt"),
        },
        content_type="multipart/form-data",
        headers={"Accept": "application/json"},
    )
    assert resp.status_code == 400
    assert "Invalid SRT format" in resp.get_json()["error"]


def test_full_translate_and_download_flow(client, storage_stub: InMemoryBlobStorage, monkeypatch):
    def fake_post(url, params=None, headers=None, json=None, timeout=None):
        mock_resp = MagicMock()
        mock_resp.raise_for_status.return_value = None
        mock_resp.json.return_value = [
            {"translations": [{"text": "Hola, bienvenido a Azure!"}]},
            {"translations": [{"text": "La computación en la nube\nhace el escalado sencillo."}]},
        ]
        return mock_resp

    monkeypatch.setattr("services.translator.requests.post", fake_post)

    resp = client.post(
        "/translate",
        data={
            "source_language": "en",
            "target_language": "es",
            "file": (io.BytesIO(SAMPLE_SRT.encode("utf-8")), "demo.srt"),
        },
        content_type="multipart/form-data",
        headers={"Accept": "application/json"},
    )

    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["cue_count"] == 2
    assert payload["original_blob"] in storage_stub.uploads
    assert payload["translated_blob"] in storage_stub.translated

    dl_resp = client.get(payload["download_url"])
    assert dl_resp.status_code == 200
    assert "attachment;" in dl_resp.headers["Content-Disposition"]
    downloaded_text = dl_resp.get_data(as_text=True)
    assert "00:00:01,000 --> 00:00:03,500" in downloaded_text
    assert "Hola, bienvenido a Azure!" in downloaded_text


def test_download_missing_and_invalid_filename(client):
    assert client.get("/download/nonexistent.srt").status_code == 404
    assert client.get("/download/invalid.txt").status_code == 400


def test_blob_storage_service_operations():
    from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError

    mock_blob_client = MagicMock()
    mock_blob_client.download_blob.return_value.readall.return_value = b"1\n00:00:01,000 --> 00:00:02,000\nHi\n"

    mock_service_client = MagicMock()
    mock_service_client.create_container.side_effect = [ResourceExistsError("exists"), None]
    mock_service_client.get_blob_client.return_value = mock_blob_client

    service = AzureBlobStorageService(
        connection_string="UseDevelopmentStorage=true",
        upload_container="uploads",
        output_container="translated",
        blob_service_client=mock_service_client,
    )

    assert service.upload_original("orig.srt", b"abc") == "orig.srt"
    assert service.upload_translated("out.srt", b"xyz") == "out.srt"
    assert b"Hi" in service.download_translated("out.srt")
    assert mock_blob_client.upload_blob.call_count == 2

    mock_blob_client.download_blob.side_effect = ResourceNotFoundError("missing")
    with pytest.raises(FileNotFoundError):
        service.download_translated("missing.srt")


def test_translate_returns_503_when_azure_not_configured(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("AZURE_TRANSLATOR_KEY", raising=False)
    monkeypatch.delenv("AZURE_STORAGE_CONNECTION_STRING", raising=False)
    unconfigured_app = create_app()
    unconfigured_app.config["TESTING"] = True
    with unconfigured_app.test_client() as test_client:
        health = test_client.get("/health").get_json()
        assert health == {
            "status": "ok",
            "translator_configured": False,
            "storage_configured": False,
        }

        resp = test_client.post(
            "/translate",
            data={
                "target_language": "hi",
                "file": (io.BytesIO(SAMPLE_SRT.encode("utf-8")), "demo.srt"),
            },
            content_type="multipart/form-data",
            headers={"Accept": "application/json"},
        )
        assert resp.status_code == 503
        assert "AZURE_STORAGE_CONNECTION_STRING" in resp.get_json()["error"]


def test_blob_storage_rejects_invalid_connection_string():
    from services.storage import StorageConfigError

    service = AzureBlobStorageService(connection_string="not-a-valid-connection-string")
    with pytest.raises(StorageConfigError, match="AZURE_STORAGE_CONNECTION_STRING is invalid"):
        service.upload_original("orig.srt", b"abc")

