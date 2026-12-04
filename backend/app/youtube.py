"""Official YouTube OAuth and captions API. Credentials stay in server memory."""
import base64
import hashlib
from datetime import timedelta
from html.parser import HTMLParser
import logging
import os
import re
import secrets
import threading
import time
from urllib.parse import parse_qs, quote, urlencode, urlsplit

import httpx
import srt

SCOPE = 'https://www.googleapis.com/auth/youtube.force-ssl'
CALLBACK = 'http://127.0.0.1:8000/api/youtube/oauth/callback'
COOKIE = 'hanzireel_youtube_session'
SESSION_TTL = 24 * 3600
STATE_TTL = 600
MAX_CAPTION_BYTES = 5 * 1024 * 1024
PERMISSION_MESSAGE = ('This Google account does not have permission to edit this video’s captions. '
    'Public CC visibility does not grant caption download permission through the official API. '
    'Connect the account that manages the video, or use Upload MP4 if you have the source file.')
sessions = {}
sessions_lock = threading.RLock()


class YouTubeError(ValueError):
    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.status_code = status_code


class RedactOAuthQuery(logging.Filter):
    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args) >= 3:
            args = list(record.args)
            if isinstance(args[2], str) and args[2].startswith('/api/youtube/oauth/callback'):
                args[2] = '/api/youtube/oauth/callback'
                record.args = tuple(args)
        return True


def configure_logging():
    logger = logging.getLogger('uvicorn.access')
    if not any(isinstance(f, RedactOAuthQuery) for f in logger.filters):
        logger.addFilter(RedactOAuthQuery())


def config():
    return {name: os.getenv(name, '').strip() for name in
            ('GOOGLE_CLIENT_ID', 'GOOGLE_CLIENT_SECRET', 'GOOGLE_REDIRECT_URI')}


def configured():
    values = config()
    return all(values.values()) and values['GOOGLE_REDIRECT_URI'] == CALLBACK


def video_id(value):
    try:
        url = urlsplit(value.strip())
        if (url.scheme != 'https' or url.username is not None or url.password is not None
                or url.port not in (None, 443)):
            raise ValueError()
        if url.hostname == 'youtu.be':
            ident = url.path.removeprefix('/')
        elif url.hostname in ('youtube.com', 'www.youtube.com', 'm.youtube.com') and url.path == '/watch':
            values = parse_qs(url.query).get('v', [])
            if len(values) != 1:
                raise ValueError()
            ident = values[0]
        else:
            raise ValueError()
        if not re.fullmatch(r'[A-Za-z0-9_-]{11}', ident):
            raise ValueError()
        return ident
    except (ValueError, AttributeError):
        raise YouTubeError('Enter a valid HTTPS youtube.com/watch?v=… or youtu.be/… video link.') from None


def frontend_origin(value=None):
    default = os.getenv('FRONTEND_URL', 'http://127.0.0.1:5174').rstrip('/')
    allowed = {default, 'http://127.0.0.1:5173', 'http://127.0.0.1:5174'}
    if value is None:
        return default
    if value not in allowed:
        raise YouTubeError('The return address is not an allowed HanziReel frontend.')
    return value


def check_origin(origin):
    if origin is not None:
        frontend_origin(origin)


def session(cookie=None, create=False):
    key = hashlib.sha256(cookie.encode()).hexdigest() if cookie else ''
    with sessions_lock:
        for old in list(sessions):
            if sessions[old]['session_expires'] < time.time():
                del sessions[old]
        if key in sessions:
            return key, sessions[key], None
        if not create:
            raise YouTubeError('Connect YouTube to import captions from a video you manage.', 401)
        if len(sessions) >= 512:
            raise YouTubeError('Too many YouTube sessions are open. Restart the local backend to clear unused sessions.', 503)
        value = secrets.token_urlsafe(32)
        key = hashlib.sha256(value.encode()).hexdigest()
        item = {'session_expires': time.time() + SESSION_TTL, 'token': None,
                'tracks': {}, 'lock': threading.RLock(), 'pending_url': '', 'oauth_error': ''}
        sessions[key] = item
        return key, item, value


