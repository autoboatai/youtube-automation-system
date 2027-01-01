# YouTube Trend-to-Video Automation

Google Cloud starter for an Android-connected YouTube workflow. It can analyze
public regional trending videos, produce original English or Hindi scripts,
render a 23-minute 16:9 video and a 45-second vertical Short, generate titles,
descriptions and tags, and upload both as **unlisted**. When the separate
24-hour public transition is enabled, Cloud Tasks schedules each video to
become public 24 hours after upload. Both controls are disabled until
configured in Cloud Run. A UTC-day lock caps it at one run (one long video
plus one Short) per day.

The system uses Gemini on Vertex AI, YouTube Data API, Google Cloud
Text-to-Speech, FFmpeg, Cloud Storage and YouTube OAuth. It ranks available
popular videos by estimated average views per hour since publication and total
view count. This is not a short-term view-growth measurement and does not
guarantee that a topic will continue trending or that videos will receive
views. Scripts must be original, and generated claims may still be inaccurate.
Review policy, copyright, licensing and AI disclosure requirements before
enabling automatic public uploads.

The Android control panel can connect the channel owner's Google account,
browse and edit channel videos, change visibility, delete videos after a
confirmation, reply to and moderate comments, and view 7/28/90-day analytics.
YouTube OAuth credentials stay in Secret Manager; the phone never receives
channel access tokens. These controls cover features supported by the YouTube
Data and Analytics APIs, not every YouTube Studio setting. One YouTube channel
can be connected at a time; reconnecting replaces the channel used by all
allowlisted app users. Connect a Google account that exposes only one channel;
accounts with multiple channels are rejected rather than choosing one silently.
Channel controls are manual from the Android panel; only the separately
configured daily trend workflow runs unattended.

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
6. Provides an installable Android PWA to choose the region/language, trigger
   the daily workflow and view the generated scripts, source trends and videos.

The original OHLC market-manifest workflow is also retained. Both workflows
share the Google Cloud deployment and Android sign-in.

Trend videos are uploaded as unlisted. Anyone with a video's link can watch it.
If `PUBLIC_PUBLISH_ENABLED=true`, Cloud Tasks schedules each video to become
public 24 hours after upload; otherwise, it remains unlisted.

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

The Android trend control is a **run-now** control, not a schedule editor. A
Cloud Scheduler job runs the daily workflow automatically; an Android run-now
uses the same daily lock and therefore prevents another scheduled or manual run
that UTC day.

After the YouTube OAuth client and callback URL are configured, tap
**Connect channel** from the Android panel and consent as the channel owner.
The signed-in Firebase account must be on `ALLOWED_EMAILS`; it can be different
from the Google account that owns the YouTube channel. Video deletion and
comment approval/hold/rejection ask for confirmation in the app.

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
  cloudscheduler.googleapis.com cloudtasks.googleapis.com \
  youtube.googleapis.com youtubeanalytics.googleapis.com identitytoolkit.googleapis.com \
  aiplatform.googleapis.com

gcloud iam service-accounts create "$RUNTIME_SA"
gcloud iam service-accounts create youtube-scheduler
gcloud tasks queues create youtube-publications --location="$REGION"
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:${RUNTIME_SA}@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/cloudtasks.enqueuer"
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
gcloud iam service-accounts add-iam-policy-binding \
  "youtube-scheduler@${PROJECT_ID}.iam.gserviceaccount.com" \
  --member="serviceAccount:${RUNTIME_SA}@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/iam.serviceAccountUser"
gcloud iam service-accounts add-iam-policy-binding \
  "youtube-scheduler@${PROJECT_ID}.iam.gserviceaccount.com" \
  --member="serviceAccount:service-${PROJECT_NUMBER}@gcp-sa-cloudtasks.iam.gserviceaccount.com" \
  --role="roles/iam.serviceAccountUser"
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
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:${RUNTIME_SA}@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/aiplatform.user"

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
  --set-env-vars="VIDEO_BUCKET=${BUCKET},GOOGLE_CLOUD_PROJECT=${PROJECT_ID},FIREBASE_API_KEY=${FIREBASE_API_KEY},FIREBASE_AUTH_DOMAIN=${FIREBASE_AUTH_DOMAIN},FIREBASE_PROJECT_ID=${PROJECT_ID},FIREBASE_APP_ID=${FIREBASE_APP_ID},ALLOWED_EMAILS=${ALLOWED_EMAIL},SCHEDULER_SERVICE_ACCOUNT_EMAIL=youtube-scheduler@${PROJECT_ID}.iam.gserviceaccount.com,AUTO_PUBLISH_ENABLED=false,PUBLIC_PUBLISH_ENABLED=false,TREND_REGION=IN,TREND_LANGUAGE=en,VERTEX_AI_LOCATION=global,GEMINI_MODEL=gemini-2.5-flash"
