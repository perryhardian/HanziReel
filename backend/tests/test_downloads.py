import socket
import threading
from pathlib import Path

import pytest
from app import downloads as d

MP4 = b'\x00\x00\x00\x18ftypisom' + b'\0' * 20


class FakeResponse:
    def __init__(self, chunks=(MP4,), status=200, headers=None):
        self.status = status
        self.headers = headers or {'Content-Type':'video/mp4'}
        self.chunks = iter(chunks)

    def getheader(self, name):
        return self.headers.get(name)

    def read1(self, count):
        value = next(self.chunks, b'')
        if isinstance(value, Exception):
            raise value
        return value

    def close(self):
        pass


def fake_network(monkeypatch, responses, addresses=None):
    monkeypatch.setattr(d.socket, 'getaddrinfo', lambda host, port, **kw:
        [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, port)) for ip in (addresses or ['93.184.216.34'])])
    pending = iter(responses)
    calls = []
    class FakeConnection:
        sock = None
        def __init__(self, host, port, ips, deadline):
            calls.append({'host':host,'ips':ips})
        def request(self, method, target, headers):
            calls[-1].update(method=method, target=target, headers=headers)
        def getresponse(self):
            return next(pending)
        def close(self):
            pass
    monkeypatch.setattr(d, 'PinnedHTTPSConnection', FakeConnection)
    return calls


@pytest.mark.parametrize('url', [
    'http://example.com/video.mp4', 'file:///tmp/video.mp4', 'https://user:pass@example.com/a',
    'https://localhost/a', 'https://local.localhost/a', 'https://host.internal/a',
    'https://127.0.0.1/a', 'https://10.0.0.1/a', 'https://172.16.0.1/a',
    'https://192.168.1.1/a', 'https://169.254.169.254/a', 'https://100.64.0.1/a',
    'https://0.0.0.0/a', 'https://224.0.0.1/a', 'https://[::1]/a', 'https://[fc00::1]/a',
    'https://[fe80::1]/a', 'https://[::ffff:127.0.0.1]/a', 'https://[64:ff9b::7f00:1]/a',
    'https://example.com\\@127.0.0.1/a', 'https://example.com/\nvideo.mp4',
    'https://youtube.com/watch?v=123', 'https://drive.google.com/file/d/123/view'])
def test_reject_unsupported_and_internal_urls(url):
    with pytest.raises(d.DownloadError):
        d.validate_url(url)


@pytest.mark.parametrize('addresses', [['127.0.0.1'], ['93.184.216.34','10.0.0.1'], ['::1']])
def test_dns_internal_and_mixed_answers_are_blocked(tmp_path, monkeypatch, addresses):
    calls = fake_network(monkeypatch, [], addresses)
    target = tmp_path / 'video.part'
    with pytest.raises(d.DownloadError, match='private|internal'):
        d.download_video('https://public.example/download', target, 1000, 10)
    assert calls == [] and not target.exists()


def test_obfuscated_loopback_is_blocked_by_dns(tmp_path, monkeypatch):
    calls = fake_network(monkeypatch, [], ['127.0.0.1'])
    with pytest.raises(d.DownloadError):
        d.download_video('https://2130706433/video.mp4', tmp_path/'v.part', 1000, 10)
    assert not calls


@pytest.mark.parametrize('location', ['https://127.0.0.1/private', 'https://[::1]/private', 'http://example.com/file'])
def test_redirect_to_internal_or_http_is_blocked(tmp_path, monkeypatch, location):
    calls = fake_network(monkeypatch, [FakeResponse(status=302, headers={'Location':location})])
    target = tmp_path / 'v.part'
    with pytest.raises(d.DownloadError):
        d.download_video('https://example.com/file', target, 1000, 10)
    assert len(calls) == 1 and not target.exists()


def test_redirect_dns_is_revalidated(tmp_path, monkeypatch):
    calls = fake_network(monkeypatch, [FakeResponse(status=302, headers={'Location':'https://redirect.example/file'})])
    def resolve(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('10.0.0.1' if host=='redirect.example' else '93.184.216.34', port))]
    monkeypatch.setattr(d.socket, 'getaddrinfo', resolve)
    with pytest.raises(d.DownloadError, match='private|internal'):
        d.download_video('https://example.com/file', tmp_path/'v.part', 1000, 10)
    assert len(calls) == 1


