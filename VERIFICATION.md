# YouTube source transcription verification

Checked on December 4, 2026 (Asia/Jakarta), on branch `codex/youtube-source-transcription`.

| Check | Result |
| --- | --- |
| Backend suite | **126 passed**, no skips |
| Frontend suite | **6 passed** |
| Chrome browser suite | **12 passed** |
| TypeScript / Vite production build | Passed |
| Real source MP4 → Whisper → Qwen → English TXT/SRT | Passed, **51 segments** |
| Real YouTube IFrame seek/highlight | Passed: clicked 35-second segment, `seekTo(35)` recorded, `getCurrentTime()` returned 35, matching row active |
| New form desktop / 390 px mobile | Reviewed; no horizontal overflow |

Commands: `..\.venv\Scripts\python.exe -m pytest -q` from `backend`; `npm test`, `npm run build`, and `$env:PLAYWRIGHT_BASE_URL='http://127.0.0.1:5174'; npm run test:e2e` from `frontend`. Local backend and Vite remain on ports 8000 and 5174. FFmpeg/FFprobe used the installed npm dev binaries; Whisper used cached `small` CPU/int8 and Ollama used installed `qwen3:4b-instruct-2507-q4_K_M`.

## Source workflow and regression tests

New backend tests exercise both optional-YouTube upload and HTTPS source paths through real FFprobe/FFmpeg with deterministic ASR/Ollama responses. They assert Mandarin (`zh`) transcription, tone-marked pinyin, English translations, exact 1,250–2,345 ms and 4,000–5,000 ms cue timing, exports, temporary-file cleanup, metadata, and no captions/OAuth calls even with Google configuration absent. They cover rejected YouTube URLs, file type/size restrictions, private source addresses/DNS, failed download cleanup, processing retry without a Google session, translation retry preserving edits without retranscription, and repeatable migration of older MP4/caption jobs. Existing redirect, timeout, downloader, upload, caption import, OAuth, persistence, and export tests remain passing.

Browser fixtures cover source file and direct URL submissions, duplicate-submit prevention, disconnected/unconfigured Google status, missing source and SRT rejection, shared results, exact seek calls, highlighting, and replay stopping at the segment end. The original MP4/demo, direct link, and authorized caption import browser tests still pass. Screenshots are `artifacts/youtube-source-desktop.png` and `artifacts/youtube-source-mobile.png`.

## Live local model and YouTube playback checks

The existing local Breakfast MP4, whose original filename identifies YouTube video `4udZXPR-EPw`, was submitted as a new source upload associated with `https://www.youtube.com/watch?v=4udZXPR-EPw`. No YouTube media was downloaded and no Google cookies, login, subtitle track, or caption import were used. Job `6dbfd5fe12b5468cafaaffd144d6e2e0` progressed through queued/transcribing/translating/ready with **51 non-empty Hanzi/pinyin/English segments**. English SRT contains 51 timestamped cues and TXT identifies English. The original saved job and segment records were compared unchanged; its source MP4 hash was unchanged. Temporary WAV was removed.

A separate Chrome check used the **real**, unmocked official IFrame API against this saved result. The source duration was 284.003255 seconds and YouTube reported 285 seconds. Clicking the transcript segment at 35 seconds invoked the real `seekTo(35)`, the player returned 35 seconds, and the expected transcript row was highlighted. The first test harness attempted to wrap `seekTo` before the IFrame ready event and failed; moving instrumentation to `onReady` made the real playback check pass, without an application code change. This checks one seek position and similar durations, not the accuracy of every cue or frame-identical edits.

Local reports and helper scripts remain ignored under `data/` (`youtube-source-live-result.json`, `youtube-source-player-result.json`). Credentials, source MP4, database, and models are not committed. Live HTTPS-source transcription for this new associated-YouTube path was tested with mocked networking/models; the shared downloader's live HTTPS-to-local-model integration is documented in the earlier phase below. Real Google consent and owned-channel caption download remain pending as described below; this feature does not require them. Model transcription/translation quality and alignment across every segment still need user review.