```

Replace the Firebase values and allowlisted email before deploying. Firebase
web settings are public client configuration, not passwords; the server
enforces the email allowlist and Firebase token checks.

This starter does not fetch a market-data feed. Use the authenticated
`/jobs/render` endpoint for a direct request, or `/jobs/run` with a
`gs://bucket/path/manifest.json` request body. Upload the sample manifest to
the bucket with:

```bash
gcloud storage cp examples/daily_manifest.json \
  "gs://${BUCKET}/manifests/daily.json"
```

Create a dedicated scheduler identity and grant it access to invoke this
service. The setup below prepares Cloud Scheduler authentication; it does not
schedule the manifest workflow.

```bash
export SERVICE_URL="$(gcloud run services describe "$SERVICE" \
  --region="$REGION" --format='value(status.url)')"
gcloud run services update "$SERVICE" --region="$REGION" \
  --update-env-vars="JOB_OIDC_AUDIENCE=${SERVICE_URL},SERVICE_URL=${SERVICE_URL},CLOUD_TASKS_QUEUE_LOCATION=${REGION},CLOUD_TASKS_QUEUE_NAME=youtube-publications"
gcloud run services add-iam-policy-binding "$SERVICE" \
  --region="$REGION" \
  --member="serviceAccount:youtube-scheduler@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/run.invoker"
```

Keep manifest files and generated videos in a private bucket. The runtime
service account needs permission to read manifests and create generated videos
and automation results. Restrict identities and IAM roles to the smallest
required resource scope.

## Enable daily trend-to-video publishing

The workflow uses top public YouTube popularity signals in the chosen country
(and optional category). It ranks videos by views per hour and views, then
passes a small set of their public titles/metadata/URLs to Gemini to select a
topic. The source videos are not downloaded or transcribed. Gemini is
instructed to write a distinct, original educational explainer rather than
copying or summarizing a source video. It generates a long script and a separate
Short, plus metadata. Google TTS supports English (`en`) and Hindi (`hi`); the
renderer targets 23:00 and 00:45, and rejects scripts that would require
extreme speaking-speed changes. Visuals are original chapter-card slides, not
downloaded or generated stock footage.

1. Enable Google as a Firebase login provider as described above. In Vertex AI,
   ensure Gemini is available in the selected location and review its pricing.
2. Configure the YouTube Data API and YouTube Analytics API, then create a
   **Web application** OAuth client. After deploying Cloud Run, set its
   authorized redirect URI to
   `${SERVICE_URL}/api/channel/oauth/callback`. Save the downloaded client JSON
   locally; do not commit it. The OAuth consent screen must request
   **YouTube upload, YouTube read-only, YouTube force-ssl, and YouTube Analytics
   read-only** access. Google may require verification for these sensitive
   scopes.

   ```bash
   gcloud secrets create youtube-oauth-client --replication-policy=automatic
   gcloud secrets versions add youtube-oauth-client --data-file=client_secret.json
   gcloud secrets create youtube-oauth-state-key --replication-policy=automatic
   openssl rand -hex 32 > /tmp/youtube-oauth-state-key
   gcloud secrets versions add youtube-oauth-state-key \
     --data-file=/tmp/youtube-oauth-state-key
   rm /tmp/youtube-oauth-state-key
   if ! gcloud secrets describe youtube-oauth-json >/dev/null 2>&1; then
     gcloud secrets create youtube-oauth-json --replication-policy=automatic
   fi
   ```

   Allow the Cloud Run runtime identity to read the OAuth client and signing
   key, and to read/add authorized-user token versions:

   ```bash
   for secret in youtube-oauth-client youtube-oauth-state-key youtube-oauth-json; do
     gcloud secrets add-iam-policy-binding "$secret" \
       --member="serviceAccount:${RUNTIME_SA}@${PROJECT_ID}.iam.gserviceaccount.com" \
       --role="roles/secretmanager.secretAccessor" \
       --project="$PROJECT_ID"
   done
   gcloud secrets add-iam-policy-binding youtube-oauth-json \
     --member="serviceAccount:${RUNTIME_SA}@${PROJECT_ID}.iam.gserviceaccount.com" \
     --role="roles/secretmanager.secretVersionAdder" \
     --project="$PROJECT_ID"
   gcloud run services update "$SERVICE" --region="$REGION" \
     --update-env-vars="YOUTUBE_OAUTH_SECRET_NAME=youtube-oauth-json,YOUTUBE_OAUTH_CLIENT_SECRET_NAME=youtube-oauth-client,YOUTUBE_OAUTH_STATE_SECRET_NAME=youtube-oauth-state-key,YOUTUBE_OAUTH_REDIRECT_URI=${SERVICE_URL}/api/channel/oauth/callback"
   ```

   Open the Android PWA, sign in, tap **Connect channel**, and approve access
   while signed into the channel owner's Google account. The callback stores
   the refresh token as a new Secret Manager version. Older upload-only grants
   must be reconnected to grant the channel-management and analytics scopes.
