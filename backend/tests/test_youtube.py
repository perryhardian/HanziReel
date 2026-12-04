import json
import logging
import queue
import time
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
import httpx
import pytest
from app import main as m, youtube as yt

VIDEO = 'kfXdP7nZIiE'
URL = 'https://youtu.be/' + VIDEO + '?si=example'
SRT = '7\n00:00:01,250 --> 00:00:02,345\n<i>你好</i>\n\n3\n00:00:02,000 --> 00:00:04,567\n谢谢\n大家\n'


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(m, 'DATA', tmp_path)
    monkeypatch.setattr(m, 'tasks', queue.Queue())
    monkeypatch.setattr(yt, 'sessions', {})
    monkeypatch.setenv('GOOGLE_CLIENT_ID', 'test-client-id')
    monkeypatch.setenv('GOOGLE_CLIENT_SECRET', 'placeholder-test-secret')
    monkeypatch.setenv('GOOGLE_REDIRECT_URI', yt.CALLBACK)
    m.init_db()
    return TestClient(m.app)


def connected(client):
    client.get('/api/youtube/status')
    key, item, _ = yt.session(client.cookies.get(yt.COOKIE))
    item['token'] = {'access_token':'placeholder-access', 'refresh_token':'placeholder-refresh', 'expires_at':time.time()+3600}
    return key, item


def mock_google(monkeypatch, handler):
    original = httpx.Client
    monkeypatch.setattr(yt.httpx, 'Client', lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs))


def tracks():
    return {'items':[
        {'id':'cn', 'snippet':{'videoId':VIDEO, 'language':'zh-Hans', 'name':'Simplified', 'status':'serving'}},
        {'id':'tw', 'snippet':{'videoId':VIDEO, 'language':'zh-TW', 'name':'Traditional', 'trackKind':'ASR'}},
        {'id':'en', 'snippet':{'videoId':VIDEO, 'language':'en'}},
        {'id':'yue', 'snippet':{'videoId':VIDEO, 'language':'zh-yue'}},
        {'id':'failed', 'snippet':{'videoId':VIDEO, 'language':'zh', 'status':'failed'}}]}


@pytest.mark.parametrize('url', [URL, 'https://youtube.com/watch?v='+VIDEO,
    'https://www.youtube.com/watch?v='+VIDEO+'&t=3', 'https://m.youtube.com/watch?v='+VIDEO])
def test_supported_video_links(url):
    assert yt.video_id(url) == VIDEO


@pytest.mark.parametrize('url', ['http://youtu.be/'+VIDEO, 'https://youtu.be/short',
    'https://youtube.com.evil.example/watch?v='+VIDEO, 'https://youtube.com/watch?v='+VIDEO+'&v=other',
    'https://youtube.com/shorts/'+VIDEO, 'https://user@youtube.com/watch?v='+VIDEO,
    'https://youtube.com:9000/watch?v='+VIDEO, 'https://youtu.be/'+VIDEO+'/extra'])
def test_invalid_video_links(url):
    with pytest.raises(yt.YouTubeError):
        yt.video_id(url)


def test_status_has_no_tokens_and_cookie_is_http_only(client):
    response = client.get('/api/youtube/status')
    assert response.json()['configured'] and not response.json()['connected']
    assert 'HttpOnly' in response.headers['set-cookie'] and 'SameSite=lax' in response.headers['set-cookie']
    assert response.headers['cache-control'] == 'no-store'
    connected(client)
    assert client.get('/api/youtube/status').json()['connected']
    assert 'placeholder-access' not in client.get('/api/youtube/status').text


def test_invalid_state_never_exchanges_code(client, monkeypatch):
    calls=[]
    monkeypatch.setattr(yt, 'complete_oauth', lambda *a:calls.append(a))
    client.get('/api/youtube/status')
    client.get('/api/youtube/oauth/start', params={'url':URL}, follow_redirects=False)
    response = client.get('/api/youtube/oauth/callback', params={'state':'wrong', 'code':'placeholder-code'})
    assert response.status_code == 400 and 'state' in response.json()['detail']
    assert not calls


