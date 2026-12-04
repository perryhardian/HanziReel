import json
from pathlib import Path
import queue
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest
from app import main as m, downloads as d


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(m, 'DATA', tmp_path)
    monkeypatch.setattr(m, 'tasks', queue.Queue())
    m.init_db()
    return TestClient(m.app)


def test_link_job_is_immediate_and_reuses_real_media_pipeline(client, monkeypatch):
    from test_downloads import fake_network, FakeResponse
    root=Path(__file__).resolve().parents[2]
    fixture=root/'frontend/public/demo.mp4'
    ffmpeg=root/'frontend/node_modules/ffmpeg-static/ffmpeg.exe'
    ffprobe=root/'frontend/node_modules/ffprobe-static/bin/win32/x64/ffprobe.exe'
    if not all(p.exists() for p in (fixture,ffmpeg,ffprobe)):
        pytest.skip('Install frontend dev dependencies to test real FFmpeg validation/extraction')
    calls=fake_network(monkeypatch,[FakeResponse(chunks=[fixture.read_bytes()])])
    monkeypatch.setattr(m,'FFMPEG',str(ffmpeg))
    monkeypatch.setattr(m,'FFPROBE',str(ffprobe))
    monkeypatch.setattr(m,'whisper_model',SimpleNamespace(transcribe=lambda *a,**kw: ([SimpleNamespace(text='你好',start=0,end=4)],None)))
    fake=Mock()
    requests=[]
    def post(*args,**kwargs):
        requests.append(kwargs['json'])
        return SimpleNamespace(raise_for_status=lambda:None,json=lambda:{'message':{'content':json.dumps({'translation':'Hello'})}})
    fake.__enter__=Mock(return_value=SimpleNamespace(post=post))
    fake.__exit__=Mock(return_value=False)
    monkeypatch.setattr(m.httpx,'Client',lambda **kw:fake)
    created=client.post('/api/videos/import',json={'url':'https://example.com/download?token=a%2Fb'})
    assert created.status_code==202
    ident=created.json()['id']
    assert not calls  # No DNS, network I/O, or inference in the request.
    before=client.get(f'/api/videos/{ident}').json()
    assert before['status']=='queued' and before['translation_language']=='en'
    assert before['media_ready'] is False and 'source_url' not in before
    assert client.get(f'/api/videos/{ident}/media').status_code==409
    states=[]
    original_status=m.status
    monkeypatch.setattr(m,'status',lambda id,state,error='': (states.append(state),original_status(id,state,error))[-1])
    m.process(*m.tasks.get_nowait())
    result=client.get(f'/api/videos/{ident}').json()
    assert states==['downloading','extracting','transcribing','translating','ready']
    assert result['media_ready'] and result['duration']==16
    row=result['segments'][0]
    assert (row['start_ms'],row['end_ms'],row['hanzi'],row['translation_id'])==(0,4000,'你好','Hello')
    assert row['units'][0]['pinyin']=='nǐ'
    assert 'natural English' in requests[0]['messages'][0]['content']
    assert 'Hello' in client.get(f'/api/videos/{ident}/export?kind=srt-translation').text
    assert client.get(f'/api/videos/{ident}/media',headers={'Range':'bytes=0-99'}).status_code==206
    assert not list(m.DATA.glob('*.part')) and not list(m.DATA.glob('*.wav'))
    # Translation retry must reuse the downloaded file and saved transcript.
    client.patch(f"/api/videos/{ident}/segments/{row['id']}",json={'hanzi':'你好','translation_id':'My greeting'})
    monkeypatch.setattr(m,'download_video',lambda *a:pytest.fail('Must not download again'))
    monkeypatch.setattr(m,'command',lambda *a,**kw:pytest.fail('Must not extract again'))
    assert client.post(f'/api/videos/{ident}/retry?translation_only=true').status_code==200
    m.process(*m.tasks.get_nowait())
    assert m.segments_for(ident)[0]['translation_id']=='My greeting'


def test_failed_download_can_retry_and_downloading_is_interrupted_on_restart(client, monkeypatch):
    def broken(url,path,*args):
        path.write_bytes(b'partial')
        raise d.DownloadError('Video download failed. Retry or use Upload MP4.')
    monkeypatch.setattr(m,'download_video',broken)
    ident=client.post('/api/videos/import',json={'url':'https://example.com/video'}).json()['id']
    m.process(*m.tasks.get_nowait())
    assert m.get_video(ident)['status']=='error'
    assert not list(m.DATA.glob('*.part')) and not list(m.DATA.glob('*.mp4'))
    assert client.post(f'/api/videos/{ident}/retry').status_code==200
    assert client.post(f'/api/videos/{ident}/retry').status_code==409
    m.status(ident,'downloading')
    assert client.post(f'/api/videos/{ident}/retry').status_code==409
    m.init_db()
    assert m.get_video(ident)['status']=='interrupted'
    assert m.get_video(ident)['source_url']=='https://example.com/video'


def test_import_blocks_internal_url_and_invalid_media(client, monkeypatch):
    assert client.post('/api/videos/import',json={'url':'https://127.0.0.1/video.mp4'}).status_code==400
    assert client.post('/api/videos/import',json={'url':'https://drive.google.com/file/d/example/view'}).status_code==400
    def not_mp4(url,path,*args): path.write_bytes(b'not mp4')
    monkeypatch.setattr(m,'download_video',not_mp4)
    monkeypatch.setattr(m,'probe',lambda *a: (_ for _ in ()).throw(ValueError('The downloaded video is invalid. Use Upload MP4.')))
    ident=client.post('/api/videos/import',json={'url':'https://example.com/file'}).json()['id']
    m.process(*m.tasks.get_nowait())
    assert m.get_video(ident)['status']=='error'
    assert not list(m.DATA.glob('*.part')) and not list(m.DATA.glob('*.mp4'))


def test_failed_import_retries_download_then_processes_same_job(client, monkeypatch):
    calls=[]
    def download(url,path,*args):
        calls.append(url)
        path.write_bytes(b'fixture')
        if len(calls)==1:
            raise d.DownloadError('The connection was interrupted. Retry or use Upload MP4.')
    monkeypatch.setattr(m,'download_video',download)
    monkeypatch.setattr(m,'probe',lambda path:16)
    monkeypatch.setattr(m,'command',lambda *a,**kw:'')
    monkeypatch.setattr(m,'whisper_model',SimpleNamespace(transcribe=lambda *a,**kw:([SimpleNamespace(text='你好',start=0,end=4)],None)))
    monkeypatch.setattr(m,'request_translations',lambda batch,language:{s['id']:'Hello' for s in batch})
    ident=client.post('/api/videos/import',json={'url':'https://example.com/file?token=1'}).json()['id']
    m.process(*m.tasks.get_nowait())
    assert m.get_video(ident)['status']=='error'
    assert not list(m.DATA.glob('*.part'))
    assert client.post(f'/api/videos/{ident}/retry').status_code==200
    m.process(*m.tasks.get_nowait())
    assert m.get_video(ident)['status']=='ready'
    assert calls==['https://example.com/file?token=1']*2
    assert len(client.get('/api/videos').json())==1
    assert m.segments_for(ident)[0]['translation_id']=='Hello'