3. Confirm YouTube upload permissions and API quota for the Cloud project.
   YouTube may restrict public uploads from unverified API projects; Google
   OAuth consent testing-mode refresh tokens can also expire. Complete any
   required verification before enabling the schedule.
4. Update Cloud Run's trend settings. Enable the workflow for unlisted testing
   while keeping automatic public conversion disabled:

   ```bash
   gcloud run services update "$SERVICE" --region="$REGION" \
     --update-env-vars="YOUTUBE_OAUTH_SECRET_NAME=youtube-oauth-json,TREND_REGION=IN,TREND_LANGUAGE=en,AUTO_PUBLISH_ENABLED=false,PUBLIC_PUBLISH_ENABLED=false"
   gcloud secrets add-iam-policy-binding youtube-oauth-json \
     --member="serviceAccount:${RUNTIME_SA}@${PROJECT_ID}.iam.gserviceaccount.com" \
     --role="roles/secretmanager.secretAccessor" \
     --project="$PROJECT_ID"
   gcloud run services update "$SERVICE" --region="$REGION" \
     --update-env-vars="AUTO_PUBLISH_ENABLED=true"
   ```

5. The Scheduler/Tasks identity and `roles/run.invoker` binding were created
   above. Create the daily generator at the desired UTC time (example: 09:00
   UTC, India, English, all categories):

   ```bash
   gcloud scheduler jobs create http youtube-trending-daily \
     --location="$REGION" \
     --schedule="0 9 * * *" \
     --time-zone="Etc/UTC" \
     --uri="${SERVICE_URL}/jobs/trending" \
     --http-method=POST \
     --headers="Content-Type=application/json" \
     --attempt-deadline=1800s \
     --message-body='{"language":"en","region_code":"IN","category_id":"0"}' \
     --oidc-service-account="youtube-scheduler@${PROJECT_ID}.iam.gserviceaccount.com" \
     --oidc-token-audience="$SERVICE_URL"
   ```

   Change the JSON to `{"language":"hi","region_code":"IN","category_id":"0"}`
   for Hindi. Region uses a two-letter country code. Leave category as `0` to
   scan all popular categories; use a YouTube category ID to narrow it.

6. Test authentication, quota, scripts, durations and OAuth with unlisted
   videos, preferably on a non-production channel. Only after reviewing the
   workflow, explicitly enable the 24-hour public conversion:

   ```bash
   gcloud run services update "$SERVICE" --region="$REGION" \
     --update-env-vars="PUBLIC_PUBLISH_ENABLED=true"
   ```

   The Android PWA will show whether the 24-hour public conversion is enabled.
   Its run-now button uploads unlisted and uses the same daily lock as Scheduler.
   A lock is reserved
   before processing to prevent duplicates; a failed run does not retry
   automatically that UTC day. Check Cloud Run logs and the private
   `automation/status/` and `automation/results/` objects before retrying the
   next day.

Each successful run saves the generated MP4s, script, trend evidence,
publication times and YouTube links in the private Cloud Storage bucket.
Cloud Tasks invokes the authenticated `/jobs/publish-video` endpoint at each
scheduled time and retries transient failures. If either automation flag is
turned off before a queued task runs, that video stays unlisted and the task
finishes without publishing it; re-enabling the flag does not reschedule it.
Scheduled public conversion requires both `AUTO_PUBLISH_ENABLED=true` and
`PUBLIC_PUBLISH_ENABLED=true`; there is no per-video approval gate, and
generated content can be wrong or unsuitable. Set
`PUBLIC_PUBLISH_ENABLED=false` to keep videos unlisted. Google Cloud, Gemini,
TTS and YouTube API quota/billing may apply.

## OAuth and optional private manifest uploads

Manifest uploads remain disabled by default. When explicitly enabled, they
still upload private drafts. YouTube OAuth requires the channel owner's consent;
a Google Cloud service account alone cannot manage a personal YouTube channel.
OAuth refresh tokens are stored in Secret Manager and never sent to the phone.
Revoke the Google grant and rotate secrets if they are exposed. API quota,
channel eligibility and Google OAuth app verification requirements may apply.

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
python scripts/generate_pwa_icons.py
docker build -t youtube-market-video .
```

For local rendering, run `gcloud auth application-default login`, set
`VIDEO_BUCKET` to a bucket where your identity can write, then start
`uvicorn app.main:app --port 8080`. Set the Firebase environment variables above
to use the mobile sign-in and job routes locally. Keep YouTube credentials in
Secret Manager and the service's private configuration, never in the PWA.
