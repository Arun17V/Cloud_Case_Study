"""SRT parsing, validation, and Azure AI Translator integration."""

from __future__ import annotations

from dataclasses import dataclass
import os
import re
from typing import Iterable

import requests

DEFAULT_TRANSLATOR_ENDPOINT = "https://api.cognitive.microsofttranslator.com"
MAX_BATCH_ITEMS = 50
MAX_BATCH_CHARS = 10_000

TIMESTAMP_RE = re.compile(
    r"^\d{2}:\d{2}:\d{2}[,\.]\d{3}\s*-->\s*\d{2}:\d{2}:\d{2}[,\.]\d{3}(?:\s+.*)?$"
)

SUPPORTED_LANGUAGES: tuple[tuple[str, str], ...] = (
    ("en", "English"),
    ("hi", "Hindi"),
    ("es", "Spanish"),
    ("fr", "French"),
    ("de", "German"),
    ("ja", "Japanese"),
    ("ko", "Korean"),
    ("pt", "Portuguese"),
    ("ar", "Arabic"),
    ("zh-Hans", "Chinese (Simplified)"),
    ("ta", "Tamil"),
    ("te", "Telugu"),
    ("it", "Italian"),
    ("ru", "Russian"),
)

SUPPORTED_LANGUAGE_CODES: frozenset[str] = frozenset(code for code, _ in SUPPORTED_LANGUAGES)


class SRTValidationError(ValueError):
    """Raised when uploaded subtitle content is not a valid SRT file."""


class TranslatorConfigError(RuntimeError):
    """Raised when required Azure Translator configuration is missing."""


class TranslationServiceError(RuntimeError):
    """Raised when Azure AI Translator fails to translate subtitle text."""


@dataclass(frozen=True)
class SRTCue:
    """Single SRT subtitle cue preserving original index and timestamp."""

    index: str
    timestamp: str
    lines: list[str]


def is_translator_configured() -> bool:
    """Return True when the Azure Translator subscription key is configured."""
    return bool(os.environ.get("AZURE_TRANSLATOR_KEY", "").strip())


def parse_srt(srt_content: str) -> list[SRTCue]:
    """Parse SRT text into validated cue objects without altering timestamps."""
    if not srt_content or not srt_content.strip():
        raise SRTValidationError("The uploaded SRT file is empty.")

    normalized = srt_content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    raw_blocks = re.split(r"\n[ \t]*\n+", normalized)

    cues: list[SRTCue] = []
    for block_num, raw_block in enumerate(raw_blocks, start=1):
        lines = [line.rstrip() for line in raw_block.split("\n")]
        while lines and not lines[0].strip():
            lines.pop(0)
        if not lines:
            continue

        if len(lines) >= 2 and lines[0].strip().isdigit() and TIMESTAMP_RE.match(lines[1].strip()):
            index = lines[0].strip()
            timestamp = lines[1].strip()
            text_lines = lines[2:]
        elif TIMESTAMP_RE.match(lines[0].strip()):
            index = str(block_num)
            timestamp = lines[0].strip()
            text_lines = lines[1:]
        else:
            raise SRTValidationError(
                f"Invalid SRT format near block {block_num}: missing valid cue timestamp."
            )

        cues.append(SRTCue(index=index, timestamp=timestamp, lines=text_lines))

    if not cues:
        raise SRTValidationError("No subtitle cues were found in the uploaded SRT file.")

    return cues


def build_srt(cues: Iterable[SRTCue]) -> str:
    """Serialize SRTCue objects back into standard SRT format."""
    blocks: list[str] = []
    for cue in cues:
        cue_lines = [cue.index, cue.timestamp, *cue.lines]
        blocks.append("\n".join(cue_lines))
    return "\n\n".join(blocks) + "\n"


def _chunk_texts(texts: list[str]) -> list[list[str]]:
    """Split text items into batches respecting Azure Translator request limits."""
    batches: list[list[str]] = []
    current_batch: list[str] = []
    current_chars = 0

    for text in texts:
        text_len = len(text)
        exceeds_count = len(current_batch) >= MAX_BATCH_ITEMS
        exceeds_chars = current_batch and (current_chars + text_len > MAX_BATCH_CHARS)
        if exceeds_count or exceeds_chars:
            batches.append(current_batch)
            current_batch = []
            current_chars = 0

        current_batch.append(text)
        current_chars += text_len

    if current_batch:
        batches.append(current_batch)

    return batches


