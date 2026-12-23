#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  cat <<EOF
Usage: $(basename "$0") [-h|--help]

Provision Hennegram's database, IAM, Secret Manager entry, and Cloud Run service.
Defaults live in scripts/deploy.env.default (override via env or scripts/deploy.env).
Set ROTATE_DB_PASS=1 to rotate DB_USER's password and Secret Manager version.
EOF
  exit 0
elif [[ $# -gt 0 ]]; then
  echo "Error: unknown argument: $1 (try --help)" >&2
  exit 1
fi

# shellcheck source=scripts/deploy.env.default
source "$SCRIPT_DIR/deploy.env.default"
[[ -f "$SCRIPT_DIR/deploy.env" ]] && source "$SCRIPT_DIR/deploy.env"

: "${DB_REGION:=$REGION}"
SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
CONNECTION_NAME="${DB_PROJECT}:${DB_REGION}:${DB_INSTANCE}"
export CLOUDSDK_ACTIVE_CONFIG_NAME="$CONFIG"

gcloud services enable --project="$PROJECT_ID" \
  run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  secretmanager.googleapis.com iam.googleapis.com sqladmin.googleapis.com

gcloud sql databases describe "$DB_NAME" --instance="$DB_INSTANCE" --project="$DB_PROJECT" >/dev/null 2>&1 \
  || gcloud sql databases create "$DB_NAME" --instance="$DB_INSTANCE" --project="$DB_PROJECT"

gcloud secrets describe "$SECRET_NAME" --project="$PROJECT_ID" >/dev/null 2>&1 \
  || gcloud secrets create "$SECRET_NAME" --project="$PROJECT_ID" --replication-policy=automatic

user_exists="$(gcloud sql users list --instance="$DB_INSTANCE" --project="$DB_PROJECT" --filter="name=$DB_USER" --format='value(name)')"
secret_ver="$(gcloud secrets versions list "$SECRET_NAME" --project="$PROJECT_ID" --filter='state=ENABLED' --limit=1 --format='value(name)')"

db_pass=""
if [[ -z "$user_exists" ]]; then
  db_pass="$(openssl rand -hex 24)"
  gcloud sql users create "$DB_USER" --instance="$DB_INSTANCE" --project="$DB_PROJECT" --password="$db_pass"
elif [[ "$ROTATE_DB_PASS" == "1" ]]; then
  db_pass="$(openssl rand -hex 24)"
  gcloud sql users set-password "$DB_USER" --instance="$DB_INSTANCE" --project="$DB_PROJECT" --password="$db_pass"
elif [[ -z "$secret_ver" ]]; then
  read -rsp "Existing password for $DB_USER (hidden; or re-run with ROTATE_DB_PASS=1): " db_pass
  echo
  [[ -n "$db_pass" ]] || { echo "Error: password must be non-empty." >&2; exit 1; }
fi

if [[ -n "$db_pass" ]]; then
  encoded_pass="$(printf '%s' "$db_pass" | python3 -c "import sys, urllib.parse; sys.stdout.write(urllib.parse.quote(sys.stdin.read(), safe=''))")"
  printf '%s' "postgresql+psycopg://${DB_USER}:${encoded_pass}@/${DB_NAME}?host=/cloudsql/${CONNECTION_NAME}" \
    | gcloud secrets versions add "$SECRET_NAME" --project="$PROJECT_ID" --data-file=-
  unset db_pass encoded_pass
fi

gcloud iam service-accounts describe "$SA_EMAIL" --project="$PROJECT_ID" >/dev/null 2>&1 \
  || gcloud iam service-accounts create "$SA_NAME" --project="$PROJECT_ID" --display-name="Hennegram Cloud Run runtime"

gcloud projects add-iam-policy-binding "$DB_PROJECT" \
  --member="serviceAccount:${SA_EMAIL}" --role="roles/cloudsql.client" --condition=None --quiet
gcloud secrets add-iam-policy-binding "$SECRET_NAME" --project="$PROJECT_ID" \
  --member="serviceAccount:${SA_EMAIL}" --role="roles/secretmanager.secretAccessor" --condition=None --quiet

gcloud run deploy "$SERVICE_NAME" \
  --project="$PROJECT_ID" --region="$REGION" --source="$REPO_ROOT" \
  --service-account="$SA_EMAIL" --add-cloudsql-instances="$CONNECTION_NAME" \
  --set-secrets="DATABASE_URL=${SECRET_NAME}:latest" \
  --min-instances=0 --max-instances=1 --memory=512Mi --allow-unauthenticated
