import json
import logging
import math
import os
from pathlib import Path
import queue
import sqlite3
import subprocess
import threading
import uuid
from contextlib import asynccontextmanager, contextmanager

import httpx
from fastapi import FastAPI, HTTPException, UploadFile, File, Form, Request
from fastapi.responses import FileResponse, Response, JSONResponse
from pydantic import BaseModel, Field

from .core import (ruby_units, validate_translations, validate_single_translation, export_segments,
                   DEFAULT_TRANSLATION_LANGUAGE, translation_prompt)
from .downloads import download_video, validate_url
from . import youtube as yt
from .youtube_routes import create_router

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.getenv("HANZIREEL_DATA", str(ROOT / "data"))).resolve()
DATA.mkdir(parents=True, exist_ok=True)
MAX_BYTES = int(os.getenv("MAX_UPLOAD_MB", "500")) * 1024 * 1024
MAX_SECONDS = int(os.getenv("MAX_DURATION_SECONDS", "3600"))
DOWNLOAD_TIMEOUT = float(os.getenv("DOWNLOAD_TIMEOUT_SECONDS", "300"))
FFMPEG = os.getenv("FFMPEG_PATH", "ffmpeg")
FFPROBE = os.getenv("FFPROBE_PATH", "ffprobe")
MODEL = os.getenv("OLLAMA_MODEL", "qwen3:4b-instruct-2507-q4_K_M")
OLLAMA = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
ACTIVE = ("queued", "downloading", "importing", "extracting", "transcribing", "translating")
tasks = queue.Queue()
whisper_model = None
log = logging.getLogger("hanzireel")