def test_oauth_state_is_one_use_and_link_is_restored(client, monkeypatch):
    requests=[]
    def handler(request):
        requests.append(request)
        form=parse_qs(request.content.decode())
        assert form['redirect_uri'] == [yt.CALLBACK]
        assert form['client_secret'] == ['placeholder-test-secret']
        assert form['code_verifier']
        return httpx.Response(200,json={'access_token':'placeholder-access','refresh_token':'placeholder-refresh','expires_in':3600,'scope':yt.SCOPE})
    mock_google(monkeypatch, handler)
    start=client.get('/api/youtube/oauth/start',params={'url':URL,'return_origin':'http://127.0.0.1:5174'},follow_redirects=False)
    query=parse_qs(urlsplit(start.headers['location']).query)
    assert query['scope']==[yt.SCOPE] and query['code_challenge_method']==['S256']
    assert 'client_secret' not in query
    callback={'state':query['state'][0],'code':'placeholder-code'}
    result=client.get('/api/youtube/oauth/callback',params=callback,follow_redirects=False)
    assert result.status_code==303 and result.headers['location']=='http://127.0.0.1:5174/?youtube=connected'
    assert 'placeholder-access' not in result.text
    status=client.get('/api/youtube/status').json()
    assert status['connected'] and status['pending_url']==URL
    assert client.get('/api/youtube/oauth/callback',params=callback).status_code==400
    assert len(requests)==1


def test_expired_state_and_other_session_are_rejected(client):
    start=client.get('/api/youtube/oauth/start',params={'url':URL},follow_redirects=False)
    state=parse_qs(urlsplit(start.headers['location']).query)['state'][0]
    other=TestClient(m.app)
    other.get('/api/youtube/status')
    assert other.get('/api/youtube/oauth/callback',params={'state':state,'code':'x'}).status_code==400
    _, item, _=yt.session(client.cookies.get(yt.COOKIE))
    item['state_expires']=0
    assert client.get('/api/youtube/oauth/callback',params={'state':state,'code':'x'}).status_code==400


def test_oauth_denial_returns_without_losing_link(client):
    start=client.get('/api/youtube/oauth/start',params={'url':URL},follow_redirects=False)
    state=parse_qs(urlsplit(start.headers['location']).query)['state'][0]
    response=client.get('/api/youtube/oauth/callback',params={'state':state,'error':'access_denied'},follow_redirects=False)
    assert response.status_code==303 and 'youtube=denied' in response.headers['location']
    assert client.get('/api/youtube/status').json()['pending_url']==URL


def test_no_external_return_origin_or_unconfigured_oauth(client, monkeypatch):
    assert client.get('/api/youtube/oauth/start',params={'url':URL,'return_origin':'https://evil.example'},follow_redirects=False).status_code==400
    monkeypatch.delenv('GOOGLE_CLIENT_SECRET')
    assert not client.get('/api/youtube/status').json()['configured']
    assert client.get('/api/youtube/oauth/start',params={'url':URL},follow_redirects=False).status_code==503


def test_access_log_redacts_callback_query():
    record=logging.LogRecord('uvicorn.access',20,'',0,'%s - "%s %s HTTP/%s" %d',('client','GET','/api/youtube/oauth/callback?code=secret&state=secret','1.1',303),None)
    yt.RedactOAuthQuery().filter(record)
    assert 'secret' not in record.getMessage() and '/callback' in record.getMessage()


def test_mandarin_tracks_only(client, monkeypatch):
    connected(client)
    mock_google(monkeypatch,lambda request:httpx.Response(200,json=tracks()))
    response=client.get('/api/youtube/captions',params={'url':URL})
    assert response.status_code==200
    assert [t['id'] for t in response.json()['tracks']]==['cn','tw']


def test_no_mandarin_and_permission_errors(client, monkeypatch):
    connected(client)
    mock_google(monkeypatch,lambda request:httpx.Response(200,json={'items':[]}))
    assert 'No available Mandarin' in client.get('/api/youtube/captions',params={'url':URL}).json()['detail']


@pytest.mark.parametrize('code,reason,message',[(403,'forbidden','permission to edit'),(403,'quotaExceeded','quota'),(404,'videoNotFound','unavailable'),(401,'authError','Reconnect')])
def test_specific_api_errors(client, monkeypatch, code, reason, message):
    connected(client)
    mock_google(monkeypatch,lambda request:httpx.Response(code,json={'error':{'errors':[{'reason':reason}]}}))
    response=client.get('/api/youtube/captions',params={'url':URL})
    assert message in response.json()['detail']


def test_refresh_token_stays_server_side(client, monkeypatch):
    _, item=connected(client)
    item['token']['expires_at']=0
    def handler(request):
        if request.url.host=='oauth2.googleapis.com':
            assert parse_qs(request.content.decode())['refresh_token']==['placeholder-refresh']
            return httpx.Response(200,json={'access_token':'placeholder-new','expires_in':3600})
        assert request.headers['Authorization']=='Bearer placeholder-new'
        return httpx.Response(200,json=tracks())
    mock_google(monkeypatch,handler)
    assert client.get('/api/youtube/captions',params={'url':URL}).status_code==200
    assert item['token']['refresh_token']=='placeholder-refresh'


