# Translation retry fix verification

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
