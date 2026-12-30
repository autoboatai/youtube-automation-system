# YouTube Market Video Automation

Google Cloud starter for producing an educational market-analysis video in both
vertical (9:16) and landscape (16:9) formats, storing both files in Cloud
Storage, and optionally uploading them to YouTube as **private** videos.

The first version uses OHLC candle data supplied in a JSON manifest. It does
not select trades, make price forecasts, or fetch market data from a provider.
Review the data and every video before making it public. This project is a
starter, not a deployed service; no cloud resources or YouTube access have been
created.

## What it does

1. Accepts a manifest containing a title, symbol, tags, and at least five OHLC
   candles.
2. Calculates the observed price change and a recent closing-price average.
3. Creates an educational narration using those historical values, synthesizes
   speech with Google Cloud Text-to-Speech, and renders a chart video in both
   1080x1920 and 1920x1080 formats with FFmpeg.
4. Stores both MP4 files in a private Cloud Storage bucket.
5. When `upload_to_youtube` is explicitly `true` and YouTube OAuth is set up,
   uploads both videos with YouTube privacy set to `private`.
6. Provides an installable Android PWA for Google sign-in, submitting market
   manifests, and viewing job results.

This initial version uses template-based narration, not an LLM. Replace or
extend the market-data input and narration logic only after selecting trusted
providers and reviewing their licensing and cost.

## Android PWA sign-in

The Cloud Run URL serves the mobile-friendly PWA. Install it from Chrome on
Android using **Install app** or **Add to Home screen**. Sign-in uses Firebase
Authentication with Google, and the backend accepts only the email addresses
in `ALLOWED_EMAILS`. Firebase web configuration is public client configuration;
never put OAuth client secrets or YouTube tokens in the web files.

1. In the Google Cloud project, add Firebase using the Firebase console, create
   a Web app, and enable Google as a Firebase Authentication provider.
2. Set `FIREBASE_API_KEY`, `FIREBASE_AUTH_DOMAIN`,
   `FIREBASE_PROJECT_ID`, `FIREBASE_APP_ID`, and `ALLOWED_EMAILS` when deploying.
   `ALLOWED_EMAILS` should be the exact verified Google account email(s) allowed
   to operate the system.
3. After Cloud Run is deployed, add its `run.app` hostname to Firebase
   Authentication's authorized domains.

The service URL is publicly reachable so Android can load the PWA. Job routes
are still protected: the mobile job endpoint requires a verified, allowlisted
Firebase user, and scheduled jobs require a Google OIDC token from the
configured Scheduler service account.

## Deploy to Google Cloud

Prerequisites: a Google Cloud project with billing enabled, `gcloud`, Docker,
and permission to enable APIs, create service accounts, and deploy Cloud Run.
Choose a region and globally unique bucket name. Commands below use Bash:

```bash
export PROJECT_ID="your-project-id"
export REGION="us-central1"
export SERVICE="youtube-market-video"
export BUCKET="${PROJECT_ID}-youtube-assets"
export RUNTIME_SA="youtube-video-runtime"
export FIREBASE_API_KEY="your-firebase-web-api-key"
export FIREBASE_AUTH_DOMAIN="${PROJECT_ID}.firebaseapp.com"
export FIREBASE_APP_ID="your-firebase-web-app-id"
export ALLOWED_EMAIL="you@example.com"

gcloud config set project "$PROJECT_ID"
gcloud services enable \
  run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  storage.googleapis.com texttospeech.googleapis.com secretmanager.googleapis.com \
  cloudscheduler.googleapis.com youtube.googleapis.com identitytoolkit.googleapis.com

gcloud iam service-accounts create "$RUNTIME_SA"
gcloud iam service-accounts create youtube-scheduler
gcloud storage buckets create "gs://${BUCKET}" \
  --location="$REGION" --uniform-bucket-level-access
gcloud storage buckets add-iam-policy-binding "gs://${BUCKET}" \
  --member="serviceAccount:${RUNTIME_SA}@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/storage.objectViewer"
gcloud storage buckets add-iam-policy-binding "gs://${BUCKET}" \
  --member="serviceAccount:${RUNTIME_SA}@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/storage.objectCreator"
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:${RUNTIME_SA}@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/texttospeech.user"

gcloud artifacts repositories create youtube \
  --repository-format=docker --location="$REGION"
gcloud builds submit --tag "${REGION}-docker.pkg.dev/${PROJECT_ID}/youtube/video-worker:latest"
```

The service URL is public so the PWA can load. Job endpoints still require the
server-side Firebase allowlist or Scheduler OIDC check.

```bash
gcloud run deploy "$SERVICE" \
  --image="${REGION}-docker.pkg.dev/${PROJECT_ID}/youtube/video-worker:latest" \
  --region="$REGION" \
  --service-account="${RUNTIME_SA}@${PROJECT_ID}.iam.gserviceaccount.com" \
  --allow-unauthenticated \
  --timeout=3600 \
  --memory=2Gi \
  --set-env-vars="VIDEO_BUCKET=${BUCKET},GOOGLE_CLOUD_PROJECT=${PROJECT_ID},FIREBASE_API_KEY=${FIREBASE_API_KEY},FIREBASE_AUTH_DOMAIN=${FIREBASE_AUTH_DOMAIN},FIREBASE_PROJECT_ID=${PROJECT_ID},FIREBASE_APP_ID=${FIREBASE_APP_ID},ALLOWED_EMAILS=${ALLOWED_EMAIL},SCHEDULER_SERVICE_ACCOUNT_EMAIL=youtube-scheduler@${PROJECT_ID}.iam.gserviceaccount.com"
```

