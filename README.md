# HanziReel

Local MVP for learning Mandarin from MP4 uploads, **direct HTTPS video links**, **YouTube videos with a matching source MP4**, or **authorized YouTube subtitle imports**: Hanzi with tone-marked pinyin, English translations, and saved corrections alongside a video player. Built with React/TypeScript/Vite and FastAPI/SQLite. Source transcription needs no Google connection; optional YouTube caption import uses your Google OAuth client and YouTube Data API quota.

## Windows prerequisites

- Python 3.11 or 3.12 with pip; Node.js 22.12+; PowerShell.
- FFmpeg and FFprobe on PATH. Install a [Windows FFmpeg build](https://ffmpeg.org/download.html#build-windows), extract it, and add its `bin` directory to PATH. Check `ffmpeg -version` and `ffprobe -version`.
- Install and start [Ollama for Windows](https://ollama.com/download/windows), then download the translation model:

```powershell
ollama pull qwen3:4b-instruct-2507-q4_K_M
ollama list
```

The model tag was verified against the [official Ollama registry](https://ollama.com/library/qwen3:4b-instruct-2507-q4_K_M) during the original MVP setup on November 20, 2026. The download is approximately 2.5 GB; allow additional memory for inference. If the service is not running, start `ollama serve` in another terminal.

## Running locally

Backend terminal, from the project directory:

```powershell
cd C:\Kuliah\Project\HanziReel\Code
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
cd backend
# First setup only: preserve an existing .env containing your OAuth credentials.
if (!(Test-Path .env)) { Copy-Item .env.example .env }
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --env-file .env
```

Frontend terminal:

```powershell
cd C:\Kuliah\Project\HanziReel\Code\frontend
npm ci
npm run dev
```

Open [HanziReel](http://127.0.0.1:5173). To use the previous demo address, run `npm run dev -- --port 5174` and open [port 5174](http://127.0.0.1:5174). Vite proxies `/api` to the backend. API documentation is available in [Swagger](http://127.0.0.1:8000/docs). Run one backend process; do not use multiple workers or reload while processing. This app is intended for localhost. `npm run build` builds the frontend; use the dev server for the local workflow because production preview does not configure the API proxy.

Demo mode works with the frontend alone. `public/demo.mp4` is an original 16-second animation with synthetic tones (CC0), **without Mandarin speech**. The sample transcript contains Hanzi, pinyin, and English translations; it is not evidence of ASR accuracy. The demo supports seek, highlighting, segment replay, and TXT/SRT export. Editing is available for uploaded videos. Rebuild the clip with `node scripts/generate-demo.mjs`.

## Configuration

Edit `backend/.env` (loaded by `--env-file` above), or set `$env:NAME="value"` before starting the backend.

| Variable | Default | Purpose |
| --- | --- | --- |
| `HANZIREEL_DATA` | `Code/data` without env; `../data` in the example | SQLite and MP4 storage, ignored by Git. Relative paths use the backend working directory. |
| `MAX_UPLOAD_MB` | `500` | Upload size limit |
| `MAX_DURATION_SECONDS` | `3600` | Duration limit |
| `DOWNLOAD_TIMEOUT_SECONDS` | `300` | Total link download deadline, including redirects; individual network operations also have a 15-second limit and DNS lookup a 10-second limit |
| `FFMPEG_PATH`, `FFPROBE_PATH` | `ffmpeg`, `ffprobe` | Executable names on PATH or absolute `.exe` paths |
| `WHISPER_MODEL` | `small` | Faster-Whisper model name or directory |
| `WHISPER_DEVICE` | `cpu` | `cpu` or `cuda` |
| `WHISPER_COMPUTE_TYPE` | `int8` | Match the device, for example `float16` on a supported GPU |
| `OLLAMA_URL` | `http://127.0.0.1:11434` | Local Ollama service |
| `OLLAMA_MODEL` | `qwen3:4b-instruct-2507-q4_K_M` | Translation model tag |
| `GOOGLE_CLIENT_ID` | Not set | Google OAuth Web application client ID |
| `GOOGLE_CLIENT_SECRET` | Not set | Backend-only OAuth secret; never place it in Vite variables |
| `GOOGLE_REDIRECT_URI` | Not set | Must exactly match `http://127.0.0.1:8000/api/youtube/oauth/callback` |
| `FRONTEND_URL` | `http://127.0.0.1:5174` | Default OAuth return origin; local ports 5173 and 5174 are also allowed |

Faster-Whisper downloads its model on first transcription; subsequent processing runs locally with the cached model. Set `WHISPER_MODEL=large-v3-turbo` to use that model on a suitable machine; follow the [Faster-Whisper CUDA/CTranslate2 requirements](https://github.com/SYSTRAN/faster-whisper#gpu) for GPU use. H.264/AAC MP4 is recommended for browser playback.

## Workflow and storage

1. Upload an MP4. The backend checks the container, video/audio tracks, size, and duration with FFprobe before running a model. New videos receive the English target (`en`).
2. One worker extracts mono 16 kHz WAV and transcribes Mandarin (`zh`). ASR timestamps remain the source of video timing; there is no word-level synchronization.
3. Segments are saved atomically. Hanzi/pinyin become readable while translation runs. Each batch contains up to eight segments with IDs; the entire response is validated and mapped by ID, regardless of response order. If a response has invalid JSON, missing/duplicate IDs, or empty text, the batch is split in half until individual segments can be translated. Single-segment requests return only `{"translation":"..."}`; Python attaches the original segment ID. Each batch is attempted once and each singleton at most twice (at most 23 requests for a completely invalid eight-segment batch). Requests disable thinking and cap output at 2,048 tokens per batch / 512 per singleton, with a 180-second HTTP timeout. Validated children are saved immediately, preserving successful work if another child fails.
4. Click a dialogue line to seek and play. `Replay` plays once from the segment start to its end, then stops. Highlight intervals are `[start, end)`. Turn off `Follow dialogue` to read elsewhere.
5. `Edit` saves Hanzi and translation text. Pinyin uses phrase context and regenerates after Hanzi edits; timestamps stay unchanged. A Hanzi-only edit marks the old translation as stale. Manually edited translations are protected from retries, including in-flight model responses.
6. If translation remains incomplete, Hanzi/pinyin remain accessible. The error distinguishes an unreachable Ollama service, a missing model, a timeout/service error, and a response that could not be validated after fallback. Invalid responses do not tell you to start an already-running Ollama service. Connection and HTTP errors do not trigger batch splitting. Choose `Retry translation` after addressing the reported issue; only pending/failed/stale segments are retried using the recorded target. Interrupted jobs are marked at startup; retries reuse saved transcripts and corrections. Temporary WAV files are removed.
7. Reopen saved videos using `Your videos` after restarting. Export TXT or SRT from the transcript panel. TXT includes a language header. Translation SRT contains only available translations with their original timestamps. Filenames identify the language: `.en.srt`, `.id.srt`, or `.zh.srt` for Hanzi.

MP4 files and SQLite are stored in `data/`, outside version control. Keep this directory to retain results. Upload validation runs after multipart parsing; there is no pre-parser request-body limit. MP4 timing and segmentation depend on ASR quality. Cloud deployment and application user accounts remain out of scope; Google connection is used only for authorized subtitle access.

## Paste Video Link

1. Start the backend and frontend as above. Select **Paste Video Link** next to **Upload MP4**.
2. Paste a directly accessible HTTPS MP4 URL, such as `https://example.com/video.mp4`, and press **Translate**. This is an illustrative URL, not a bundled sample. Submission is disabled while the request is being created.
3. The existing results panel opens immediately. A job may first be queued behind another job, then shows **Downloading**, **Extracting audio**, **Transcribing Mandarin**, and **Translating into English**. The player appears after download and validation; Hanzi/pinyin appear as soon as transcription is saved.
4. Use the same seek, replay, edit, translation retry, and TXT/SRT export controls as for uploads. If a download fails, choose **Retry processing** to redownload into the same job. Translation retry reuses the saved media and transcript.

Links may include query parameters or omit the `.mp4` suffix. The downloader checks the actual MP4 signature and then validates container, video/audio tracks, duration, and readability with FFprobe. A `video/mp4` Content-Type alone is not sufficient. HTML pages, playlists, and corrupt videos are rejected with an English error and an Upload MP4 suggestion. YouTube pages, Google Drive sharing links, and streaming pages are not direct MP4 downloads. Use the separate **YouTube** option for captions you can edit, or upload an authorized source MP4. The MP4 downloader does not use account cookies or provider-specific scraping.

The downloader accepts only public HTTPS destinations, rejects embedded credentials and non-public IPs, validates every DNS answer and redirect (at most five redirects), and pins the connection to a validated IP while retaining the original TLS hostname/certificate verification. It does not use environment proxies or forward authorization/cookies across redirects. Internal, loopback, link-local, multicast, shared, and IPv6 transition destinations are blocked. FFmpeg/FFprobe are restricted to local file/pipe protocols and the MOV/MP4 demuxer so untrusted media cannot open network playlists.

Downloads stream to `data/<job-id>.part` under the same `MAX_UPLOAD_MB` limit as uploads. Both declared size and actual streamed bytes are checked; the overall deadline interrupts slow socket reads as well as normal timeouts. Partial files are removed after failure and on startup. Only validated media is atomically renamed to the job's `.mp4`. Startup marks in-flight downloads interrupted so they can be retried safely.

The database adds a `source_url` field without changing existing videos, translations, or edits. The source is retained for retry, including any query parameters; keep `data/` private if using signed links. Source URLs are omitted from API result/list responses. New link jobs default to English and use the same Faster-Whisper and Ollama/Qwen pipeline. No additional Python or npm dependencies are required.

API: `POST /api/videos/import` with JSON `{"url":"https://example.com/video.mp4"}` returns HTTP 202 and `{ "id": "...", "status": "queued" }`. The request validates URL syntax/literal addresses only; DNS, redirects, streaming download, and media validation run in the single worker. Poll the existing `GET /api/videos/{id}` endpoint. `media_ready` indicates when the player can load; importing an unsupported host or failing download never silently falls back to fetching an internal address.

## YouTube: Transcribe from source

1. Open **YouTube**, then choose **Transcribe from source**. Paste a valid `https://www.youtube.com/watch?v=VIDEO_ID` or `https://youtu.be/VIDEO_ID` link.
2. Select **Upload MP4** and choose the matching file, or select **Direct MP4 URL** and enter a public HTTPS URL to the source file. A YouTube watch page is not a source MP4 URL. Only MP4 is supported; audio-only files, SRT/VTT, and subtitle-track selection are not needed.
3. Use the **same version** of the video as YouTube. A trimmed intro, different edit, or changed duration can shift every timestamp; HanziReel does not automatically align different edits.
4. Click **Transcribe & Translate**. The existing background worker downloads a URL source if necessary, validates and extracts the MP4, transcribes Mandarin with Faster-Whisper, generates tone-marked pinyin, and translates into English with Qwen/Ollama. Upload size/duration limits and direct-link timeout, DNS, redirect, and private-address restrictions apply unchanged. Duplicate submissions are disabled while the request is pending.
5. Watch the YouTube embed in the existing result panel. Click transcript rows to seek, replay segments, edit text, or export TXT/SRT. Download/transcription failures use **Retry processing**; incomplete translations use **Retry translation** with saved transcripts and manual corrections preserved. Neither path requires connecting Google.

This workflow uses your supplied media for transcription and the official YouTube IFrame API for playback. It does not download media from YouTube. Google OAuth and the Data API settings below apply only to **Import subtitles**, which remains available beside this workflow.

API clients can add an optional `youtube_url` multipart field to `POST /api/videos`, or JSON `{"url":"https://example.com/video.mp4","youtube_url":"https://youtu.be/VIDEO_ID"}` to `POST /api/videos/import`. Omitting that field preserves native MP4 playback and the original API behavior. Source jobs store the validated YouTube ID with `source_type=youtube` and `processing_mode=media`; the source MP4 stays in local storage for processing/retry, while playback uses YouTube. Direct source URLs remain private to storage and are omitted from result/list responses.

Startup adds `processing_mode` without changing transcripts, translations, manual edits, timestamps, or files. Existing YouTube subtitle jobs are marked `captions`, existing MP4 jobs remain `media`, and new YouTube source jobs remain `media` on subsequent restarts. Back up `data/` with the backend stopped before updating if you need a rollback.

## YouTube Subtitle Import

The **Import subtitles** workflow uses only the official YouTube Data API for subtitles and the YouTube IFrame Player API for video playback. It never downloads YouTube video/audio, scrapes public timed-text endpoints, or runs Faster-Whisper. Subtitle timestamps and order come from the original Mandarin track; HanziReel generates phrase-aware pinyin and translates the saved segments into English with the existing Qwen/Ollama worker.

The official [`captions.download` method](https://developers.google.com/youtube/data/reference/rest/v3/captions/download) requires permission to **edit the video's captions**. Seeing a CC button on somebody else's public video does not grant that permission. If your connected account lacks access, HanziReel explains the restriction and offers Upload MP4 if you have the source file. Listing tracks can succeed even when downloading them is forbidden.

### Local setup

1. Install the updated backend requirements (`.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt` from the project root). The new dependency is the `srt` parser.
2. Keep the existing `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `GOOGLE_REDIRECT_URI` names in `backend/.env`. There is no alternative variable-name mapping. `.env.example` has placeholders only. Do not copy it over an existing `.env` or commit your real credentials.
3. In the Google Cloud Web OAuth client, register exactly `http://127.0.0.1:8000/api/youtube/oauth/callback`. Enable YouTube Data API v3 and make your account a test user if the OAuth consent app is still in testing.
4. Start the single backend process with `--env-file .env` and the frontend at port 5174 (or 5173). Open `http://127.0.0.1:5174`, **not** `localhost`: the callback and session cookie must use the same hostname. Keep Ollama and the configured Qwen model running for English translation.

### Try it with a video from your own channel

1. Choose a video managed by your Google/YouTube account that already has a serving Mandarin subtitle track. Ensure the video allows embedding and is playable by your browser/account.
2. Click **YouTube**, choose **Import subtitles**, paste either `https://www.youtube.com/watch?v=VIDEO_ID` or `https://youtu.be/VIDEO_ID`, and choose **Connect YouTube**.
3. Complete Google sign-in and consent for the requested `https://www.googleapis.com/auth/youtube.force-ssl` scope. The app requests this scope for caption access and performs no caption edits, uploads, deletes, or other YouTube mutations.
4. The callback returns to HanziReel with the input link restored. Click **Load Mandarin subtitles**, select the desired simplified/traditional/auto-generated track, then **Import & Translate**.
5. The saved job shows **Importing Mandarin subtitles**, followed by translation. Confirm Hanzi and pinyin appear while English is being processed. Click dialogue lines to seek with `seekTo()`, check automatic highlighting against `getCurrentTime()`, and use **Replay** to stop at the cue end.
6. Edit one segment, export TXT/SRT, and retry translation. Saved successful/manual translations and original timestamps are preserved. If caption access expires before import succeeds, reconnect and choose **Retry subtitle import**; already imported text needs no Google token for translation retry.
7. Restart the backend and reopen the saved job to confirm persistence. The embed remains a YouTube player; MP4 jobs, including older records, still use the native video player. A private/non-embeddable/unavailable video may show a player-access error even when its transcript was imported successfully.

### Sessions and privacy

OAuth state is random, bound to an HttpOnly/SameSite=Lax browser session, expires after ten minutes, and is consumed once. PKCE is used for code exchange. Return origins are allowlisted; the callback query is removed from access logs and never forwarded to the frontend. Access and refresh tokens remain only in server memory, associated with the opaque browser session. They are not in JavaScript storage, API responses, SQLite, exported files, or `.env`. Token refresh occurs server-side. Sessions expire after 24 hours; restarting the backend clears connections, so reconnect when importing more captions. **Disconnect YouTube** forgets the local credentials; it does not revoke Google-side app permissions.

The input video link may be kept in browser sessionStorage and the temporary server session solely to restore it after consent. YouTube jobs persist the video ID, selected caption ID, and an opaque session lookup hash, plus the normal segments/edits. The migration defaults pre-existing jobs to `source_type=mp4` and does not change their media, language, timestamps, or corrections. No secrets or downloaded media are added to version control.

Routes: `/api/youtube/status`, `/api/youtube/oauth/start`, `/api/youtube/oauth/callback`, `/api/youtube/captions`, `/api/youtube/import`, and `/api/youtube/disconnect`. Imports return HTTP 202 and reuse the existing job detail/retry/export routes. SRT is requested with `tfmt=srt` and **without** `tlang`, so translation is performed locally rather than by YouTube. The existing duration limit also bounds subtitle timestamps.

## Existing Indonesian translations

Stop the old backend before updating, and make a backup of `data/` with the backend stopped if you need a rollback. Startup automatically migrates the original SQLite schema by adding `videos.translation_language`. Existing videos are marked `id` because the original MVP always targeted Indonesian; new videos default to `en`. Migration is transactional and repeatable. Segment text, manual edits, pinyin, order, revisions, media, and timestamps are preserved. Old saved error messages are replaced with English diagnostics.

The historical `segments.translation_id` field is retained for database/API compatibility; it contains **translation text**, not a segment ID or language code. Language belongs to the video/job. The worker prompt, transcript/editor labels, progress, export options, TXT header, and download filename all follow this metadata. Existing Indonesian content remains labelled **Indonesian**, and its retries continue translating into Indonesian without overwriting edited or completed rows.

There is no language picker or endpoint to create new Indonesian jobs in this release. The small target-name/prompt registry supports legacy Indonesian jobs and can be extended later. No automatic Indonesian-to-English conversion is performed.

For API clients, use `kind=txt`, `kind=srt-hanzi`, or the language-neutral `kind=srt-translation`. The old `kind=srt-id` alias remains valid for Indonesian videos; `kind=srt-en` is valid for English videos. A mismatched alias returns HTTP 400 to prevent an incorrect language label. Responses also include `Content-Language`.

## Tests and verification

```powershell
cd C:\Kuliah\Project\HanziReel\Code\backend
..\.venv\Scripts\python.exe -m pytest -q
cd ..\frontend
npm test
npm run build
# With the dev server running and Google Chrome installed:
npm run test:e2e
# If the frontend is running on port 5174:
$env:PLAYWRIGHT_BASE_URL="http://127.0.0.1:5174"
npm run test:e2e
```

Backend tests cover ID mapping (including reversed/duplicate IDs), phrase pinyin, millisecond SRT timing, edits versus model responses, failed-batch retry, unavailable Ollama, persistence, byte-range video, migration of the original schema, and English upload-to-export processing with **mocked ASR/Ollama**. The real MP4 validation/extraction test requires the npm FFmpeg/FFprobe dev dependencies and bundled demo clip. Frontend tests cover segment boundaries, gaps, and language labels. Browser tests cover playback, demo English TXT/SRT downloads, mobile layout, and English/legacy Indonesian editor/retry labels with API fixtures.

To verify live inference, record your own 10–20 second Mandarin clip saying `你好！今天你想做什么？我想去书店买一本书。` and save it as H.264/AAC MP4. Upload it, wait for ASR and English translation, and compare Hanzi/timestamps. Stop Ollama to verify that Hanzi stays readable; restart it and retry translation. Edit a line, restart the backend, reopen the same video, and check that corrections and TXT/SRT exports persist with the English label. See [VERIFICATION.md](VERIFICATION.md) for the checks actually run and the remaining live-inference limitations.
