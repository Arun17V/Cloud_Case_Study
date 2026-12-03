# Subtitle Translator — Azure Cloud Computing Project

A cloud-native Python Flask web application for translating SubRip (`.srt`) subtitle files while preserving cue numbering and timestamps, built on Azure cloud services with automated GitHub Actions CI/CD.

## Architecture

| Component | Azure / Cloud Service | Purpose |
| :--- | :--- | :--- |
| Web Backend | **Azure App Service** (Python 3.12 + Flask + Gunicorn) | Managed PaaS hosting, file validation, routing |
| Subtitle Translation | **Azure AI Translator** (REST API v3.0) | Batched neural machine translation of subtitle cues |
| Object Storage | **Azure Blob Storage** (`uploads` & `translated`) | Persists original and translated `.srt` files |
| Secret Management | **Azure Key Vault** | Stores Translator API keys out of source code |
| Observability | **Azure Monitor / Application Insights** | Application logs, failed requests, latency |
| Automation | **GitHub Actions** | Runs `pytest` and deploys to App Service on `main` |

## Project Structure

```text
.
├── app.py                     # Flask application & HTTP routes
├── requirements.txt           # Pinned Python dependencies
├── .env.example               # Environment variable template (copy to .env)
├── .gitignore
├── services/
│   ├── translator.py          # SRT parser/builder + Azure AI Translator client
│   └── storage.py             # Azure Blob Storage upload/download wrapper
├── templates/
│   └── index.html             # Accessible Bootstrap 5 upload & download UI
├── static/
│   └── style.css              # Custom styling & validation states
├── tests/
│   └── test_app.py            # Pytest suite with mocked Azure APIs
└── .github/
    └── workflows/
        └── deploy.yml         # CI/CD pipeline (test -> deploy to Azure)
```

## Local Setup

1. Activate the virtual environment and install dependencies:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and fill in your Azure Translator & Storage values:
   ```bash
   cp .env.example .env
   ```
3. Run the automated test suite:
   ```bash
   pytest
   ```
4. Start the local Flask development server:
   ```bash
   python3 app.py
   ```
   Open <http://127.0.0.1:5000>.

## Routes

- `GET /` — Upload UI with source/target language selectors and Azure status indicators
- `POST /translate` — Validates `.srt`, uploads original to `uploads`, translates via Azure AI Translator, stores result in `translated`
- `GET /download/<filename>` — Streams translated `.srt` file from Azure Blob Storage
- `GET /health` — Health check reporting service configuration status

## Azure Deployment & CI/CD

1. Create Resource Group `rg-subtitle-translator` and provision **Azure AI Translator**, **Storage Account** (`uploads` and `translated` containers), **Key Vault**, and **App Service** (Python 3.12 on Linux).
2. Configure the App Service startup command if needed:
   ```bash
   gunicorn --bind=0.0.0.0 --timeout 600 app:app
   ```
3. Set App Service environment variables (`AZURE_TRANSLATOR_KEY`, `AZURE_TRANSLATOR_ENDPOINT`, `AZURE_TRANSLATOR_REGION`, `AZURE_STORAGE_CONNECTION_STRING`, `AZURE_STORAGE_UPLOAD_CONTAINER`, `AZURE_STORAGE_OUTPUT_CONTAINER`).
4. In GitHub repository settings:
   - Add Secret: `AZURE_WEBAPP_PUBLISH_PROFILE`
   - Add Variable: `AZURE_WEBAPP_NAME`
# Cloud_Case_Study
