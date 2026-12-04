import json
from pathlib import Path
import queue
import sqlite3
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest
from app import main as m, youtube as yt

YOUTUBE='https://youtu.be/kfXdP7nZIiE?si=example'


@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setattr(m,'DATA',tmp_path)
    monkeypatch.setattr(m,'tasks',queue.Queue())
    monkeypatch.setattr(yt,'sessions',{})
    for name in ('GOOGLE_CLIENT_ID','GOOGLE_CLIENT_SECRET','GOOGLE_REDIRECT_URI'):
        monkeypatch.delenv(name,raising=False)
    monkeypatch.setattr(yt,'download_captions',lambda *a,**kw:pytest.fail('Media transcription must not use captions/OAuth'))
    monkeypatch.setattr(yt,'session',lambda *a,**kw:pytest.fail('Media transcription must not require a Google session'))
    m.init_db()
    return TestClient(m.app)


def media_fixture(monkeypatch):
    root=Path(__file__).resolve().parents[2]
    video=root/'frontend/public/demo.mp4'
    ffmpeg=root/'frontend/node_modules/ffmpeg-static/ffmpeg.exe'
    ffprobe=root/'frontend/node_modules/ffprobe-static/bin/win32/x64/ffprobe.exe'
    if not all(p.exists() for p in (video,ffmpeg,ffprobe)):
        pytest.skip('Install frontend dev dependencies for real MP4 validation/extraction')
    monkeypatch.setattr(m,'FFMPEG',str(ffmpeg))
    monkeypatch.setattr(m,'FFPROBE',str(ffprobe))
    calls=[]
    def transcribe(*args,**kwargs):
        calls.append(kwargs)
        return iter([SimpleNamespace(text='你好',start=1.25,end=2.345),SimpleNamespace(text='谢谢',start=4,end=5)]),None
    monkeypatch.setattr(m,'whisper_model',SimpleNamespace(transcribe=transcribe))
    monkeypatch.setattr(m,'request_translations',lambda batch,language:{s['id']:'Hello' if s['hanzi']=='你好' else 'Thank you' for s in batch})
    return video,calls


def assert_source_result(client,ident):
    result=client.get('/api/videos/'+ident).json()
    assert result['source_type']=='youtube' and result['processing_mode']=='media'
    assert result['youtube_video_id']=='kfXdP7nZIiE' and result['translation_language']=='en'
    assert result['status']=='ready' and result['media_ready']
    assert [(s['start_ms'],s['end_ms'],s['hanzi'],s['translation_id']) for s in result['segments']]==[(1250,2345,'你好','Hello'),(4000,5000,'谢谢','Thank you')]
    assert result['segments'][0]['units'][0]['pinyin']=='nǐ'
    assert not m.get_video(ident)['youtube_session_key'] and not m.get_video(ident)['youtube_caption_id']
    assert client.get(f'/api/videos/{ident}/media').status_code==400
    export=client.get(f'/api/videos/{ident}/export?kind=srt-translation')
    assert export.status_code==200 and '00:00:01,250 --> 00:00:02,345' in export.text
    assert 'Translation language: English (en)' in client.get(f'/api/videos/{ident}/export?kind=txt').text
    assert not list(m.DATA.glob('*.part')) and not list(m.DATA.glob('*.wav'))
    return result


def test_source_upload_uses_shared_pipeline_without_google(client,monkeypatch):
    video,calls=media_fixture(monkeypatch)
    created=client.post('/api/videos',data={'youtube_url':YOUTUBE},files={'file':('same-version.mp4',video.read_bytes(),'video/mp4')})
    assert created.status_code==201 and not calls
    ident=created.json()['id']
    assert m.get_video(ident)['status']=='queued'
    m.process(*m.tasks.get_nowait())
    result=assert_source_result(client,ident)
    assert calls==[{'language':'zh','beam_size':5}]
    first=result['segments'][0]
    client.patch(f"/api/videos/{ident}/segments/{first['id']}",json={'hanzi':first['hanzi'],'translation_id':'My correction'})
    m.init_db()  # Repeated migration must not reclassify this job as captions.
    assert m.get_video(ident)['processing_mode']=='media'
    monkeypatch.setattr(m,'command',lambda *a,**kw:pytest.fail('Retry must not re-extract source audio'))
    assert client.post(f'/api/videos/{ident}/retry?translation_only=true').status_code==200
    m.process(*m.tasks.get_nowait())
    assert m.segments_for(ident)[0]['translation_id']=='My correction'
    assert len(calls)==1