def test_srt_order_timing_markup_and_overlap():
    rows=yt.parse_subtitles(SRT,3600)
    assert rows==[{'start_ms':1250,'end_ms':2345,'hanzi':'你好'}, {'start_ms':2000,'end_ms':4567,'hanzi':'谢谢\n大家'}]


@pytest.mark.parametrize('text',['not srt','1\n00:00:01,000 --> 00:00:00,500\n你好\n','1\n00:00:00,000 --> 00:00:05,000\n你好\n'])
def test_bad_srt_rejected(text):
    with pytest.raises(yt.YouTubeError):yt.parse_subtitles(text,4)


def test_import_reuses_segments_pinyin_translation_retry_and_export(client,monkeypatch):
    connected(client)
    calls=[]
    def handler(request):
        calls.append(request)
        if request.url.path.endswith('/captions/cn'):
            assert request.url.params['tfmt']=='srt' and 'tlang' not in request.url.params
            return httpx.Response(200,text=SRT)
        return httpx.Response(200,json=tracks())
    mock_google(monkeypatch,handler)
    assert client.get('/api/youtube/captions',params={'url':URL}).status_code==200
    before=len(calls)
    created=client.post('/api/youtube/import',json={'url':URL,'caption_id':'cn'})
    assert created.status_code==202 and len(calls)==before
    ident=created.json()['id']
    monkeypatch.setattr(m,'command',lambda *a,**kw:pytest.fail('YouTube must not run FFmpeg/Whisper'))
    monkeypatch.setattr(m,'download_video',lambda *a:pytest.fail('YouTube must not download media'))
    monkeypatch.setattr(m,'request_translations',lambda batch,language:{s['id']:'Hello' if s['hanzi']=='你好' else 'Thank you, everyone' for s in batch})
    m.process(*m.tasks.get_nowait())
    video=client.get('/api/videos/'+ident).json()
    assert video['status']=='ready' and video['source_type']=='youtube'
    assert video['youtube_video_id']==VIDEO and video['translation_language']=='en'
    assert 'youtube_session_key' not in video and 'path' not in video
    assert [(s['start_ms'],s['end_ms']) for s in video['segments']]==[(1250,2345),(2000,4567)]
    assert video['segments'][0]['units'][0]['pinyin']=='nǐ'
    assert video['segments'][1]['translation_id']=='Thank you, everyone'
    assert not list(m.DATA.glob('*.mp4')) and not list(m.DATA.glob('*.wav'))
    exported=client.get(f'/api/videos/{ident}/export?kind=srt-translation').text
    assert '00:00:01,250 --> 00:00:02,345' in exported and 'Thank you, everyone' in exported
    assert client.get(f'/api/videos/{ident}/media').status_code==400
    first=video['segments'][0]
    client.patch(f"/api/videos/{ident}/segments/{first['id']}",json={'hanzi':first['hanzi'],'translation_id':'My greeting'})
    client.post('/api/youtube/disconnect')
    m.init_db()
    assert client.post(f'/api/videos/{ident}/retry?translation_only=true').status_code==200
    m.process(*m.tasks.get_nowait())
    assert m.segments_for(ident)[0]['translation_id']=='My greeting'


def test_download_permission_error_and_reconnect_retry(client,monkeypatch):
    connected(client)
    def handler(request):
        if request.url.path.endswith('/captions/cn'):
            return httpx.Response(403,json={'error':{'errors':[{'reason':'forbidden'}]}})
        return httpx.Response(200,json=tracks())
    mock_google(monkeypatch,handler)
    client.get('/api/youtube/captions',params={'url':URL})
    ident=client.post('/api/youtube/import',json={'url':URL,'caption_id':'cn'}).json()['id']
    m.process(*m.tasks.get_nowait())
    assert m.get_video(ident)['status']=='error'
    assert 'permission to edit' in m.get_video(ident)['error']
    assert not m.segments_for(ident)
    client.post('/api/youtube/disconnect')
    assert client.post(f'/api/videos/{ident}/retry').status_code==401
    connected(client)
    assert client.post(f'/api/videos/{ident}/retry').status_code==200


def test_import_requires_listed_track_and_blocks_cross_origin(client):
    connected(client)
    assert client.post('/api/youtube/import',json={'url':URL,'caption_id':'other'}).status_code==400
    assert client.post('/api/youtube/disconnect',headers={'Origin':'https://evil.example'}).status_code==400