def session_by_key(key):
    with sessions_lock:
        item = sessions.get(key)
        if item is None or item['session_expires'] < time.time():
            raise YouTubeError('Your YouTube session expired. Reconnect YouTube and retry importing captions.', 401)
        return item


def begin_oauth(item, url, origin):
    if not configured():
        raise YouTubeError('YouTube OAuth is not configured. Set GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, and the registered GOOGLE_REDIRECT_URI.', 503)
    video_id(url)
    origin = frontend_origin(origin)
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    with item['lock']:
        item.update(state_hash=hashlib.sha256(state.encode()).hexdigest(), state_expires=time.time()+STATE_TTL,
                    verifier=verifier, pending_url=url, origin=origin, oauth_error='')
    return 'https://accounts.google.com/o/oauth2/v2/auth?' + urlencode({
        'client_id': config()['GOOGLE_CLIENT_ID'], 'redirect_uri': CALLBACK,
        'response_type':'code', 'scope':SCOPE, 'access_type':'offline', 'prompt':'consent',
        'state':state, 'code_challenge':challenge, 'code_challenge_method':'S256'})


def consume_state(item, state):
    with item['lock']:
        expected = item.get('state_hash', '')
        valid = (bool(expected) and time.time() < item.get('state_expires', 0)
                 and secrets.compare_digest(expected, hashlib.sha256(state.encode()).hexdigest()))
        if not valid:
            raise YouTubeError('Invalid or expired OAuth state. Return to HanziReel and connect YouTube again.')
        item.pop('state_hash', None)
        return item.pop('verifier'), item['origin']


def token_request(data):
    values = config()
    try:
        with httpx.Client(timeout=30, follow_redirects=False) as client:
            response = client.post('https://oauth2.googleapis.com/token', data={
                **data, 'client_id':values['GOOGLE_CLIENT_ID'], 'client_secret':values['GOOGLE_CLIENT_SECRET']})
        if response.status_code != 200:
            raise YouTubeError('Google authorization failed or expired. Connect YouTube again and grant caption access.', 401)
        token = response.json()
        if not isinstance(token.get('access_token'), str) or not token['access_token']:
            raise ValueError()
        if SCOPE not in token.get('scope', SCOPE).split():
            raise YouTubeError('YouTube caption access was not granted. Reconnect and allow the requested permission.', 401)
        token['expires_at'] = time.time() + max(0, int(token.get('expires_in', 3600)))
        return token
    except YouTubeError:
        raise
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        raise YouTubeError('Could not complete Google authorization. Check the connection and reconnect YouTube.', 502) from None


def complete_oauth(item, code, verifier):
    token = token_request({'code':code, 'code_verifier':verifier, 'grant_type':'authorization_code', 'redirect_uri':CALLBACK})
    with item['lock']:
        item['token'] = token
        item['oauth_error'] = ''


def access_token(item):
    with item['lock']:
        token = item.get('token')
        if not token:
            raise YouTubeError('Connect YouTube before importing captions.', 401)
        if token['expires_at'] <= time.time()+30:
            if not token.get('refresh_token'):
                item['token'] = None
                raise YouTubeError('YouTube authorization expired. Reconnect YouTube.', 401)
            try:
                updated = token_request({'grant_type':'refresh_token', 'refresh_token':token['refresh_token']})
            except YouTubeError:
                item['token'] = None
                raise
            updated.setdefault('refresh_token', token['refresh_token'])
            item['token'] = updated
            token = updated
        return token['access_token']


def api_response_error(response, item):
    if response.status_code == 401:
        item['token'] = None
        raise YouTubeError('YouTube authorization expired or was revoked. Reconnect YouTube.', 401)
    if response.status_code == 403:
        try:
            reasons = {e.get('reason') for e in response.json().get('error', {}).get('errors', [])}
        except (ValueError, TypeError, AttributeError):
            reasons = set()
        if reasons & {'quotaExceeded', 'dailyLimitExceeded', 'rateLimitExceeded'}:
            raise YouTubeError('YouTube API quota or rate limit reached. Try again later.', 429)
        raise YouTubeError(PERMISSION_MESSAGE, 403)
    if response.status_code == 404:
        raise YouTubeError('The video or subtitle track is unavailable to this account. Check the link and channel access.', 404)
    raise YouTubeError('YouTube could not provide the selected subtitles. Try another Mandarin track or use Upload MP4.', 502)


