#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

CONFIG="${CONFIG:-personal}"
PROJECT_ID="${PROJECT_ID:-hennegram}"
REGION="${REGION:-us-central1}"
SERVICE_NAME="${SERVICE_NAME:-hennegram}"
SA_NAME="${SA_NAME:-hennegram-runner}"
SECRET_NAME="${SECRET_NAME:-DATABASE_URL}"
DB_PROJECT="${DB_PROJECT:-ljhenne-db}"
DB_INSTANCE="${DB_INSTANCE:-ljhenne-shared-pg}"
DB_REGION="${DB_REGION:-$REGION}"
DB_NAME="${DB_NAME:-hennegram}"
DB_USER="${DB_USER:-hennegram_app}"
ROTATE_DB_PASS="${ROTATE_DB_PASS:-0}"

SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
CONNECTION_NAME="${DB_PROJECT}:${DB_REGION}:${DB_INSTANCE}"

APIS=(
  run.googleapis.com
  cloudbuild.googleapis.com
  artifactregistry.googleapis.com
  secretmanager.googleapis.com
  iam.googleapis.com
  sqladmin.googleapis.com
)

DRY_RUN=false

usage() {
  cat <<EOF
Usage: $(basename "$0") [--dry-run] [-h|--help]

Idempotently provision Hennegram's database, IAM, Secret Manager entry, and
Cloud Run service against the shared Cloud SQL PostgreSQL instance.

Options:
  --dry-run   Print gcloud commands without querying or mutating GCP
  -h, --help  Show this help message

Environment overrides:
  CONFIG          gcloud configuration name (default: $CONFIG)
  PROJECT_ID      Hennegram GCP project (default: $PROJECT_ID)
  REGION          Cloud Run region (default: $REGION)
  SERVICE_NAME    Cloud Run service name (default: $SERVICE_NAME)
  SA_NAME         Runtime service account name (default: $SA_NAME)
  SECRET_NAME     Secret Manager secret name (default: $SECRET_NAME)
  DB_PROJECT      Shared Cloud SQL project (default: $DB_PROJECT)
  DB_INSTANCE     Shared Cloud SQL instance (default: $DB_INSTANCE)
  DB_REGION       Shared Cloud SQL region (default: $DB_REGION)
  DB_NAME         Logical database name (default: $DB_NAME)
  DB_USER         Database user name (default: $DB_USER)
  ROTATE_DB_PASS  Set to 1 to rotate DB_USER password and Secret Manager version (default: $ROTATE_DB_PASS)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)
      DRY_RUN=true
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Error: unknown argument: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

run() {
  if [[ "$DRY_RUN" == "true" ]]; then
    printf '[dry-run]'
    printf ' %q' "$@"
    printf '\n'
  else
    "$@"
  fi
}

gcloud_query() {
  gcloud --configuration="$CONFIG" "$@"
}

if [[ "$DRY_RUN" == "false" ]]; then
  if ! command -v gcloud >/dev/null 2>&1; then
    echo "Error: gcloud CLI is not installed." >&2
    exit 1
  fi
  if ! command -v openssl >/dev/null 2>&1; then
    echo "Error: openssl is not installed." >&2
    exit 1
  fi
  if ! gcloud config configurations describe "$CONFIG" >/dev/null 2>&1; then
    echo "Error: gcloud configuration '$CONFIG' not found." >&2
    exit 1
  fi
fi

# 1. Enable required APIs on Hennegram project
missing_apis=()
if [[ "$DRY_RUN" == "true" ]]; then
  missing_apis=("${APIS[@]}")
else
  enabled_apis="$(gcloud_query services list --enabled \
    --project="$PROJECT_ID" \
    --format='value(config.name)' 2>/dev/null || true)"
  for api in "${APIS[@]}"; do
    if ! printf '%s\n' "$enabled_apis" | grep -qx "$api"; then
      missing_apis+=("$api")
    fi
  done
fi

