#!/usr/bin/env bash
# Deploy ReliefSwarm to Google Cloud Run (LIVE mode). Run by a human, from the repo root.
#
# Usage:
#   export GCP_PROJECT=my-project GOOGLE_API_KEY=... ORS_API_KEY=... OPERATOR_TOKEN=...
#   ./deploy.sh                  # build with Cloud Build from this folder and deploy
#   ./deploy.sh --print-setup    # print the one-time gcloud setup commands, then exit
#
# Required environment (read from YOUR shell, never from a committed file, never printed):
#   GCP_PROJECT     Google Cloud project ID
#   GOOGLE_API_KEY  Gemini key from AI Studio (free tier; GOOGLE_GENAI_USE_VERTEXAI=FALSE)
#   ORS_API_KEY     openrouteservice key
#   OPERATOR_TOKEN  bearer token for operator approval endpoints (>= 32 chars)
# Optional:
#   REGION=us-central1  SERVICE_NAME=reliefswarm  MAX_INSTANCES=1  GEMINI_MODEL=<model id>
#   CORS_EXTRA_ORIGINS=https://a.example,https://b.example   (added to the service URL)
#   IMAGE=<region>-docker.pkg.dev/<project>/<repo>/reliefswarm:<tag>
#         deploy a pre-built image instead of building from source with Cloud Build
#   STARTER_TIER=true   Google Cloud Starter Tier project: IAM is Google-managed there
#                       (no service-account creation / role grants), so those steps are skipped.
#
# Why `--source .`: one command, no local Docker, and the build runs on Google's builders from the
# same Dockerfile CI verifies; .dockerignore keeps the upload to app/, static/, templates/ and the
# lockfile. Cloud Run's free tier (2 M requests, 180k vCPU-s, 360k GiB-s per month) is protected by
# scale-to-zero (--min-instances 0) and a hard cap of MAX_INSTANCES (default 1, see below).
#
# Secrets handling: values go into a mktemp file (mode 600, removed on exit by a trap) passed with
# --env-vars-file, so they never appear in argv (`ps`), shell history or logs. They are stored as
# Cloud Run env vars, readable by project principals with run.services.get; for production, move
# them to Secret Manager (`--set-secrets`), which is not part of the zero-cost setup used here.
#
# --allow-unauthenticated is a deliberate DEMO choice: the dashboard is public, while every
# state-changing operator action still requires OPERATOR_TOKEN and is rate-limited in the app.
set -euo pipefail
umask 077

readonly SERVICE="${SERVICE_NAME:-reliefswarm}"
readonly REGION="${REGION:-us-central1}"
# Default 1 instance ON PURPOSE (override only after the fix below): order approve/reject state
# transitions, the dispatch commit lock and the rate limiters live in process memory. With more
# than one instance, two instances could both approve/dispatch the same order and each would
# enforce its own rate limit. Running >1 instance first needs Firestore transactions with a
# precondition on the order status (e.g. only PENDING_HUMAN_APPROVAL -> APPROVED) for every
# state transition.
readonly MAX_INSTANCES="${MAX_INSTANCES:-1}"
readonly RUNTIME_SA_NAME="reliefswarm-run"
readonly RUNTIME_ROLES=("roles/datastore.user")  # Firestore read/write only; nothing else

die() { printf 'deploy.sh: error: %s\n' "$*" >&2; exit 1; }
info() { printf '==> %s\n' "$*"; }

print_setup() {
  cat <<EOF
# One-time setup (run yourself; review first). Not needed / not possible on Starter Tier,
# where the required APIs are pre-enabled and IAM is managed by Google.
gcloud services enable run.googleapis.com firestore.googleapis.com \\
  cloudbuild.googleapis.com artifactregistry.googleapis.com --project "\${GCP_PROJECT}"
gcloud firestore databases create --location="${REGION}" --project "\${GCP_PROJECT}"
EOF
}

if [[ "${1:-}" == "--print-setup" ]]; then
  print_setup
  exit 0
