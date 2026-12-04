from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
import uuid

from . import youtube as yt


def cookie_response(response, value):
    response.headers['Cache-Control'] = 'no-store'
    response.headers['Referrer-Policy'] = 'no-referrer'
    if value:
        response.set_cookie(yt.COOKIE, value, max_age=yt.SESSION_TTL, httponly=True, samesite='lax', path='/')
    return response


class ImportCaption(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    caption_id: str = Field(min_length=1, max_length=512)


def create_router(db, enqueue):
    router = APIRouter(prefix='/api/youtube')

    @router.get('/status')
    def connection_status(request: Request):
        _, item, cookie = yt.session(request.cookies.get(yt.COOKIE), create=True)
        return cookie_response(JSONResponse({'connected':bool(item['token']), 'configured':yt.configured(),
            'pending_url':item['pending_url'], 'error':item['oauth_error']}), cookie)

    @router.get('/oauth/start')
    def start(request: Request, url: str, return_origin: str | None = None):
        _, item, cookie = yt.session(request.cookies.get(yt.COOKIE), create=True)
        destination = yt.begin_oauth(item, url, return_origin or yt.frontend_origin())
        return cookie_response(RedirectResponse(destination, status_code=303), cookie)

    @router.get('/oauth/callback')
    def callback(request: Request, state: str = '', code: str = '', error: str = ''):
        try:
            _, item, _ = yt.session(request.cookies.get(yt.COOKIE))
        except yt.YouTubeError:
            raise yt.YouTubeError('Invalid or expired OAuth state. Return to HanziReel and connect YouTube again.') from None
        verifier, origin = yt.consume_state(item, state)
        if error or not code:
            item['oauth_error'] = 'Google authorization was cancelled or not completed. Connect YouTube to try again.'
            return cookie_response(RedirectResponse(origin+'/?youtube=denied', status_code=303), None)
        try:
            yt.complete_oauth(item, code, verifier)
        except yt.YouTubeError as exc:
            item['oauth_error'] = str(exc)
            return cookie_response(RedirectResponse(origin+'/?youtube=failed', status_code=303), None)
        return cookie_response(RedirectResponse(origin+'/?youtube=connected', status_code=303), None)

    @router.post('/disconnect')
    def disconnect(request: Request):
        yt.check_origin(request.headers.get('origin'))
        _, item, _ = yt.session(request.cookies.get(yt.COOKIE))
        with item['lock']:
            item.update(token=None, tracks={}, oauth_error='')
            item.pop('state_hash', None)
        return cookie_response(JSONResponse({'connected':False}), None)

    @router.get('/captions')
    def captions(request: Request, url: str):
        ident = yt.video_id(url)
        _, item, _ = yt.session(request.cookies.get(yt.COOKIE))
        tracks = yt.caption_tracks(item, ident)
        return cookie_response(JSONResponse({'video_id':ident, 'tracks':tracks}), None)

    @router.post('/import', status_code=202)
    def import_caption(request: Request, payload: ImportCaption):
        yt.check_origin(request.headers.get('origin'))
        ident = yt.video_id(payload.url)
        key, item, _ = yt.session(request.cookies.get(yt.COOKIE))
        if not item['token']:
            raise yt.YouTubeError('Connect YouTube before importing subtitles.', 401)
        if payload.caption_id not in {t['id'] for t in item['tracks'].get(ident, [])}:
            raise yt.YouTubeError('Load Mandarin subtitles and select an available track before importing.')
        job = uuid.uuid4().hex
        with db() as c:
            c.execute("""INSERT INTO videos(id,name,path,duration,status,translation_language,
                source_type,youtube_video_id,youtube_caption_id,youtube_session_key,processing_mode)
                VALUES (?,?,'',0,'queued','en','youtube',?,?,?,'captions')""",
                (job, f'YouTube video {ident}', ident, payload.caption_id, key))
        enqueue((job, False))
        return {'id':job, 'status':'queued'}

    return router