Replace the Firebase values and allowlisted email before deploying. Firebase
web settings are public client configuration, not passwords; the server
enforces the email allowlist and Firebase token checks.

Upload or replace the manifest with fresh data at the URI you plan to schedule.
This starter does not fetch a market-data feed; a scheduled job processes the
manifest as it exists at run time. Use the authenticated `/jobs/render` endpoint
for a direct request, or `/jobs/run` with a `gs://bucket/path/manifest.json`
request body. Upload the sample manifest to the bucket with:

```bash
gcloud storage cp examples/daily_manifest.json \
  "gs://${BUCKET}/manifests/daily.json"
```

For a weekday 09:00 UTC schedule:

```json
{"manifest_uri":"gs://your-bucket/manifests/daily.json"}
```

Create a dedicated scheduler identity, grant it access to invoke this service,
then create the Scheduler job:

```bash
export SERVICE_URL="$(gcloud run services describe "$SERVICE" \
  --region="$REGION" --format='value(status.url)')"
gcloud run services update "$SERVICE" --region="$REGION" \
  --update-env-vars="JOB_OIDC_AUDIENCE=${SERVICE_URL}"
gcloud run services add-iam-policy-binding "$SERVICE" \
  --region="$REGION" \
  --member="serviceAccount:youtube-scheduler@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/run.invoker"
gcloud scheduler jobs create http youtube-market-videos \
  --location="$REGION" \
  --schedule="0 9 * * 1-5" \
  --time-zone="Etc/UTC" \
  --uri="${SERVICE_URL}/jobs/run" \
  --http-method=POST \
  --headers="Content-Type=application/json" \
  --message-body="{\"manifest_uri\":\"gs://${BUCKET}/manifests/daily.json\"}" \
  --oidc-service-account="youtube-scheduler@${PROJECT_ID}.iam.gserviceaccount.com" \
  --oidc-token-audience="$SERVICE_URL"
```

Keep manifest files in a private bucket. The runtime service account needs
permission to read manifests and write generated videos. Restrict identities
and IAM roles to the smallest required resource scope.

## Optional private YouTube uploads

Uploads are disabled in the sample manifest. YouTube requires a user OAuth
consent flow; a Google Cloud service account alone cannot upload to a personal
YouTube channel.

1. Configure the YouTube Data API v3 and an OAuth consent screen in the Google
   Cloud project. Create an OAuth client for a desktop app and download its
   client JSON to a trusted local machine. Never commit that file.
2. On a trusted machine, install `requirements.txt`, place the downloaded OAuth
   client file at `client_secret.json`, and run
   `python scripts/oauth_authorize.py`. Complete consent as the channel owner.
   The script writes a private `token.json`; do not commit either JSON file.
3. Create the Secret Manager secret and add the token:

   ```bash
   gcloud secrets create youtube-oauth-json --replication-policy=automatic
   gcloud secrets versions add youtube-oauth-json --data-file=token.json
   ```

4. Grant the Cloud Run runtime service account
   `roles/secretmanager.secretAccessor` on that one secret and configure
   `YOUTUBE_OAUTH_SECRET_NAME=youtube-oauth-json` on the service.

   ```bash
   gcloud secrets add-iam-policy-binding youtube-oauth-json \
     --member="serviceAccount:${RUNTIME_SA}@${PROJECT_ID}.iam.gserviceaccount.com" \
     --role="roles/secretmanager.secretAccessor" \
     --project="$PROJECT_ID"
   gcloud run services update "$SERVICE" --region="$REGION" \
     --update-env-vars="YOUTUBE_OAUTH_SECRET_NAME=youtube-oauth-json"
   ```

5. Set `upload_to_youtube` to `true` only in a reviewed manifest. The service
   uploads each format as a private video. Review it in YouTube Studio and
   publish it manually when ready.

OAuth refresh tokens are sensitive credentials. Rotate/revoke them if exposed.
The repo contains no credentials. The YouTube API may apply quotas or additional
channel eligibility requirements.

## Request format

See [`examples/daily_manifest.json`](examples/daily_manifest.json). Each candle
must have an ISO date/timestamp in strictly increasing order and positive
`open`, `high`, `low`, and `close` values. Date-only values are treated as UTC;
timestamps with offsets are compared in UTC. `high` must be at least the other
candle prices and `low` at most them. Requests support 5-500 candles.

Example authenticated local request:

```bash
curl -X POST http://localhost:8080/jobs/render \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer FIREBASE_ID_TOKEN' \
  --data-binary @examples/daily_manifest.json
```

## Local checks

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python -m unittest discover -s tests
docker build -t youtube-market-video .
```

For local rendering, run `gcloud auth application-default login`, set
`VIDEO_BUCKET` to a bucket where your identity can write, then start
`uvicorn app.main:app --port 8080`. Set the Firebase environment variables above
to use the mobile sign-in and job routes locally. Keep YouTube credentials in
Secret Manager and the service's private configuration, never in the PWA.
