"""Bounded HTTPS imports with validated DNS and IP-pinned TLS connections."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError as DNSTimeout
import http.client
import ipaddress
from pathlib import Path
import socket
import ssl
import threading
import time
from urllib.parse import urljoin, urlsplit, urlunsplit, quote

UPLOAD_HINT = 'Use Upload MP4 if this link is not supported.'
_DNS_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix='video-dns')
_DNS_SLOTS = threading.BoundedSemaphore(2)
_REDIRECTS = {301, 302, 303, 307, 308}


class DownloadError(ValueError):
    pass


def public_address(value):
    address = ipaddress.ip_address(value)
    if (not address.is_global or address.is_multicast or address.is_reserved
            or address.is_loopback or address.is_link_local or address.is_unspecified):
        return False
    if isinstance(address, ipaddress.IPv6Address):
        # Exclude transition/scoped ranges that can encode another destination.
        if address.ipv4_mapped or address.sixtofour or address.teredo or address.is_site_local:
            return False
        if address not in ipaddress.ip_network('2000::/3'):
            return False
    return True


def validate_url(value):
    if (not isinstance(value, str) or len(value) > 8192 or
            any(ord(c) < 33 or ord(c) == 127 for c in value) or '\\' in value):
        raise DownloadError('Enter a valid HTTPS video link. ' + UPLOAD_HINT)
    try:
        url = urlsplit(value)
        host = url.hostname
        port = url.port or 443
        if url.scheme != 'https' or not host or url.username is not None or url.password is not None:
            raise ValueError()
        host = host.encode('idna').decode('ascii').lower().rstrip('.')
        if '%' in host or not host:
            raise ValueError()
    except (ValueError, UnicodeError):
        raise DownloadError('Only HTTPS links without embedded credentials are supported. ' + UPLOAD_HINT)
    if host == 'localhost' or host.endswith(('.localhost', '.local', '.internal', '.lan', '.home')):
        raise DownloadError('Local and internal network addresses are not allowed.')
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if not public_address(host):
            raise DownloadError('Local, private, and non-public network addresses are not allowed.')
    if any(host == site or host.endswith('.' + site) for site in
           ('youtube.com', 'youtu.be', 'drive.google.com', 'vimeo.com', 'netflix.com', 'twitch.tv')):
        raise DownloadError('Video pages, sharing links, and streaming services are not supported. ' + UPLOAD_HINT)
    authority = f'[{host}]' if ':' in host else host
    if port != 443:
        authority += f':{port}'
    # Encode Unicode paths without altering signed query strings or existing escapes.
    return urlunsplit(('https', authority, quote(url.path or '/', safe="/%:@!$&'()*+,;=-._~"),
                      quote(url.query, safe="%/?@!$&'()*+,;=:-._~"), ''))


def remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise DownloadError('The video download timed out. Try again or use Upload MP4.')
    return seconds


def resolve_public(host, port, timeout):
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if not _DNS_SLOTS.acquire(timeout=min(10, timeout)):
            raise DownloadError('Video host lookup timed out. Please try again.')
        def lookup():
            try:
                return socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            finally:
                _DNS_SLOTS.release()
        future = _DNS_POOL.submit(lookup)
        try:
            addresses = list(dict.fromkeys(item[4][0] for item in future.result(timeout=min(10, timeout))))
        except DNSTimeout:
            raise DownloadError('Video host lookup timed out. Please try again.')
        except OSError:
            raise DownloadError('The video host could not be resolved. Check the link or use Upload MP4.')
    else:
        addresses = [str(address)]
    if not addresses or not all(public_address(ip) for ip in addresses):
        raise DownloadError('The video host resolves to a private or internal network address. Access was blocked.')
    return sorted(addresses, key=lambda ip: ':' in ip)


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, port, addresses, deadline):
        super().__init__(host, port, timeout=min(15, remaining(deadline)), context=ssl.create_default_context())
        self.addresses = addresses
        self.deadline = deadline
        self._active_socket = None

    def connect(self):
        # No second DNS lookup: connect to a vetted numeric IP, retaining the
        # original hostname for TLS certificate verification/SNI and HTTP Host.
        for address in self.addresses:
            sock = socket.socket(socket.AF_INET6 if ':' in address else socket.AF_INET, socket.SOCK_STREAM)
            try:
                self._active_socket = sock
                sock.settimeout(min(15, remaining(self.deadline)))
                sock.connect((address, self.port))
                self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
                self._active_socket = self.sock
                return
            except (OSError, DownloadError) as exc:
                sock.close()
                if isinstance(exc, DownloadError):
                    raise
        raise DownloadError('Could not establish a secure connection to the video host. ' + UPLOAD_HINT)


def abort_connection(connection):
    # Shutdown also interrupts HTTPResponse's buffered socket reads, including
    # servers that drip headers/body bytes slowly enough to evade read timeouts.
    sock = getattr(connection, '_active_socket', None)
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


def download_video(url, destination: Path, max_bytes: int, timeout: float):
    """Write only to a temporary path; delete it on every failed download."""
    deadline = time.monotonic() + timeout
    expired = threading.Event()
    try:
        current = validate_url(url)
        for hop in range(6):
            parsed = urlsplit(current)
            addresses = resolve_public(parsed.hostname, parsed.port or 443, remaining(deadline))
            connection = PinnedHTTPSConnection(parsed.hostname, parsed.port or 443, addresses, deadline)
            response = None
            def expire(conn=connection):
                expired.set()
                abort_connection(conn)
            timer = threading.Timer(remaining(deadline), expire)
            timer.daemon = True
            timer.start()
            try:
                target = parsed.path + ('?' + parsed.query if parsed.query else '')
                connection.request('GET', target, headers={'Accept':'video/mp4, application/octet-stream',
                    'Accept-Encoding':'identity', 'User-Agent':'HanziReel/0.1'})
                response = connection.getresponse()
                if response.status in _REDIRECTS:
                    location = response.getheader('Location')
                    if not location or hop == 5:
                        raise DownloadError('The video link has too many or invalid redirects. ' + UPLOAD_HINT)
                    current = validate_url(urljoin(current, location))
                    continue
                if response.status != 200:
                    raise DownloadError(f'Video download failed (HTTP {response.status}). The link must be directly accessible. ' + UPLOAD_HINT)
                content_type = (response.getheader('Content-Type') or '').split(';')[0].strip().lower()
                if content_type.startswith('text/') or content_type in ('application/json', 'application/xhtml+xml', 'application/vnd.apple.mpegurl', 'application/x-mpegurl'):
                    raise DownloadError('This link points to a web page or playlist, not a direct MP4 file. ' + UPLOAD_HINT)
                if (response.getheader('Content-Encoding') or 'identity').lower() != 'identity':
                    raise DownloadError('Compressed video downloads are not supported. ' + UPLOAD_HINT)
                length = response.getheader('Content-Length')
                if length is not None:
                    try:
                        length = int(length)
                        if length < 0:
                            raise ValueError()
                    except ValueError:
                        raise DownloadError('The video server returned an invalid file length. ' + UPLOAD_HINT)
                    if length > max_bytes:
                        raise DownloadError(f'The video is too large. Maximum size is {max_bytes // 1024 // 1024} MB.')
                size = 0
                prefix = bytearray()
                with destination.open('wb') as file:
                    while True:
                        seconds = remaining(deadline)
                        if connection.sock is not None:
                            connection.sock.settimeout(min(15, seconds))
                        chunk = response.read1(64 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > max_bytes:
                            raise DownloadError(f'The video is too large. Maximum size is {max_bytes // 1024 // 1024} MB.')
                        if len(prefix) < 4096:
                            prefix.extend(chunk[:4096-len(prefix)])
                        file.write(chunk)
                remaining(deadline)
                if expired.is_set():
                    raise DownloadError('The video download timed out. Retry or use Upload MP4.')
                if length is not None and size != length:
                    raise DownloadError('The video download was incomplete. Please retry or use Upload MP4.')
                if prefix.lstrip().lower().startswith((b'<!doctype', b'<html')):
                    raise DownloadError('This link points to a web page, not a direct MP4 file. ' + UPLOAD_HINT)
                if size == 0 or prefix.find(b'ftyp') < 4:
                    raise DownloadError('The downloaded file is not a valid MP4 video. ' + UPLOAD_HINT)
                return
            finally:
                timer.cancel()
                if response is not None:
                    response.close()
                connection.close()
    except Exception as exc:
        destination.unlink(missing_ok=True)
        if isinstance(exc, DownloadError):
            raise
        if expired.is_set() or time.monotonic() >= deadline:
            raise DownloadError('The video download timed out. Retry or use Upload MP4.') from exc
        if isinstance(exc, (TimeoutError, socket.timeout)):
            raise DownloadError('The video download timed out. Retry or use Upload MP4.') from exc
        if isinstance(exc, (OSError, http.client.HTTPException)):
            raise DownloadError('Video download failed or the connection was interrupted. Retry or use Upload MP4.') from exc
        raise