elif [[ $# -gt 0 ]]; then
  die "unknown argument: $1 (see the usage header in this file)"
fi

command -v gcloud >/dev/null 2>&1 || die "gcloud CLI not found (https://cloud.google.com/sdk/docs/install)"
[[ -f Dockerfile && -f uv.lock ]] || die "run from the repository root"

# --- Validate input without ever echoing a secret value ------------------------------------
GCP_PROJECT="${GCP_PROJECT:-}"
GOOGLE_API_KEY="${GOOGLE_API_KEY:-}"
ORS_API_KEY="${ORS_API_KEY:-}"
OPERATOR_TOKEN="${OPERATOR_TOKEN:-}"
missing=()
for name in GCP_PROJECT GOOGLE_API_KEY ORS_API_KEY OPERATOR_TOKEN; do
  [[ -n "${!name:-}" ]] || missing+=("$name")
done
((${#missing[@]} == 0)) || die "missing required environment variables: ${missing[*]}"

[[ "$GCP_PROJECT" =~ ^[a-z][a-z0-9-]{4,28}[a-z0-9]$ ]] || die "GCP_PROJECT is not a valid project ID"
[[ "$REGION" =~ ^[a-z]+-[a-z]+[0-9]+$ ]] || die "REGION is not a valid region name"
[[ "$SERVICE" =~ ^[a-z]([a-z0-9-]{0,47}[a-z0-9])?$ ]] || die "SERVICE_NAME is not a valid Cloud Run name"
[[ "$MAX_INSTANCES" =~ ^[1-9][0-9]?$ ]] || die "MAX_INSTANCES must be 1-99"
((${#OPERATOR_TOKEN} >= 32)) || die "OPERATOR_TOKEN must be at least 32 characters (e.g. openssl rand -base64 32)"

# --- Runtime identity: dedicated least-privilege service account ----------------------------
sa_args=()
if [[ "${STARTER_TIER:-false}" == "true" ]]; then
  info "Starter Tier: IAM is Google-managed; using the platform's default runtime identity."
else
  sa_email="${RUNTIME_SA_NAME}@${GCP_PROJECT}.iam.gserviceaccount.com"
  if ! gcloud iam service-accounts describe "$sa_email" --project "$GCP_PROJECT" >/dev/null 2>&1; then
    info "Creating runtime service account ${sa_email}"
    gcloud iam service-accounts create "$RUNTIME_SA_NAME" --project "$GCP_PROJECT" \
      --display-name "ReliefSwarm Cloud Run runtime (least privilege)" --quiet
  fi
  for role in "${RUNTIME_ROLES[@]}"; do
    gcloud projects add-iam-policy-binding "$GCP_PROJECT" \
      --member "serviceAccount:${sa_email}" --role "$role" --condition None --quiet >/dev/null
  done
  info "Project roles held by ${sa_email}:"
  gcloud projects get-iam-policy "$GCP_PROJECT" --flatten "bindings[].members" \
    --filter "bindings.members:serviceAccount:${sa_email}" --format "value(bindings.role)" | sed 's/^/      /'
  sa_args=(--service-account "$sa_email")
fi

# --- CORS: allow only this service's own origin(s) -----------------------------------------
# Deterministic URL https://SERVICE-PROJECT_NUMBER.REGION.run.app is known before the first
# deploy; an existing service's status.url (legacy hash form) is added when present, and the
# second pass below covers a brand-new service whose status.url differs.
project_number="$(gcloud projects describe "$GCP_PROJECT" --format 'value(projectNumber)')"
[[ "$project_number" =~ ^[0-9]+$ ]] || die "could not read the project number of ${GCP_PROJECT}"
origins="https://${SERVICE}-${project_number}.${REGION}.run.app"
existing_url="$(gcloud run services describe "$SERVICE" --project "$GCP_PROJECT" --region "$REGION" \
  --format 'value(status.url)' 2>/dev/null || true)"
if [[ -n "$existing_url" && ",${origins}," != *",${existing_url},"* ]]; then
  origins="${origins},${existing_url}"
fi
if [[ -n "${CORS_EXTRA_ORIGINS:-}" ]]; then
  origins="${origins},${CORS_EXTRA_ORIGINS}"
fi

# --- Env-vars file: secrets never touch argv -------------------------------------------------
env_file="$(mktemp "${TMPDIR:-/tmp}/reliefswarm-env.XXXXXX")"
trap 'rm -f -- "$env_file"' EXIT
trap 'exit 130' INT TERM HUP
chmod 600 "$env_file"

# Emit one YAML entry as a single-quoted scalar (the only escape needed is '' for ').
yaml_kv() {
  local key="$1" value="$2" q="'"
  [[ "$value" != *$'\n'* && "$value" != *$'\r'* ]] || die "${key} must be a single line"
  printf "%s: '%s'\n" "$key" "${value//${q}/${q}${q}}"  # portable to macOS bash 3.2
}

{
  yaml_kv SIMULATION_MODE "false"
  yaml_kv GOOGLE_GENAI_USE_VERTEXAI "FALSE"
  yaml_kv GCP_PROJECT "$GCP_PROJECT"
  yaml_kv GOOGLE_API_KEY "$GOOGLE_API_KEY"
  yaml_kv ORS_API_KEY "$ORS_API_KEY"
  yaml_kv OPERATOR_TOKEN "$OPERATOR_TOKEN"
  yaml_kv CORS_ALLOWED_ORIGINS "$origins"
  yaml_kv ENABLE_HSTS "true"
  yaml_kv TRUST_PROXY_HEADERS "true"
  if [[ -n "${GEMINI_MODEL:-}" ]]; then yaml_kv GEMINI_MODEL "$GEMINI_MODEL"; fi
} >"$env_file"

if [[ -n "${IMAGE:-}" ]]; then
  build_args=(--image "$IMAGE")
  info "Deploying pre-built image ${IMAGE}"
else
  build_args=(--source .)
  info "Building with Cloud Build from source and deploying"
fi

# --- Deploy ----------------------------------------------------------------------------------
# Sizing: 1 vCPU / 512 MiB, 40 concurrent requests per instance (async I/O-bound app),
# 60 s request timeout, scale to zero, at most MAX_INSTANCES instances (free-tier guardrail).
# --cpu-boost shortens cold starts (heavy google-adk / OR-Tools imports); billed only while starting.
info "Deploying ${SERVICE} to ${REGION} in project ${GCP_PROJECT}"
gcloud run deploy "$SERVICE" \
  --project "$GCP_PROJECT" \
  --region "$REGION" \
  "${build_args[@]}" \
  ${sa_args[@]+"${sa_args[@]}"} \
  --env-vars-file "$env_file" \
  --allow-unauthenticated \
  --ingress all \
  --port 8080 \
  --cpu 1 \
  --memory 512Mi \
  --concurrency 40 \
  --timeout 60 \
  --min-instances 0 \
  --max-instances "$MAX_INSTANCES" \
  --cpu-boost \
  --labels app=reliefswarm \
  --quiet

url="$(gcloud run services describe "$SERVICE" --project "$GCP_PROJECT" --region "$REGION" \
  --format 'value(status.url)')"

# Second pass (first deploy only): add the service's canonical URL to the CORS allow-list.
# Non-secret value, so passing it in argv is fine. Comma inside the value -> custom delimiter.
if [[ -n "$url" && ",${origins}," != *",${url},"* ]]; then
  info "Adding ${url} to CORS_ALLOWED_ORIGINS"
  gcloud run services update "$SERVICE" --project "$GCP_PROJECT" --region "$REGION" \
    --update-env-vars "^@^CORS_ALLOWED_ORIGINS=${origins},${url}" --quiet
fi

info "Deployed: ${url}"
if command -v curl >/dev/null 2>&1; then
  if curl -fsS --max-time 30 -o /dev/null "${url}/healthz"; then
    info "Health check OK (${url}/healthz)"
  else
    printf 'deploy.sh: warning: %s/healthz did not answer 200 yet (cold start?)\n' "$url" >&2
  fi
fi