@contextmanager
def db():
    conn = sqlite3.connect(DATA / "hanzireel.sqlite3", timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db():
    with db() as c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS videos (
          id TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL,
          duration REAL NOT NULL, status TEXT NOT NULL, error TEXT NOT NULL DEFAULT '',
          demo INTEGER NOT NULL DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
          translation_language TEXT NOT NULL DEFAULT 'en');
        CREATE TABLE IF NOT EXISTS segments (
          id INTEGER PRIMARY KEY AUTOINCREMENT, video_id TEXT REFERENCES videos(id),
          position INTEGER NOT NULL, start_ms INTEGER NOT NULL, end_ms INTEGER NOT NULL,
          hanzi TEXT NOT NULL, units TEXT NOT NULL, translation_id TEXT NOT NULL DEFAULT '',
          translation_state TEXT NOT NULL DEFAULT 'pending', revision INTEGER NOT NULL DEFAULT 0);
        """)
        # One language per video/job. Legacy MVP jobs were always Indonesian.
        # Migrate metadata atomically without modifying text, edits, or timestamps.
        c.execute("BEGIN IMMEDIATE")
        if 'translation_language' not in {r['name'] for r in c.execute('PRAGMA table_info(videos)')}:
            c.execute("ALTER TABLE videos ADD COLUMN translation_language TEXT NOT NULL DEFAULT 'en'")
            c.execute("UPDATE videos SET translation_language='id'")
            # Old diagnostic messages were Indonesian; replace only diagnostics.
            c.execute("UPDATE videos SET error='Processing failed. Check the backend log and retry.' WHERE status='error' AND error!=''")
            c.execute("UPDATE videos SET error=? WHERE status='translation_error'", (translation_error_message(),))
        if 'source_url' not in {r['name'] for r in c.execute('PRAGMA table_info(videos)')}:
            c.execute("ALTER TABLE videos ADD COLUMN source_url TEXT NOT NULL DEFAULT ''")
        columns = {r['name'] for r in c.execute('PRAGMA table_info(videos)')}
        for name, default in [('source_type', 'mp4'), ('youtube_video_id', ''), ('youtube_caption_id', ''), ('youtube_session_key', '')]:
            if name not in columns:
                c.execute(f"ALTER TABLE videos ADD COLUMN {name} TEXT NOT NULL DEFAULT '{default}'")
        if 'processing_mode' not in columns:
            c.execute("ALTER TABLE videos ADD COLUMN processing_mode TEXT NOT NULL DEFAULT 'media'")
            # Existing YouTube jobs came exclusively from the captions API.
            c.execute("UPDATE videos SET processing_mode='captions' WHERE source_type='youtube'")
        c.execute("UPDATE videos SET status='interrupted', error='Processing was interrupted when the app stopped. Please retry.' WHERE status IN ('queued','downloading','importing','extracting','transcribing','translating','interrupted')")


def get_video(ident):
    with db() as c:
        row = c.execute("SELECT * FROM videos WHERE id=?", (ident,)).fetchone()
    if not row:
        raise HTTPException(404, "Video not found.")
    return dict(row)


def segments_for(ident):
    with db() as c:
        rows = c.execute("SELECT * FROM segments WHERE video_id=? ORDER BY position", (ident,)).fetchall()
    return [dict(s, units=json.loads(s['units'])) for s in rows]


def status(ident, state, error=""):
    with db() as c:
        c.execute("UPDATE videos SET status=?, error=? WHERE id=?", (state, error, ident))


def command(args, timeout=120):
    try:
        return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, check=True).stdout
    except FileNotFoundError:
        raise ValueError("FFmpeg/FFprobe is unavailable. Install FFmpeg or set FFMPEG_PATH and FFPROBE_PATH.")
    except subprocess.TimeoutExpired:
        raise ValueError("Media processing timed out.")
    except subprocess.CalledProcessError:
        raise ValueError("FFmpeg could not read this media. Choose a valid, undamaged MP4.")


def probe(path):
    # Untrusted media must never make FFmpeg follow network/playlist references.
    result = json.loads(command([FFPROBE, "-v", "error", "-protocol_whitelist", "file,pipe", "-f", "mov", "-show_format", "-show_streams", "-of", "json", str(path)]))
    duration = float(result.get("format", {}).get("duration", 0))
    streams = result.get("streams", [])
    formats = result.get("format", {}).get("format_name", "").split(",")
    if "mp4" not in formats or not any(s.get("codec_type") == "video" for s in streams):
        raise ValueError("The file must be an MP4 video.")
    if not any(s.get("codec_type") == "audio" for s in streams):
        raise ValueError("The video has no audio track.")
    if not math.isfinite(duration) or duration <= 0 or duration > MAX_SECONDS:
        raise ValueError(f"Duration must be greater than 0 and at most {MAX_SECONDS} seconds.")
    return duration


def translation_error_message(reason='incomplete'):
    messages = {
        'incomplete': 'Translation is incomplete. Retry the remaining segments.',
        'validation': ('Ollama responded, but the translation response could not be validated, '
                       'even after trying smaller batches. Retry the remaining segments.'),
        'connection': f'Cannot connect to Ollama at {OLLAMA}. Start Ollama, then retry translation.',
        'missing_model': f'The Ollama model {MODEL} is not available. Run `ollama pull {MODEL}`, then retry translation.',
        'timeout': 'Ollama translation timed out. Check the model load and retry the remaining segments.',
        'service': 'Ollama returned a service error. Check the backend log and retry the remaining segments.',
    }
    return messages[reason] + ' Hanzi and pinyin remain available.'


class InvalidTranslationResponse(ValueError):
    pass


def request_translations(batch, language):
    single = len(batch) == 1
    # A single request contains no model-controlled ID: Python owns that mapping.
    content = {'text': batch[0]['hanzi']} if single else [{'id': s['id'], 'text': s['hanzi']} for s in batch]
    with httpx.Client(timeout=180) as client:
        response = client.post(f"{OLLAMA}/api/chat", json={
            'model': MODEL, 'stream': False, 'format': 'json', 'think': False,
            'options': {'temperature': 0, 'num_predict': 512 if single else 2048},
            'messages': [
                {'role': 'system', 'content': translation_prompt(language, single=single)},
                {'role': 'user', 'content': json.dumps(content, ensure_ascii=False)}]})
        response.raise_for_status()
        try:
            value = json.loads(response.json()['message']['content'])
            if single:
                return {batch[0]['id']: validate_single_translation(value)}
            return validate_translations(value, [s['id'] for s in batch])
        except (ValueError, KeyError, TypeError) as exc:
            raise InvalidTranslationResponse(str(exc)) from exc


def translate(ident):
    language = get_video(ident)['translation_language']
    failures = []
    pending = [s for s in segments_for(ident) if s['translation_state'] in ('pending', 'failed', 'stale')]

    def fail(batch, reason):
        failures.append(reason)
        with db() as c:
            for s in batch:
                c.execute("UPDATE segments SET translation_state='failed' WHERE id=? AND revision=? AND translation_state IN ('pending','failed','stale')", (s['id'], s['revision']))

    def translate_batch(batch):
        # An edit during an earlier request wins, including during fallback.
        with db() as c:
            current = {r['id']: r for r in c.execute('SELECT id,revision,translation_state FROM segments WHERE video_id=?', (ident,))}
        batch = [s for s in batch if current[s['id']]['revision'] == s['revision']
                 and current[s['id']]['translation_state'] in ('pending', 'failed', 'stale')]
        if not batch:
            return
        # Each batch is attempted once; only singletons get one extra validation
        # attempt. A fully invalid 8-row tree is bounded to 23 requests total.
        for attempt in range(2 if len(batch) == 1 else 1):
            try:
                values = request_translations(batch, language)
            except InvalidTranslationResponse:
                log.warning('Translation response validation failed for segment IDs %s', [s['id'] for s in batch])
                if len(batch) > 1:
                    middle = len(batch) // 2
                    translate_batch(batch[:middle])
                    translate_batch(batch[middle:])
                    return
                if attempt == 0:
                    continue
                fail(batch, 'validation')
                return
            except httpx.TimeoutException:
                log.exception('Ollama request timed out')
                fail(batch, 'timeout')
                return
            except httpx.HTTPStatusError as exc:
                log.exception('Ollama service error')
                fail(batch, 'missing_model' if exc.response.status_code == 404 else 'service')
                return
            except httpx.RequestError:
                log.exception('Cannot connect to Ollama')
                fail(batch, 'connection')
                return
            with db() as c:
                for s in batch:
                    # Save each validated child immediately; siblings may fail.
                    c.execute("UPDATE segments SET translation_id=?, translation_state='ready' WHERE id=? AND revision=? AND translation_state IN ('pending','failed','stale')", (values[s['id']], s['id'], s['revision']))
            return

    for offset in range(0, len(pending), 8):
        translate_batch(pending[offset:offset + 8])
    remaining = any(s['translation_state'] in ('pending', 'failed', 'stale') for s in segments_for(ident))
    message = ' '.join(translation_error_message(reason) for reason in dict.fromkeys(failures)) if failures else translation_error_message()
    status(ident, 'translation_error' if remaining else 'ready', message if remaining else '')


def process(ident, only_translation):
    global whisper_model
    video = get_video(ident)
    audio = DATA / f"{ident}.wav"
    partial = DATA / f"{ident}.part"
    try:
        if video['source_type'] == 'youtube' and video['processing_mode'] == 'captions':
            if not only_translation and not segments_for(ident):
                status(ident, 'importing')
                cues = yt.download_captions(video['youtube_session_key'], video['youtube_video_id'], video['youtube_caption_id'], MAX_SECONDS)
                rows = [(ident, i, s['start_ms'], s['end_ms'], s['hanzi'], json.dumps(ruby_units(s['hanzi']), ensure_ascii=False)) for i, s in enumerate(cues)]
                with db() as c:
                    c.executemany("INSERT INTO segments(video_id,position,start_ms,end_ms,hanzi,units) VALUES (?,?,?,?,?,?)", rows)
                    c.execute('UPDATE videos SET duration=? WHERE id=?', (max(s['end_ms'] for s in cues)/1000, ident))
            status(ident, 'translating')
            translate(ident)
            return
        if not only_translation and not segments_for(ident):
            if video['source_url']:
                media_path = Path(video['path'])
                if not media_path.is_file():
                    status(ident, 'downloading')
                    download_video(video['source_url'], partial, MAX_BYTES, DOWNLOAD_TIMEOUT)
                    duration = probe(partial)
                    partial.replace(media_path)
                else:
                    duration = probe(media_path)
                with db() as c:
                    c.execute('UPDATE videos SET duration=? WHERE id=?', (duration, ident))
                video['duration'] = duration
            status(ident, "extracting")
            command([FFMPEG, "-y", "-protocol_whitelist", "file,pipe", "-f", "mov", "-i", video['path'], "-vn", "-ac", "1", "-ar", "16000", str(audio)], timeout=600)
            status(ident, "transcribing")
            if whisper_model is None:
                from faster_whisper import WhisperModel
                whisper_model = WhisperModel(os.getenv("WHISPER_MODEL", "small"), device=os.getenv("WHISPER_DEVICE", "cpu"), compute_type=os.getenv("WHISPER_COMPUTE_TYPE", "int8"))
            output, _ = whisper_model.transcribe(str(audio), language="zh", beam_size=5)
            # Save atomically: an interrupted transcription can safely restart.
            rows = []
            for seg in output:
                text = seg.text.strip()
                start = max(0, round(seg.start * 1000))
                end = min(round(video['duration'] * 1000), round(seg.end * 1000))
                if text and end > start:
                    rows.append((ident, len(rows), start, end, text, json.dumps(ruby_units(text), ensure_ascii=False)))
            if not rows:
                raise ValueError("No Mandarin speech was detected.")
            with db() as c:
                c.executemany("INSERT INTO segments(video_id,position,start_ms,end_ms,hanzi,units) VALUES (?,?,?,?,?,?)", rows)
            audio.unlink(missing_ok=True)
        status(ident, "translating")
        translate(ident)
    except yt.YouTubeError as exc:
        log.warning('YouTube subtitle import failed: %s', exc)
        status(ident, 'error', str(exc))
    except Exception as exc:
        log.exception("Processing failed")
        message = str(exc) if isinstance(exc, ValueError) else "Processing failed. Check the Faster-Whisper installation, model, and backend log, then retry."
        status(ident, "error", message)
    finally:
        audio.unlink(missing_ok=True)
        partial.unlink(missing_ok=True)


def worker():
    while True:
        task = tasks.get()
        if task is None:
            tasks.task_done()
            return
        try:
            process(*task)
        finally:
            tasks.task_done()


@asynccontextmanager
async def lifespan(app):
    yt.configure_logging()
    init_db()
    for path in DATA.glob("*.wav"):
        path.unlink(missing_ok=True)
    for path in DATA.glob('*.part'):
        path.unlink(missing_ok=True)
    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    yield
    tasks.put(None)


app = FastAPI(title="HanziReel local API", lifespan=lifespan)
app.include_router(create_router(db, lambda task: tasks.put(task)))


@app.exception_handler(yt.YouTubeError)
async def youtube_error(request: Request, exc: yt.YouTubeError):
    return JSONResponse({'detail':str(exc)}, status_code=exc.status_code, headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})


@app.get("/api/videos")
def list_videos():
    with db() as c:
        return [dict(r) for r in c.execute("SELECT id,name,duration,status,error,demo,translation_language,source_type,youtube_video_id,processing_mode FROM videos ORDER BY created_at DESC, rowid DESC")]


@app.get("/api/config")
def config():
    return {"max_upload_mb": MAX_BYTES // (1024 * 1024), "max_duration_seconds": MAX_SECONDS, "ollama_model": MODEL, "default_translation_language": DEFAULT_TRANSLATION_LANGUAGE}


@app.post("/api/videos", status_code=201)
def upload(file: UploadFile = File(...), youtube_url: str | None = Form(default=None, max_length=2048)):
    ident = uuid.uuid4().hex
    path = DATA / f"{ident}.mp4"
    try:
        youtube_ident = yt.video_id(youtube_url) if youtube_url is not None else ''
        if not file.filename or not file.filename.lower().endswith('.mp4'):
            raise ValueError('Choose an MP4 source file. Subtitle files and other media formats are not supported.')
        size = 0
        with path.open("wb") as target:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ValueError(f"Maximum file size is {MAX_BYTES // 1024 // 1024} MB.")
                target.write(chunk)
        duration = probe(path)
        with db() as c:
            c.execute("INSERT INTO videos(id,name,path,duration,status,translation_language,source_type,youtube_video_id) VALUES (?,?,?,?,'queued',?,?,?)", (ident, Path(file.filename.replace('\\', '/')).name, str(path), duration, DEFAULT_TRANSLATION_LANGUAGE, 'youtube' if youtube_ident else 'mp4', youtube_ident))
    except Exception as exc:
        path.unlink(missing_ok=True)
        if isinstance(exc, (ValueError, json.JSONDecodeError)):
            raise HTTPException(400, str(exc))
        raise
    finally:
        file.file.close()
    tasks.put((ident, False))
    return {"id": ident}


class LinkImport(BaseModel):
    url: str = Field(min_length=1, max_length=8192)
    youtube_url: str | None = Field(default=None, min_length=1, max_length=2048)


@app.post('/api/videos/import', status_code=202)
def import_video(payload: LinkImport):
    # Only syntax/literal-IP checks here. DNS and network I/O run in the worker.
    try:
        youtube_ident = yt.video_id(payload.youtube_url) if payload.youtube_url is not None else ''
        url = validate_url(payload.url.strip())
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    ident = uuid.uuid4().hex
    with db() as c:
        c.execute("INSERT INTO videos(id,name,path,duration,status,translation_language,source_url,source_type,youtube_video_id) VALUES (?,?,?,0,'queued',?,?,?,?)",
                  (ident, f'YouTube source {youtube_ident}' if youtube_ident else 'Imported video.mp4', str(DATA / f'{ident}.mp4'), DEFAULT_TRANSLATION_LANGUAGE, url, 'youtube' if youtube_ident else 'mp4', youtube_ident))
    tasks.put((ident, False))
    return {'id':ident, 'status':'queued'}


@app.get("/api/videos/{ident}")
def detail(ident: str):
    video = get_video(ident)
    path = video.pop('path')
    video['media_ready'] = video['source_type'] == 'youtube' or Path(path).is_file()
    video.pop('source_url', None)  # Signed URLs may contain access tokens.
    video.pop('youtube_session_key', None)
    return dict(video, segments=segments_for(ident))


@app.get("/api/videos/{ident}/media")
def media(ident: str):
    video = get_video(ident)
    if video['source_type'] == 'youtube':
        raise HTTPException(400, 'YouTube videos play through the embedded YouTube player.')
    path = video['path']
    if not Path(path).is_file():
        raise HTTPException(409, 'The video is not available yet. Wait for the download or retry processing.')
    return FileResponse(path, media_type="video/mp4")


@app.post("/api/videos/{ident}/retry")
def retry(ident: str, request: Request, translation_only: bool = False):
    video = get_video(ident)
    if translation_only and not segments_for(ident):
        raise HTTPException(409, "The transcript is not available yet.")
    key = None
    if video['source_type'] == 'youtube' and video['processing_mode'] == 'captions' and not translation_only and not segments_for(ident):
        yt.check_origin(request.headers.get('origin'))
        key, item, _ = yt.session(request.cookies.get(yt.COOKIE))
        if not item['token']:
            raise yt.YouTubeError('Reconnect YouTube before retrying subtitle import.', 401)
    with db() as c:
        changed = c.execute("UPDATE videos SET status='queued', error='' WHERE id=? AND status NOT IN ('queued','downloading','importing','extracting','transcribing','translating')", (ident,)).rowcount
        if changed and key:
            c.execute('UPDATE videos SET youtube_session_key=? WHERE id=?', (key, ident))
    if not changed:
        raise HTTPException(409, "This video is still being processed.")
    tasks.put((ident, translation_only))
    return {"status": "queued"}


class Edit(BaseModel):
    hanzi: str = Field(min_length=1, max_length=5000)
    translation_id: str = Field(max_length=10000)


@app.patch("/api/videos/{ident}/segments/{segment_id}")
def edit(ident: str, segment_id: int, payload: Edit):
    if not payload.hanzi.strip():
        raise HTTPException(422, "Hanzi cannot be empty.")
    with db() as c:
        row = c.execute("SELECT * FROM segments WHERE id=? AND video_id=?", (segment_id, ident)).fetchone()
        if not row:
            raise HTTPException(404, "Segment not found.")
        hanzi_changed = payload.hanzi != row['hanzi']
        translated = payload.translation_id != row['translation_id']
        state = 'edited' if translated else ('stale' if hanzi_changed else row['translation_state'])
        c.execute("UPDATE segments SET hanzi=?,units=?,translation_id=?,translation_state=?,revision=revision+1 WHERE id=?", (payload.hanzi, json.dumps(ruby_units(payload.hanzi), ensure_ascii=False), payload.translation_id, state, segment_id))
    return {"saved": True}


@app.get("/api/videos/{ident}/export")
def export(ident: str, kind: str = "txt"):
    language = get_video(ident)['translation_language']
    if kind not in ('txt', 'srt-hanzi', 'srt-translation', 'srt-en', 'srt-id'):
        raise HTTPException(400, "Unknown export format.")
    if kind in ('srt-en', 'srt-id') and kind != f'srt-{language}':
        raise HTTPException(400, "This export language does not match the video's recorded translation language.")
    export_language = 'zh' if kind == 'srt-hanzi' else language
    filename = f'hanzireel.{export_language}.{"txt" if kind == "txt" else "srt"}'
    return Response(export_segments(segments_for(ident), kind, language), media_type="text/plain; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{filename}"', "Content-Language": export_language})