def test_redirect_query_and_extensionless_content(tmp_path, monkeypatch):
    calls = fake_network(monkeypatch, [FakeResponse(status=307, headers={'Location':'/download?token=a%2Fb&x=1'}), FakeResponse()])
    target = tmp_path/'v.part'
    d.download_video('https://example.com/video.mp4', target, 1000, 10)
    assert target.read_bytes() == MP4
    assert calls[-1]['target'] == '/download?token=a%2Fb&x=1'
    assert calls[-1]['ips'] == ['93.184.216.34']


def test_connection_uses_pinned_ip_with_original_tls_hostname(monkeypatch):
    calls = []
    class Sock:
        def settimeout(self, value): pass
        def connect(self, address): calls.append(address)
        def close(self): pass
    monkeypatch.setattr(d.socket, 'socket', lambda *a: Sock())
    context = type('Context', (), {'wrap_socket':lambda self,sock,server_hostname: calls.append(server_hostname) or sock})()
    monkeypatch.setattr(d.ssl, 'create_default_context', lambda: context)
    connection = d.PinnedHTTPSConnection('public.example', 443, ['93.184.216.34'], d.time.monotonic()+10)
    connection.connect()
    assert calls == [('93.184.216.34',443),'public.example']


def test_partial_download_is_deleted_after_disconnect(tmp_path, monkeypatch):
    target = tmp_path/'v.part'
    class BrokenResponse(FakeResponse):
        def read1(self, count):
            if target.exists() and target.stat().st_size:
                raise OSError('Connection reset')
            return super().read1(count)
    # Explicit generator error ensures cleanup even with buffered file writes.
    fake_network(monkeypatch, [BrokenResponse(chunks=[MP4, OSError('Connection reset')])])
    with pytest.raises(d.DownloadError, match='interrupted'):
        d.download_video('https://example.com/file', target, 1000, 10)
    assert not target.exists()


@pytest.mark.parametrize('response,match', [
    (FakeResponse(headers={'Content-Type':'text/html'}), 'web page'),
    (FakeResponse(chunks=[b'<html>login</html>']), 'web page'),
    (FakeResponse(chunks=[b'not a video']), 'valid MP4'),
    (FakeResponse(headers={'Content-Length':'1001'}), 'too large'),
    (FakeResponse(chunks=[MP4,b'x'*1001]), 'too large'),
    (FakeResponse(chunks=[MP4],headers={'Content-Length':'900'}), 'incomplete'),
    (FakeResponse(status=403), 'HTTP 403')])
def test_bad_content_and_size_cleanup(tmp_path, monkeypatch, response, match):
    fake_network(monkeypatch, [response])
    target=tmp_path/'v.part'
    with pytest.raises(d.DownloadError, match=match):
        d.download_video('https://example.com/file', target, 1000, 10)
    assert not target.exists()


def test_total_download_deadline_cleans_partial_file(tmp_path, monkeypatch):
    clock=[0]
    class SlowResponse(FakeResponse):
        def read1(self, count):
            clock[0] += 0.6
            return MP4
    fake_network(monkeypatch, [SlowResponse()])
    monkeypatch.setattr(d.time, 'monotonic', lambda: clock[0])
    target=tmp_path/'v.part'
    with pytest.raises(d.DownloadError, match='timed out'):
        d.download_video('https://example.com/file', target, 10000, 1)
    assert not target.exists()


def test_redirect_limit(tmp_path, monkeypatch):
    calls=fake_network(monkeypatch, [FakeResponse(status=302,headers={'Location':'/again'}) for _ in range(6)])
    with pytest.raises(d.DownloadError, match='redirects'):
        d.download_video('https://example.com/file',tmp_path/'v.part',1000,10)
    assert len(calls)==6


def test_deadline_interrupts_a_server_that_never_finishes_headers(tmp_path, monkeypatch):
    stopped=threading.Event()
    class Connection:
        sock=None
        _active_socket=type('Sock',(),{'shutdown':lambda self,how:stopped.set()})()
        def __init__(self,*args): pass
        def request(self,*args,**kwargs): pass
        def getresponse(self):
            assert stopped.wait(1), 'The absolute download deadline did not interrupt the socket'
            raise OSError('Socket shut down')
        def close(self): pass
    monkeypatch.setattr(d,'resolve_public',lambda *args:['93.184.216.34'])
    monkeypatch.setattr(d,'PinnedHTTPSConnection',Connection)
    with pytest.raises(d.DownloadError,match='timed out'):
        d.download_video('https://example.com/file',tmp_path/'v.part',1000,0.05)
    assert stopped.is_set() and not (tmp_path/'v.part').exists()
