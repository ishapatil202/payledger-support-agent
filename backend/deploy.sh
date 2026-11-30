#!/usr/bin/env bash
# Deploy the backend to Google Cloud Run.
# Secrets (API keys, database URL) are read from backend/.env and stored in Secret Manager;
# Cloud Run reads them from there, so they never appear in commands or service settings.
#   ./deploy.sh
set -euo pipefail
cd "$(dirname "$0")"

REGION=us-west1
SERVICE=payledger-backend
FRONTEND_URL="${FRONTEND_URL:-https://payledger-support.vercel.app}"
get() { grep "^$1=" .env | head -1 | cut -d= -f2-; }

echo "1/3 Enabling Secret Manager..."
gcloud services enable secretmanager.googleapis.com --quiet
PROJECT_ID=$(gcloud config get-value project 2>/dev/null)
PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')
RUNTIME_ACCOUNT="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"

echo "2/3 Storing secrets..."
for pair in OPENAI_API_KEY:openai-api-key GROQ_API_KEY:groq-api-key GEMINI_API_KEY:gemini-api-key DATABASE_URL:database-url; do
  var="${pair%%:*}"; name="${pair##*:}"; value="$(get "$var")"
  if [ -z "$value" ]; then echo "   $var is empty in .env, stopping."; exit 1; fi
  if gcloud secrets describe "$name" >/dev/null 2>&1; then
    current="$(gcloud secrets versions access latest --secret="$name" 2>/dev/null || true)"
    if [ "$current" != "$value" ]; then
      printf '%s' "$value" | gcloud secrets versions add "$name" --data-file=- >/dev/null
      echo "   updated $name"
    else
      echo "   $name unchanged"
    fi
  else
    printf '%s' "$value" | gcloud secrets create "$name" --data-file=- --replication-policy=automatic >/dev/null
    echo "   created $name"
  fi
  gcloud secrets add-iam-policy-binding "$name" --member="serviceAccount:${RUNTIME_ACCOUNT}" \
    --role=roles/secretmanager.secretAccessor >/dev/null
done

echo "3/3 Deploying to Cloud Run..."
gcloud run deploy "$SERVICE" --source . --region "$REGION" --allow-unauthenticated \
  --set-secrets "OPENAI_API_KEY=openai-api-key:latest,GROQ_API_KEY=groq-api-key:latest,GEMINI_API_KEY=gemini-api-key:latest,DATABASE_URL=database-url:latest" \
  --update-env-vars "^@^ALLOWED_ORIGINS=http://localhost:3000,${FRONTEND_URL}@PRIMARY_PROVIDER=$(get PRIMARY_PROVIDER)@OPENAI_MODEL=$(get OPENAI_MODEL)@CHAT_MODEL=$(get CHAT_MODEL)@EMBEDDING_MODEL=$(get EMBEDDING_MODEL)@BACKUP_MODEL=$(get BACKUP_MODEL)"
