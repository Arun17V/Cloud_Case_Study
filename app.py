"""Flask application for Azure-backed SRT Subtitle Translator."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import re
import uuid

from dotenv import load_dotenv
from flask import (
    Flask,
    Response,
    jsonify,
    render_template,
    request,
)
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.utils import secure_filename

from services.storage import (
    AzureBlobStorageService,
    StorageConfigError,
    StorageServiceError,
    is_storage_configured,
)
from services.translator import (
    SUPPORTED_LANGUAGES,
    SUPPORTED_LANGUAGE_CODES,
    SRTValidationError,
    TranslationServiceError,
    TranslatorConfigError,
    is_translator_configured,
    parse_srt,
    translate_srt,
)

load_dotenv()

SAFE_BLOB_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+\.srt$")
MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("subtitle_translator")


def _wants_json_response() -> bool:
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return True
    accept = request.accept_mimetypes
    return accept.accept_json and not accept.accept_html


def _render_error(message: str, status_code: int):
    if _wants_json_response():
        return jsonify({"error": message}), status_code
    return (
        render_template(
            "index.html",
            languages=SUPPORTED_LANGUAGES,
            translator_configured=is_translator_configured(),
            storage_configured=is_storage_configured(),
            error_message=message,
        ),
        status_code,
    )


def create_app(storage_service: AzureBlobStorageService | None = None) -> Flask:
    """Create and configure the Flask application instance."""
    app = Flask(__name__)
    app.config["SECRET_KEY"] = os.environ.get("FLASK_SECRET_KEY", "dev-secret-change-in-prod")
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES

    def get_storage() -> AzureBlobStorageService:
        return storage_service or AzureBlobStorageService()

    @app.errorhandler(RequestEntityTooLarge)
    def handle_file_too_large(_err):
        return _render_error("File exceeds the 5 MB upload limit.", 413)

    @app.get("/")
    def index():
        return render_template(
            "index.html",
            languages=SUPPORTED_LANGUAGES,
            translator_configured=is_translator_configured(),
            storage_configured=is_storage_configured(),
        )

    @app.get("/health")
    def health():
        return (
            jsonify(
                {
                    "status": "ok",
                    "translator_configured": is_translator_configured(),
                    "storage_configured": is_storage_configured(),
                }
            ),
            200,
        )

    @app.post("/translate")
    def translate_route():
        uploaded = request.files.get("file")
        if uploaded is None or not uploaded.filename:
            return _render_error("Please select an .srt subtitle file to upload.", 400)

        original_name = secure_filename(uploaded.filename)
        if not original_name.lower().endswith(".srt"):
            return _render_error("Invalid file type. Only .srt subtitle files are supported.", 400)

        source_language = (request.form.get("source_language") or "auto").strip()
        target_language = (request.form.get("target_language") or "").strip()

        if not target_language:
            return _render_error("Please select a target language.", 400)
        if target_language not in SUPPORTED_LANGUAGE_CODES:
            return _render_error(f"Unsupported target language: '{target_language}'.", 400)
        if source_language != "auto" and source_language not in SUPPORTED_LANGUAGE_CODES:
            return _render_error(f"Unsupported source language: '{source_language}'.", 400)

        raw_bytes = uploaded.read()
        if not raw_bytes:
            return _render_error("The uploaded .srt file is empty.", 400)

        try:
            srt_text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            return _render_error(
                "Could not decode file as UTF-8 text. Please upload a valid UTF-8 .srt file.",
                400,
            )

        try:
            # Validate SRT structure before calling cloud storage or Translator API.
            parse_srt(srt_text)
        except SRTValidationError as exc:
            return _render_error(str(exc), 400)

        stem = Path(original_name).stem or "subtitles"
        job_id = uuid.uuid4().hex[:8]
        upload_blob_name = f"{job_id}_{stem}.srt"
        safe_lang_tag = re.sub(r"[^A-Za-z0-9_-]", "", target_language)
        translated_blob_name = f"{job_id}_{stem}_{safe_lang_tag}.srt"

        storage = get_storage()
        try:
            storage.upload_original(upload_blob_name, srt_text.encode("utf-8"))
            translated_srt, cue_count = translate_srt(
                srt_text,
                target_language=target_language,
                source_language=source_language,
            )
            storage.upload_translated(translated_blob_name, translated_srt.encode("utf-8"))
        except (TranslatorConfigError, StorageConfigError) as exc:
            logger.warning("Azure configuration missing: %s", exc)
            return _render_error(str(exc), 503)
        except (TranslationServiceError, StorageServiceError) as exc:
            logger.error("Azure service failure during translation: %s", exc)
            return _render_error(str(exc), 502)

        download_url = f"/download/{translated_blob_name}"
        preview_lines = "\n".join(translated_srt.splitlines()[:18])

        logger.info(
            "Translated %s (%d cues) -> %s (%s)",
            upload_blob_name,
            cue_count,
            translated_blob_name,
            target_language,
        )

        if _wants_json_response():
            return (
                jsonify(
                    {
                        "message": "Subtitle translation completed.",
                        "original_blob": upload_blob_name,
                        "translated_blob": translated_blob_name,
                        "download_url": download_url,
                        "cue_count": cue_count,
                        "source_language": source_language,
                        "target_language": target_language,
                        "preview": preview_lines,
                    }
                ),
                200,
            )

        return render_template(
            "index.html",
            languages=SUPPORTED_LANGUAGES,
            translator_configured=is_translator_configured(),
            storage_configured=is_storage_configured(),
            result={
                "message": "Subtitle translation completed.",
                "original_blob": upload_blob_name,
                "translated_blob": translated_blob_name,
                "download_url": download_url,
                "cue_count": cue_count,
                "source_language": source_language,
                "target_language": target_language,
                "preview": preview_lines,
            },
        )

    @app.get("/download/<filename>")
    def download_route(filename: str):
        if filename != os.path.basename(filename) or not SAFE_BLOB_NAME_RE.match(filename):
            return _render_error("Invalid filename requested.", 400)

        storage = get_storage()
        try:
            content = storage.download_translated(filename)
        except StorageConfigError as exc:
            return _render_error(str(exc), 503)
        except FileNotFoundError:
            return _render_error("Translated subtitle file not found.", 404)
        except StorageServiceError as exc:
            logger.error("Failed to download '%s': %s", filename, exc)
            return _render_error(str(exc), 502)

        return Response(
            content,
            status=200,
            mimetype="application/x-subrip; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
            },
        )

    return app


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=os.environ.get("FLASK_DEBUG", "false").lower() == "true")