if [[ ${#missing_apis[@]} -gt 0 ]]; then
  echo "Enabling APIs on '$PROJECT_ID': ${missing_apis[*]}..."
  run gcloud --configuration="$CONFIG" services enable "${missing_apis[@]}" \
    --project="$PROJECT_ID"
else
  echo "Required APIs already enabled on '$PROJECT_ID'; skipping."
fi

# 2. Ensure logical database exists on shared Cloud SQL instance
if [[ "$DRY_RUN" == "true" ]] || ! gcloud_query sql databases describe "$DB_NAME" \
  --instance="$DB_INSTANCE" \
  --project="$DB_PROJECT" >/dev/null 2>&1; then
  echo "Creating database '$DB_NAME' on '$DB_PROJECT/$DB_INSTANCE'..."
  run gcloud --configuration="$CONFIG" sql databases create "$DB_NAME" \
    --instance="$DB_INSTANCE" \
    --project="$DB_PROJECT"
else
  echo "Database '$DB_NAME' already exists on '$DB_PROJECT/$DB_INSTANCE'; skipping."
fi

# 3. Ensure Secret Manager secret exists
if [[ "$DRY_RUN" == "true" ]] || ! gcloud_query secrets describe "$SECRET_NAME" \
  --project="$PROJECT_ID" >/dev/null 2>&1; then
  echo "Creating Secret Manager secret '$SECRET_NAME' in '$PROJECT_ID'..."
  run gcloud --configuration="$CONFIG" secrets create "$SECRET_NAME" \
    --project="$PROJECT_ID" \
    --replication-policy=automatic
else
  echo "Secret '$SECRET_NAME' already exists in '$PROJECT_ID'; skipping."
fi

# 4. Ensure DB user exists and write DATABASE_URL to Secret Manager when needed
secret_has_version=false
if [[ "$DRY_RUN" == "false" ]]; then
  if [[ -n "$(gcloud_query secrets versions list "$SECRET_NAME" \
    --project="$PROJECT_ID" \
    --filter='state=ENABLED' \
    --limit=1 \
    --format='value(name)' 2>/dev/null || true)" ]]; then
    secret_has_version=true
  fi
fi

user_exists=""
if [[ "$DRY_RUN" == "false" ]]; then
  user_exists="$(gcloud_query sql users list \
    --instance="$DB_INSTANCE" \
    --project="$DB_PROJECT" \
    --filter="name=$DB_USER" \
    --format='value(name)' 2>/dev/null || true)"
fi

write_secret=false
db_password=""

if [[ "$DRY_RUN" == "true" ]]; then
  if [[ "$ROTATE_DB_PASS" == "1" ]]; then
    echo "Rotating password for '$DB_USER' on '$DB_PROJECT/$DB_INSTANCE'..."
    printf '[dry-run] db_password="$(openssl rand -hex 24)"\n'
    run gcloud --configuration="$CONFIG" sql users set-password "$DB_USER" \
      --instance="$DB_INSTANCE" \
      --project="$DB_PROJECT" \
      --password='<generated-password>'
  else
    echo "Ensuring user '$DB_USER' exists on '$DB_PROJECT/$DB_INSTANCE'..."
    printf '[dry-run] db_password="$(openssl rand -hex 24)"\n'
    run gcloud --configuration="$CONFIG" sql users create "$DB_USER" \
      --instance="$DB_INSTANCE" \
      --project="$DB_PROJECT" \
      --password='<generated-password>'
  fi
  echo "Writing DATABASE_URL to Secret Manager secret '$SECRET_NAME'..."
  printf '[dry-run] printf %q %q | gcloud --configuration=%q secrets versions add %q --project=%q --data-file=-\n' \
    '%s' \
    "postgresql+psycopg://${DB_USER}:<generated-password>@/${DB_NAME}?host=/cloudsql/${CONNECTION_NAME}" \
    "$CONFIG" \
    "$SECRET_NAME" \
    "$PROJECT_ID"
elif [[ -z "$user_exists" ]]; then
  echo "Creating user '$DB_USER' on '$DB_PROJECT/$DB_INSTANCE'..."
  db_password="$(openssl rand -hex 24)"
  gcloud_query sql users create "$DB_USER" \
    --instance="$DB_INSTANCE" \
    --project="$DB_PROJECT" \
    --password="$db_password"
  write_secret=true
elif [[ "$ROTATE_DB_PASS" == "1" ]]; then
  echo "Rotating password for '$DB_USER' on '$DB_PROJECT/$DB_INSTANCE'..."
  db_password="$(openssl rand -hex 24)"
  gcloud_query sql users set-password "$DB_USER" \
    --instance="$DB_INSTANCE" \
    --project="$DB_PROJECT" \
    --password="$db_password"
  write_secret=true
elif [[ "$secret_has_version" == "false" ]]; then
  echo "User '$DB_USER' already exists, but secret '$SECRET_NAME' has no enabled version."
  read -rsp "Enter existing password for '$DB_USER' (hidden; or re-run with ROTATE_DB_PASS=1): " db_password
  echo
  if [[ -z "$db_password" ]]; then
    echo "Error: password cannot be empty." >&2
    exit 1
  fi
  if [[ "$db_password" == *%* ]]; then
    echo "Error: password must not contain '%'." >&2
    exit 1
  fi
  write_secret=true
else
  echo "User '$DB_USER' and secret '$SECRET_NAME' already exist; skipping password update."
fi

if [[ "$write_secret" == "true" ]]; then
  echo "Adding new version to Secret Manager secret '$SECRET_NAME'..."
  database_url="postgresql+psycopg://${DB_USER}:${db_password}@/${DB_NAME}?host=/cloudsql/${CONNECTION_NAME}"
  printf '%s' "$database_url" | gcloud_query secrets versions add "$SECRET_NAME" \
    --project="$PROJECT_ID" \
    --data-file=-
  unset db_password database_url
fi

# 5. Create runtime service account
if [[ "$DRY_RUN" == "true" ]] || ! gcloud_query iam service-accounts describe "$SA_EMAIL" \
  --project="$PROJECT_ID" >/dev/null 2>&1; then
  echo "Creating service account '$SA_EMAIL'..."
  run gcloud --configuration="$CONFIG" iam service-accounts create "$SA_NAME" \
    --project="$PROJECT_ID" \
    --display-name="Hennegram Cloud Run runtime"
else
  echo "Service account '$SA_EMAIL' already exists; skipping."
fi

# 6. Grant cross-project Cloud SQL Client role on DB_PROJECT
echo "Granting roles/cloudsql.client to '$SA_EMAIL' on '$DB_PROJECT'..."
run gcloud --configuration="$CONFIG" projects add-iam-policy-binding "$DB_PROJECT" \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/cloudsql.client" \
  --condition=None \
  --quiet

# 7. Grant Secret Manager Secret Accessor role on DATABASE_URL secret
echo "Granting roles/secretmanager.secretAccessor on '$SECRET_NAME' to '$SA_EMAIL'..."
run gcloud --configuration="$CONFIG" secrets add-iam-policy-binding "$SECRET_NAME" \
  --project="$PROJECT_ID" \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/secretmanager.secretAccessor" \
  --condition=None \
  --quiet

# 8. Deploy to Cloud Run from repo root
echo "Deploying '$SERVICE_NAME' to Cloud Run ($PROJECT_ID / $REGION)..."
run gcloud --configuration="$CONFIG" run deploy "$SERVICE_NAME" \
  --project="$PROJECT_ID" \
  --region="$REGION" \
  --source="$REPO_ROOT" \
  --service-account="$SA_EMAIL" \
  --add-cloudsql-instances="$CONNECTION_NAME" \
  --set-secrets="DATABASE_URL=${SECRET_NAME}:latest" \
  --min-instances=0 \
  --max-instances=1 \
  --memory=512Mi \
  --allow-unauthenticated