def test_source_url_download_and_transcription_without_google(client,monkeypatch):
    from test_downloads import fake_network,FakeResponse
    video,calls=media_fixture(monkeypatch)
    downloads=fake_network(monkeypatch,[FakeResponse(chunks=[video.read_bytes()])])
    created=client.post('/api/videos/import',json={'url':'https://example.com/source?token=a%2Fb','youtube_url':YOUTUBE})
    assert created.status_code==202 and not downloads
    ident=created.json()['id']
    states=[]
    original=m.status
    monkeypatch.setattr(m,'status',lambda id,state,error='':(states.append(state),original(id,state,error))[-1])
    m.process(*m.tasks.get_nowait())
    assert states==['downloading','extracting','transcribing','translating','ready']
    assert_source_result(client,ident)
    assert downloads[0]['target']=='/source?token=a%2Fb'
    assert len(calls)==1


def test_source_processing_retry_needs_no_google_connection(client,monkeypatch):
    created=client.post('/api/videos/import',json={'url':'https://example.com/source.mp4','youtube_url':YOUTUBE})
    ident=created.json()['id']
    attempts=[]
    def download(url,path,*args):
        attempts.append(url)
        path.write_bytes(b'fixture')
        if len(attempts)==1:raise ValueError('Source download failed. Retry processing.')
    monkeypatch.setattr(m,'download_video',download)
    monkeypatch.setattr(m,'probe',lambda *a:16)
    monkeypatch.setattr(m,'command',lambda *a,**kw:'')
    monkeypatch.setattr(m,'whisper_model',SimpleNamespace(transcribe=lambda *a,**kw:([SimpleNamespace(text='你好',start=0,end=1)],None)))
    monkeypatch.setattr(m,'request_translations',lambda batch,language:{s['id']:'Hello' for s in batch})
    m.process(*m.tasks.get_nowait())
    assert m.get_video(ident)['status']=='error' and not list(m.DATA.glob('*.part'))
    assert client.post(f'/api/videos/{ident}/retry').status_code==200
    m.process(*m.tasks.get_nowait())
    assert m.get_video(ident)['status']=='ready' and len(attempts)==2


@pytest.mark.parametrize('youtube_url',['https://example.com/video','https://youtu.be/bad',''])
def test_invalid_youtube_link_rejects_file_and_url_jobs(client,youtube_url):
    assert client.post('/api/videos',data={'youtube_url':youtube_url},files={'file':('source.mp4',b'bad')}).status_code==400
    assert client.post('/api/videos/import',json={'url':'https://example.com/source.mp4','youtube_url':youtube_url}).status_code in (400,422)
    assert client.get('/api/videos').json()==[]
    assert not list(m.DATA.glob('*.mp4'))


def test_internal_source_addresses_remain_blocked(client,monkeypatch):
    from test_downloads import fake_network
    assert client.post('/api/videos/import',json={'url':'https://127.0.0.1/source.mp4','youtube_url':YOUTUBE}).status_code==400
    connections=fake_network(monkeypatch,[],['192.168.1.1'])
    ident=client.post('/api/videos/import',json={'url':'https://example.com/source.mp4','youtube_url':YOUTUBE}).json()['id']
    m.process(*m.tasks.get_nowait())
    assert m.get_video(ident)['status']=='error'
    assert 'private or internal' in m.get_video(ident)['error']
    assert not connections and not list(m.DATA.glob('*.part'))


def test_source_file_validation_and_limit_are_shared(client,monkeypatch):
    assert client.post('/api/videos',data={'youtube_url':YOUTUBE},files={'file':('captions.srt',b'not media')}).status_code==400
    monkeypatch.setattr(m,'MAX_BYTES',2)
    assert client.post('/api/videos',data={'youtube_url':YOUTUBE},files={'file':('large.mp4',b'123')}).status_code==400
    assert not list(m.DATA.glob('*.mp4'))
    assert client.get('/api/videos').json()==[]


def test_preexisting_youtube_jobs_migrate_to_captions_once(client):
    # Reproduce the schema immediately before the new processing_mode column.
    with m.db() as c:
        c.execute('ALTER TABLE videos DROP COLUMN processing_mode')
        c.execute("INSERT INTO videos(id,name,path,duration,status,source_type,youtube_video_id) VALUES ('old-yt','YouTube','',1,'ready','youtube','kfXdP7nZIiE')")
        c.execute("INSERT INTO videos(id,name,path,duration,status) VALUES ('old-mp4','Old MP4','source.mp4',1,'ready')")
    m.init_db()
    assert m.get_video('old-yt')['processing_mode']=='captions'
    assert m.get_video('old-mp4')['processing_mode']=='media'
    with m.db() as c:
        c.execute("INSERT INTO videos(id,name,path,duration,status,source_type,youtube_video_id) VALUES ('new-yt','YouTube source','source.mp4',1,'ready','youtube','kfXdP7nZIiE')")
    m.init_db()
    assert m.get_video('new-yt')['processing_mode']=='media'
