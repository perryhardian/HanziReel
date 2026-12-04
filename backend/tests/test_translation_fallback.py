import json
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from app import main as m


@pytest.fixture
def saved(tmp_path, monkeypatch):
    monkeypatch.setattr(m, 'DATA', tmp_path)
    m.init_db()
    with m.db() as c:
        c.execute("INSERT INTO videos(id,name,path,duration,status) VALUES ('saved','saved.mp4','unused',40,'translation_error')")
        rows = [('已完成', 'Already complete', 'ready'), ('我的修改', 'My correction', 'edited')]
        rows += [(text, '', 'failed') for text in ['你好', '谢谢', '再见', '早上好', '欢迎', '晚安', '对不起', '没关系']]
        for i, (text, translated, state) in enumerate(rows):
            c.execute("INSERT INTO segments(video_id,position,start_ms,end_ms,hanzi,units,translation_id,translation_state) VALUES ('saved',?,?,?,?,?,?,?)", (i, i*4000, (i+1)*4000, text, json.dumps(m.ruby_units(text)), translated, state))
    return m.segments_for('saved')


def ollama(monkeypatch, post):
    fake = Mock()
    fake.__enter__ = Mock(return_value=SimpleNamespace(post=post))
    fake.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(m.httpx, 'Client', lambda **kw: fake)


def response(value):
    return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {'message': {'content': json.dumps(value)}})


def test_malformed_batches_fall_back_to_python_mapped_singletons(saved, monkeypatch):
    calls = []
    retried = False
    def post(*args, **kwargs):
        nonlocal retried
        payload = kwargs['json']
        assert payload['think'] is False
        data = json.loads(payload['messages'][-1]['content'])
        assert payload['options']['num_predict'] == (2048 if isinstance(data, list) else 512)
        calls.append(data)
        if isinstance(data, list):
            # Reproduce both live failures: duplicate IDs, then missing IDs.
            items = [{'id': data[0]['id'], 'text':'Must never be saved'}]
            if len(data) > 2:
                items *= 2
            return response({'translations': items})
        assert set(data) == {'text'}  # No ID is requested or accepted from Qwen.
        if not retried:
            retried = True
            return response({'translation':' '})
        return response({'translation':f"English: {data['text']}"})
    ollama(monkeypatch, post)
    # Translation-only path must never extract audio or load Whisper.
    monkeypatch.setattr(m, 'command', lambda *a, **kw: pytest.fail('Must not extract or transcribe'))
    m.process('saved', True)
    rows = m.segments_for('saved')
    assert m.get_video('saved')['status'] == 'ready'
    assert rows[:2] == saved[:2]
    assert len(calls) == 16  # 7 invalid batch nodes + 8 leaves + 1 leaf retry.
    assert [len(c) for c in calls if isinstance(c, list)] == [8, 4, 2, 2, 4, 2, 2]
    for before, after in zip(saved[2:], rows[2:]):
        assert after['translation_id'] == f"English: {before['hanzi']}"
        assert after['translation_state'] == 'ready'
        assert {k:v for k,v in before.items() if k not in ('translation_id','translation_state')} == {k:v for k,v in after.items() if k not in ('translation_id','translation_state')}


def test_permanently_invalid_output_is_bounded_and_does_not_save(saved, monkeypatch):
    calls = []
    def post(*args, **kwargs):
        calls.append(kwargs['json'])
        return response({'translation':'  '})
    ollama(monkeypatch, post)
    m.translate('saved')
    assert len(calls) == 23  # Hard upper bound for an 8-segment fallback tree.
    rows = m.segments_for('saved')
    assert rows == saved
    error = m.get_video('saved')['error']
    assert 'translation response could not be validated' in error
    assert 'Start Ollama' not in error and 'ollama pull' not in error


def test_successful_child_and_manual_edit_survive_failed_sibling(saved, monkeypatch):
    first = saved[2]
    client = TestClient(m.app)
    def post(*args, **kwargs):
        data = json.loads(kwargs['json']['messages'][-1]['content'])
        if isinstance(data, list):
            return response({'translations':[]})
        if data['text'] == first['hanzi']:
            client.patch(f"/api/videos/saved/segments/{first['id']}", json={'hanzi':first['hanzi'],'translation_id':'User correction during fallback'})
            return response({'translation':'Must not overwrite the edit'})
        if data['text'] == saved[3]['hanzi']:
            return response({'translation':'Thank you'})
        return response({'translation':''})
    ollama(monkeypatch, post)
    m.translate('saved')
    rows = m.segments_for('saved')
    assert rows[:2] == saved[:2]
    assert rows[2]['translation_id'] == 'User correction during fallback'
    assert rows[2]['translation_state'] == 'edited'
    assert rows[3]['translation_id'] == 'Thank you' and rows[3]['translation_state'] == 'ready'
    assert all(s['translation_state'] == 'failed' and not s['translation_id'] for s in rows[4:])


@pytest.mark.parametrize('kind,expected', [
    ('missing_model', 'ollama pull'), ('service', 'service error'), ('timeout', 'timed out')])
def test_transport_errors_are_distinct_and_do_not_trigger_splitting(saved, monkeypatch, kind, expected):
    calls = []
    def post(*args, **kwargs):
        calls.append(kwargs)
        if kind == 'timeout':
            raise httpx.ReadTimeout('Timed out')
        r = httpx.Response(404 if kind == 'missing_model' else 500, request=httpx.Request('POST','http://localhost/api/chat'))
        r.raise_for_status()
    ollama(monkeypatch, post)
    m.translate('saved')
    assert len(calls) == 1
    error = m.get_video('saved')['error']
    assert expected in error
    assert 'could not be validated' not in error
    assert m.segments_for('saved') == saved