## Previous YouTube Subtitle Import verification

Checked on December 4, 2026 (Asia/Jakarta), on branch `feat/youtube-subtitle-import`.

| Check | Result |
| --- | --- |
| Backend suite | **117 passed**, no skips |
| Frontend suite | **6 passed** |
| Chrome browser suite | **9 passed** |
| TypeScript / Vite production build | Passed |
| Local OAuth configuration smoke check | Configured, HttpOnly session cookie, correct Google authorization host/scope/PKCE/callback, invalid state HTTP 400 |
| Existing MP4 upload and HTTPS import | Existing validation/extraction, processing, range playback, retry, and export regressions pass |

Google OAuth configuration keys were checked for presence only; their values were not printed, logged, or changed. The local redirect smoke check used the real configuration but did not follow the Google login redirect or exchange any authorization code. Callback access logs redact the query string. New `.env.example` values are placeholders and the registered public callback URL only.

Backend tests mock Google token and captions responses. They verify session-bound/expiring/one-use state, rejection of wrong-session callbacks, PKCE, consent cancellation and link restoration, server-side refresh, safe status responses, redirect-origin restrictions, and callback log redaction. YouTube URL tests cover both supported formats, malformed IDs, repeated `v` parameters, lookalike domains, credentials, and unsupported paths. Caption tests select Mandarin tracks, exclude non-Mandarin or unavailable tracks, reject unlisted selections, and report missing tracks, permission-to-edit failures, API quota, missing video/track, and revoked authorization distinctly.

The import integration test downloads an SRT fixture via a mocked official caption response (`tfmt=srt`, no `tlang`), keeps cue order and exact milliseconds (including overlapping cues), strips display markup, and saves Hanzi/pinyin/English through the normal worker. It explicitly fails if the YouTube path calls FFmpeg, media download, or Whisper. It checks exports, edits surviving translation retry, reconnect requirements when retrying a failed import, and database persistence/migration for existing MP4 jobs.

The browser fixture returns from OAuth with the input link restored, loads two Mandarin tracks, imports the selected one, and renders the YouTube source. A simulated IFrame API verifies `seekTo`, `getCurrentTime`, active-row following, and segment replay. Other browser cases exercise permission denial, invalid links before OAuth navigation, the MP4 alternative, and all pre-existing MP4/demo flows. This does **not** claim playback of a real Google-authorized video. Desktop/mobile screenshots of the disconnected-but-configured YouTube form are in `artifacts/youtube-desktop.png` and `artifacts/youtube-mobile.png`.

Regression checks exposed two issues that were fixed: the extra input option caused mobile flex wrapping overflow, and an existing download timer could report a generic disconnect if a Windows timer fired just before the monotonic deadline check. The mobile layout now stays within 390 px, and the downloader records the timer-expired signal explicitly. Original direct-link safety tests remain passing.

**Manual verification pending:** Google sign-in/consent, real `captions.list`/`captions.download` for a video in the user's managed channel, and real IFrame playback of that video. These require the user's manual Google login and an owned/manageable video with Mandarin subtitles; neither a user login nor a managed-channel video was assumed. No Google access/refresh tokens were obtained during this session. Follow the owned-channel checklist in [README.md](README.md). The import-to-English worker is covered with deterministic mocks; live Qwen translation was verified in previous phases below, not with a live OAuth-caption download in this phase.

## Previous Paste Video Link verification

Verified on December 4, 2026 (Asia/Jakarta).

| Check | Result |
| --- | --- |
| Backend suite | **84 passed**, no skips |
| Frontend suite | **4 passed** |
| Chrome browser suite | **6 passed** |
| TypeScript / Vite production build | Passed |
| Existing multipart MP4 upload | Existing real-media validation/extraction + mocked-model regression still passes |
| Live public HTTPS Mandarin MP4 → download → Faster-Whisper → Qwen English translation → export | Passed with installed local models |

