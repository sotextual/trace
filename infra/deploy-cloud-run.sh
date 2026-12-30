#!/bin/sh
# Build the Dockerfile and run it on Google Cloud Run.
#   infra/deploy-cloud-run.sh PROJECT_ID [REGION]
# Private: callers need the Cloud Run Invoker role. It scales to zero when idle and never past
# one instance, which caps what it can cost.
set -eu
project=${1:?usage: infra/deploy-cloud-run.sh PROJECT_ID [REGION]}
region=${2:-us-central1}
cd "$(dirname "$0")/.."

gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  --project "$project"

# The service never calls Google Cloud, so it runs as an account with no permissions.
account="trace-runner@$project.iam.gserviceaccount.com"
gcloud iam service-accounts describe "$account" --project "$project" >/dev/null 2>&1 ||
  gcloud iam service-accounts create trace-runner --display-name "Trace (no permissions)" --project "$project"

gcloud run deploy trace --source . --project "$project" --region "$region" \
  --service-account "$account" --no-allow-unauthenticated \
  --cpu 1 --memory 512Mi --concurrency 40 --timeout 30 \
  --min-instances 0 --max-instances 1

url=$(gcloud run services describe trace --project "$project" --region "$region" --format 'value(status.url)')
echo "Checking $url"
curl --fail --silent --show-error -H "Authorization: Bearer $(gcloud auth print-identity-token)" \
  --data-binary @examples/nominal.json "$url/verify"
echo