def google_get(item, path, params, raw=False):
    token = access_token(item)
    try:
        with httpx.Client(timeout=30, follow_redirects=False) as client:
            with client.stream('GET', 'https://www.googleapis.com/youtube/v3/' + path,
                               params=params, headers={'Authorization':'Bearer '+token}) as response:
                if response.status_code != 200:
                    response.read()
                    api_response_error(response, item)
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > MAX_CAPTION_BYTES:
                        raise YouTubeError('The subtitle response is too large. Choose a shorter track or use Upload MP4.')
        if raw:
            return data.decode('utf-8-sig')
        import json
        return json.loads(data)
    except YouTubeError:
        raise
    except (httpx.HTTPError, ValueError, UnicodeError):
        raise YouTubeError('Could not read YouTube subtitles. Check your connection and retry.', 502) from None


def mandarin(language):
    parts = language.lower().replace('_', '-').split('-')
    return parts[0] in ('zh', 'cmn') and not set(parts) & {'yue', 'wuu', 'nan', 'hak'}


def caption_tracks(item, ident):
    data = google_get(item, 'captions', {'part':'snippet', 'videoId':ident})
    if not isinstance(data, dict) or not isinstance(data.get('items', []), list):
        raise YouTubeError('YouTube returned invalid subtitle metadata. Please retry.', 502)
    tracks = []
    for entry in data.get('items', []):
        if not isinstance(entry, dict):
            continue
        snippet = entry.get('snippet', {})
        if not isinstance(snippet, dict) or not isinstance(snippet.get('language'), str) or not isinstance(entry.get('id'), str):
            continue
        if (snippet.get('videoId') == ident and mandarin(snippet['language'])
                and snippet.get('status', 'serving') == 'serving'):
            tracks.append({'id':entry['id'], 'language':snippet['language'],
                'name':snippet.get('name') or 'Mandarin', 'auto_generated':snippet.get('trackKind') == 'ASR',
                'draft':bool(snippet.get('isDraft'))})
    item['tracks'][ident] = tracks
    if not tracks:
        raise YouTubeError('No available Mandarin subtitle tracks were found for this video and account. Use Upload MP4 if you have the source file.', 404)
    return tracks


class SubtitleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
    def handle_data(self, data): self.parts.append(data)
    def handle_starttag(self, tag, attrs):
        if tag == 'br': self.parts.append('\n')


def parse_subtitles(text, max_seconds):
    try:
        cues = list(srt.parse(text.lstrip('\ufeff')))
    except (srt.SRTParseError, ValueError, OverflowError):
        raise YouTubeError('YouTube returned subtitles with invalid SRT timestamps. Choose another track.') from None
    if not cues or len(cues) > 10000:
        raise YouTubeError('The subtitle track is empty or has too many segments.')
    segments = []
    for cue in cues:
        start = cue.start // timedelta(milliseconds=1)
        end = cue.end // timedelta(milliseconds=1)
        parser = SubtitleText()
        parser.feed(cue.content)
        content = ''.join(parser.parts).strip()
        if start < 0 or end <= start or end > max_seconds*1000:
            raise YouTubeError(f'Subtitle timestamps are invalid or exceed the {max_seconds}-second limit.')
        if not content or len(content) > 5000:
            raise YouTubeError('The subtitle track contains an empty or oversized segment.')
        segments.append({'start_ms':start, 'end_ms':end, 'hanzi':content})
    return segments


def download_captions(key, ident, caption_id, max_seconds):
    item = session_by_key(key)
    tracks = caption_tracks(item, ident)  # Recheck association/language in the worker.
    if caption_id not in {t['id'] for t in tracks}:
        raise YouTubeError('The selected Mandarin subtitle track is no longer available for this video.')
    text = google_get(item, 'captions/' + quote(caption_id, safe=''), {'tfmt':'srt'}, raw=True)
    return parse_subtitles(text, max_seconds)  # No tlang: download the original Mandarin.