The live test imported `https://raw.githubusercontent.com/tianshunhan/PMMTalk/main/videos/chinese.mp4`, a public 2,334,370-byte, 7.408-second research demo from [PMMTalk by Tianshun Han et al.](https://github.com/tianshunhan/PMMTalk). The source media is not bundled or committed; refer to the upstream repository and its license for reuse. The endpoint returned HTTP 202 immediately. Saved job `3d041134d95845808b12a94a90df349f` completed using Faster-Whisper `small` on CPU/int8 and installed `qwen3:4b-instruct-2507-q4_K_M`, producing one Mandarin segment (0–7,000 ms), tone-marked pinyin, and a non-empty English translation.

The job reached `ready`; media Range access returned HTTP 206, English SRT had one cue, TXT identified `English (en)`, and temporary WAV/partial files were removed. The saved result was also reopened in Chrome against the real backend: Mandarin/pinyin/English rendered, video time advanced after clicking the segment, its active highlight followed playback, and English SRT downloaded without browser errors. The final downloader was separately retested with a query-string version of the public URL, absolute socket deadline, and protocol-restricted FFprobe; it downloaded all 2,334,370 bytes and validated the same 7.408-second media. This verifies the complete integration with real local models, not ASR or translation quality: the small-model transcript has imperfect word recognition and can be corrected through the existing editor. Polling observed queued/extracting/transcribing/translating/ready; the short download completed between polls. Downloading-before-extraction is explicitly asserted in the worker integration test and exercised in the browser fixture.

Targeted tests cover literal internal IPv4/IPv6, IPv4-mapped/transition ranges, obfuscated loopback DNS, mixed public/private DNS answers, redirects to internal addresses, redirects whose DNS changes to an internal target, HTTPS-to-HTTP redirects, redirect limits, query preservation and extensionless MP4 content. A socket-level test checks that the connection uses the vetted IP and original TLS hostname. Tests also cover interrupted streams, declared/actual oversize, incomplete downloads, HTML/playlist/invalid media, total-deadline interruption of stalled headers, partial-file removal, restart interruption, and successful download retry on the same job. Media validation/extraction use real FFprobe/FFmpeg in the integration test; ASR/Ollama are mocked there to assert deterministic Hanzi/pinyin/English timestamps, range playback, exports, and correction protection independently of the live test.

The browser suite verifies Paste Video Link submission, disabling duplicate requests, the Downloading placeholder, transition to the existing player/transcript, playback highlighting, processing retry, English rejection messages with upload still available, and mobile layout. Existing demo replay/export and English/Indonesian editing tests still pass. Backend and Vite were run locally at ports 8000 and 5174; FFmpeg/FFprobe paths were set to the installed npm dev binaries for this session because the executables were not on PATH. These paths must be configured in `backend/.env` on a new laptop as documented in README.

The ignored `data/link-import-live-result.json` records the live model result. No source video, model, database, signed URL, or local report is committed. Network/provider availability, authentication-protected links, and model accuracy across other clips are not guaranteed. Frontend screenshots under `artifacts/` were regenerated for the new link form. No dependency changes were required.

## Previous translation retry fix verification

## Revalidation on December 4, 2026

The backend suite passed **36 tests**, the frontend suite passed **4 tests**, the Chrome browser suite passed **4 tests**, and the production build succeeded. The browser suite initially exposed a test synchronization race: the English demo label could satisfy an assertion before the selected saved video finished loading. The test now waits for the saved video's heading before checking its transcript.

HanziReel was started locally at `http://127.0.0.1:5174` with the backend at port 8000. The existing video was reopened through the frontend API proxy: status `ready`, target `en`, and all **50 segments ready with non-empty translations**. Its English SRT export returned HTTP 200 with **50 cues**. No new upload, transcription, or model inference was needed for this recheck. Updated desktop/mobile screenshots are included under `artifacts/`.

The ignored `.venv/pyvenv.cfg` still referenced a removed Codex Python runtime. Its base-runtime path was repaired to the installed Python 3.12.16 runtime, preserving installed packages; a copy of the previous configuration remains in `.venv/`. This local environment repair is not part of the commit. Ollama still lists `qwen3:4b-instruct-2507-q4_K_M` as installed.

## Original live retry verification

Verified on Windows on November 20, 2026 (Asia/Jakarta), using the installed `qwen3:4b-instruct-2507-q4_K_M` model (4-bit Q4_K_M).

| Check for this fix | Result |
| --- | --- |
| Backend suite: `..\.venv\Scripts\python.exe -m pytest -q` from `backend` | **36 passed**, no skips |
| Existing saved video `2f21871aed6f4e1ca21ce206dccb8842` | Before: 26 ready / 24 failed; after: **50 ready / 0 incomplete** |
| Previously completed translations | All 26 unchanged, including their states and revisions |
| Source segments | IDs, order, Hanzi, pinyin units, timestamps, and revisions unchanged |
| Media and upload/transcription counts | MP4 SHA-256, size, and modification time unchanged; no new videos or segment rows |
| Live English SRT export | HTTP 200, `Content-Language: en`, 50 subtitle cues |
| Working branch | `fix/translation-retry` |

The worker keeps strict whole-batch ID validation. Invalid JSON, duplicate/missing IDs, or empty translations trigger binary splitting instead of accepting partial or guessed mappings. Single-segment requests ask for one `translation` string without an ID; Python attaches the original ID. Each multi-segment node gets one attempt and each singleton at most two, bounding an eight-segment fallback tree to 23 requests. Requests disable thinking and cap output at 2,048 tokens per batch / 512 per singleton. Connection errors, missing models, service errors, and timeouts are reported separately and do not cause batch splitting.

Regression tests reproduce duplicate-ID and missing-ID batch responses, then recover through smaller batches and ID-free singleton responses. They verify the retry bound, rejection of empty/invalid singleton output, successful children surviving failed siblings, and manual edits winning during fallback. Original language-preserving retry, export, persistence, and source-timing tests also pass.

The live check used `POST /api/videos/2f21871aed6f4e1ca21ce206dccb8842/retry?translation_only=true`, without uploading media or running transcription. The real model produced invalid eight-row responses and the split fallback recovered them. An initial run filled 16 rows, then timed out on its final batch; the distinct timeout message was recorded. After loading the final output limits, a translation-only retry filled the remaining eight rows, retaining the already completed work. The before/after checks cover all 24 original failed rows across both attempts.

A local SQLite backup, before-state snapshot, and verification report are retained under ignored `data/` (`translation-retry-backup.sqlite3`, `translation-retry-before.json`, `translation-retry-result.json`). They contain user data and are not part of the commit. The final check compares every source field and completed row against the snapshot and checks the MP4 hash. No frontend code or dependencies changed; frontend/browser/build checks were not rerun for this backend-only fix. Earlier frontend results below are historical.

Live Ollama translation retry and English SRT export are now verified. A fresh upload-to-Whisper-to-export run was intentionally **not** performed for this fix; ASR accuracy and translation quality across other clips remain outside this verification.

## Previous English-default update verification

Verified on Windows on November 20, 2026 (Asia/Jakarta). The previous MVP baseline was 16 backend tests, 3 frontend tests, 2 browser tests, and a successful production build.

The verified story is: upload Mandarin MP4 → persist the English target → extract audio → save Hanzi/pinyin/timestamps → translate by segment ID → edit/retry → export with the recorded language. Original Indonesian jobs follow the same path using their migrated `id` target.

| Check | Current result |
| --- | --- |
| `..\.venv\Scripts\python.exe -m pytest -q` from `backend` | 19 passed, no skips |
| `npm test` from `frontend` | 4 passed |
| `npm run test:e2e` on Chrome | 4 passed |
| `npm run build` | TypeScript and Vite production build passed |
| API and frontend proxy `/api/config` | Both returned `default_translation_language: "en"` |
| Desktop and 390 px mobile screenshots | English interface reviewed; no horizontal overflow |

Browser command: `$env:PLAYWRIGHT_BASE_URL='http://127.0.0.1:5174'; npm run test:e2e`. The existing Vite server was reused on port 5174 and the backend was restarted on port 8000 with the updated code. Browser/server checks ran outside the sandbox to permit localhost access. The default browser-test URL remains port 5173 when no override is set.

## Translation and persistence coverage

- A real MP4 upload is validated by FFprobe and converted to WAV by FFmpeg. ASR returns two deterministic Mandarin segments. A mocked Ollama response returns English translations **in reverse ID order**; the test verifies the English prompt, correct text-to-ID mapping, unchanged timestamps, and exact English SRT output. The TXT header, `.en.srt` filename, response language, and rejection of an Indonesian export alias are checked.
- A temporary database is created with the **original schema without language metadata**. Repeated startup migration marks existing jobs Indonesian, adds an English default for new records, and preserves all segment fields byte-for-byte. Completed Indonesian translations and manually edited content survive migration and retries. Old incomplete/error/interrupted diagnostics become English.
- Retrying the migrated Indonesian job sends an Indonesian prompt and only the failed segment ID. The test checks that successful/manual rows remain unchanged, pinyin and timing survive, TXT identifies `Indonesian (id)`, and SRT uses `.id.srt`. An English export alias is rejected for that job.
- Retrying an English job sends an English prompt for its missing segment and preserves its manually edited translation.
- Existing coverage still checks duplicate/missing/invalid IDs, failed batches retaining earlier results, model-response/edit races, stale translations after Hanzi edits, phrase pinyin, SRT milliseconds, restart persistence, byte-range 206 seek responses, invalid/oversized/no-audio media, and simulated unavailable Ollama.

## Browser and interface coverage

- The page language is `en`; demo headings, translation column, controls, and export labels are English. The demo contains English translations, Hanzi, and pinyin.
- Actual demo playback advances after clicking a line. Boundary highlighting, segment replay stopping at four seconds, and disabling follow mode are verified.
- Demo downloads include Hanzi SRT plus English TXT/SRT. Tests read downloaded English text, check the TXT language header, and verify `.zh.srt`, `.en.txt`, and `.en.srt` filenames.
- English and legacy Indonesian saved-video browser fixtures exercise the transcript language label, translation `lang` attribute, editor value and save, retry request, and corresponding export option. The Indonesian fixture displays the legacy notice and has no English SRT option. These two tests mock API responses; actual SQLite migration/retry/export behavior is tested separately in the backend suite.
- Updated screenshots are saved as `artifacts/desktop.png` and `artifacts/mobile.png`; both were visually inspected. No interface redesign or language picker was added.

## Limits at the time of the English-default update

At that earlier stage, Faster-Whisper was not installed in the test virtualenv, no cached Whisper model was found in the standard Hugging Face location, the `ollama` command was unavailable on PATH, and `http://127.0.0.1:11434/api/tags` was unreachable. No live inference was run or model downloaded during that update. The bundled CC0 demo has synthetic tones and animation **without speech**; it is not a Mandarin ASR test clip. The live retry results above supersede the earlier Ollama availability limitation.

The earlier update verified English targeting and segment mapping with mocked Ollama responses. Full fresh-upload Mandarin MP4 → Whisper → Qwen → export, model-download behavior, and ASR accuracy/timing were not verified then. Follow the live-clip procedure in [README.md](README.md) for a fresh full-pipeline check.

Tests used the existing Python 3.12 virtualenv and npm FFmpeg/FFprobe dev dependencies. One existing Starlette TestClient/httpx deprecation warning remains; all assertions pass. No dependency changes were needed, and no fresh dependency audit was performed for this update.