def translate_batch(
    texts: list[str],
    target_language: str,
    source_language: str | None = None,
) -> list[str]:
    """Translate a list of strings using the Azure AI Translator REST API v3.0."""
    if not texts:
        return []

    api_key = os.environ.get("AZURE_TRANSLATOR_KEY", "").strip()
    if not api_key:
        raise TranslatorConfigError(
            "Azure Translator is not configured. Set AZURE_TRANSLATOR_KEY in your environment."
        )

    endpoint = os.environ.get("AZURE_TRANSLATOR_ENDPOINT", DEFAULT_TRANSLATOR_ENDPOINT).strip()
    if not endpoint:
        endpoint = DEFAULT_TRANSLATOR_ENDPOINT

    region = os.environ.get("AZURE_TRANSLATOR_REGION", "").strip()

    url = f"{endpoint.rstrip('/')}/translate"
    params: dict[str, str] = {"api-version": "3.0", "to": target_language}
    if source_language and source_language != "auto":
        params["from"] = source_language

    headers: dict[str, str] = {
        "Ocp-Apim-Subscription-Key": api_key,
        "Content-Type": "application/json",
    }
    if region:
        headers["Ocp-Apim-Subscription-Region"] = region

    translated_all: list[str] = []
    for batch in _chunk_texts(texts):
        body = [{"text": item} for item in batch]
        try:
            response = requests.post(
                url,
                params=params,
                headers=headers,
                json=body,
                timeout=30,
            )
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            raise TranslationServiceError(
                f"Azure Translator API request failed: {exc.__class__.__name__}"
            ) from exc
        except ValueError as exc:
            raise TranslationServiceError("Azure Translator returned invalid JSON.") from exc

        if not isinstance(payload, list) or len(payload) != len(batch):
            raise TranslationServiceError("Unexpected response format from Azure Translator.")

        for item in payload:
            translations = item.get("translations") if isinstance(item, dict) else None
            if not translations or not isinstance(translations, list):
                raise TranslationServiceError("Missing translation result in Azure Translator response.")
            translated_all.append(str(translations[0].get("text", "")))

    return translated_all


def translate_text(
    text: str,
    target_language: str,
    source_language: str | None = None,
) -> str:
    """Translate a single string via Azure AI Translator."""
    if not text.strip():
        return text
    return translate_batch([text], target_language, source_language)[0]


def translate_srt(
    srt_content: str,
    target_language: str,
    source_language: str | None = None,
) -> tuple[str, int]:
    """Parse an SRT file, translate cue text via Azure, and preserve timestamps."""
    if target_language not in SUPPORTED_LANGUAGE_CODES:
        raise SRTValidationError(f"Unsupported target language: '{target_language}'.")
    if source_language and source_language != "auto" and source_language not in SUPPORTED_LANGUAGE_CODES:
        raise SRTValidationError(f"Unsupported source language: '{source_language}'.")

    cues = parse_srt(srt_content)

    non_empty_indices: list[int] = []
    texts_to_translate: list[str] = []
    for idx, cue in enumerate(cues):
        joined = "\n".join(cue.lines)
        if joined.strip():
            non_empty_indices.append(idx)
            texts_to_translate.append(joined)

    translated_texts = translate_batch(
        texts_to_translate,
        target_language=target_language,
        source_language=source_language,
    )

    translated_map = dict(zip(non_empty_indices, translated_texts))
    translated_cues: list[SRTCue] = []
    for idx, cue in enumerate(cues):
        if idx in translated_map:
            new_lines = translated_map[idx].split("\n")
        else:
            new_lines = list(cue.lines)
        translated_cues.append(
            SRTCue(index=cue.index, timestamp=cue.timestamp, lines=new_lines)
        )

    return build_srt(translated_cues), len(translated_cues)
