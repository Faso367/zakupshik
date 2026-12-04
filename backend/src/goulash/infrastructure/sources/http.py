"""Direct HTTPS transport for approved public sources."""

from concurrent.futures import ThreadPoolExecutor, TimeoutError as LookupTimeout
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from http.client import HTTPException, HTTPSConnection
from ipaddress import ip_address
import socket
import ssl
from threading import BoundedSemaphore, Lock, Timer
from time import monotonic, sleep
from urllib.parse import urljoin, urlsplit, urlunsplit

from protego import Protego

from goulash.application.import_catalog import Page, SourceError

USER_AGENT = "GoulashCatalog/1.0"
_REDIRECTS = {301, 302, 303, 307, 308}
_DNS_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="goulash-dns")
_DNS_SLOTS = BoundedSemaphore(4)


def _timeout(deadline: float) -> float:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError("Source deadline elapsed")
    return remaining


def _resolve(host: str, deadline: float) -> str:
    if not _DNS_SLOTS.acquire(timeout=_timeout(deadline)):
        raise TimeoutError("DNS lookup queue is full")
    try:
        job = _DNS_POOL.submit(socket.getaddrinfo, host, 443, type=socket.SOCK_STREAM)
    except BaseException:
        _DNS_SLOTS.release()
        raise
    job.add_done_callback(lambda _: _DNS_SLOTS.release())
    try:
        answers = job.result(timeout=_timeout(deadline))
    except LookupTimeout as exc:
        raise TimeoutError("DNS lookup timed out") from exc

    addresses = []
    for *_, address in answers:
        ip = ip_address(address[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved or getattr(ip, "scope_id", None):
            raise SourceError("address_not_public", f"{host} resolved outside the public Internet")
        if getattr(ip, "ipv4_mapped", None) is not None:
            raise SourceError("address_not_public", f"{host} returned an IPv4-mapped address")
        addresses.append(ip)
    if not addresses:
        raise OSError("No address found")
    # Open the connection to the validated address itself while verifying TLS for the hostname.
    return str(min(addresses, key=lambda ip: ip.version))


class _PinnedHTTPS(HTTPSConnection):
    def __init__(self, host: str, address: str, context: ssl.SSLContext, deadline: float):
        super().__init__(host, port=443, context=context, timeout=_timeout(deadline))
        self._address = address
        self._deadline = deadline
        self._deadline_timer: Timer | None = None

    def connect(self) -> None:
        raw = socket.create_connection((self._address, 443), timeout=_timeout(self._deadline))
        try:
            raw.settimeout(_timeout(self._deadline))
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
            self.sock.settimeout(_timeout(self._deadline))
        except BaseException:
            raw.close()
            self.close()
            raise
        self._deadline_timer = Timer(_timeout(self._deadline), self._abort, (self.sock,))
        self._deadline_timer.daemon = True
        self._deadline_timer.start()

    @staticmethod
    def _abort(connection: socket.socket) -> None:
        try:
            connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def cancel_deadline(self) -> None:
        if self._deadline_timer is not None:
            self._deadline_timer.cancel()


class HttpClient:
    """One bounded client for an import batch, refresh attempt, or discovery run."""

    def __init__(
        self, allowed_hosts: tuple[str, ...], *, timeout: float = 12.0, max_bytes: int = 2_000_000,
        max_redirects: int = 3, max_requests: int = 20, min_interval: float = 1.0,
    ):
        if not allowed_hosts or timeout <= 0 or max_bytes <= 0 or max_redirects < 0 or max_requests <= 0 or min_interval < 0:
            raise ValueError("Invalid source HTTP limits")
        self.allowed_hosts = frozenset(host.lower() for host in allowed_hosts)
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.max_redirects = max_redirects
        self.min_interval = min_interval
        self._requests_left = max_requests
        self._budget_lock = Lock()
        self._robots_lock = Lock()
        self._host_lock = {host: Lock() for host in self.allowed_hosts}
        self._last_request: dict[str, float] = {}
        self._robots: dict[str, tuple[Protego, float]] = {}
        self._context = ssl.create_default_context()

    def _url(self, value: str) -> tuple[str, str, str]:
        try:
            url = urlsplit(value)
            if (
                any(ord(char) <= 32 or ord(char) == 127 for char in value)
                or "\\" in value
                or url.scheme != "https"
                or url.hostname not in self.allowed_hosts
                or url.username is not None or url.password is not None
                or url.port not in (None, 443)
            ):
                raise ValueError
        except ValueError as exc:
            raise SourceError("url_not_permitted", "Source requires direct HTTPS on an approved host") from exc
        host = url.hostname
        path = urlunsplit(("", "", url.path or "/", url.query, ""))
        return host, path, f"https://{host}{path}"

    def _exchange(self, host: str, path: str, deadline: float, limit: int):
        address = _resolve(host, deadline)
        connection = _PinnedHTTPS(host, address, self._context, deadline)
        try:
            connection.request("GET", path, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
            with connection.getresponse() as response:
                headers = response.headers
                if response.status != 200:
                    return response.status, headers, b""
                if headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise SourceError("unsupported_encoding", "Source did not send an identity-encoded response")
                if response.length is not None and response.length > limit:
                    raise SourceError("response_too_large", "Source exceeded the byte limit")
                content = bytearray()
                while True:
                    _timeout(deadline)
                    chunk = response.read1(min(65536, limit - len(content) + 1))
                    if not chunk:
                        break
                    content.extend(chunk)
                    if len(content) > limit:
                        raise SourceError("response_too_large", "Source exceeded the byte limit")
                if response.length:
                    raise SourceError("network_error", "Source body ended before Content-Length")
                return response.status, headers, bytes(content)
        finally:
            connection.cancel_deadline()
            connection.close()

    def _request(self, host: str, path: str, deadline: float, limit: int):
        lock = self._host_lock[host]
        if not lock.acquire(timeout=_timeout(deadline)):
            raise TimeoutError("Source host is busy")
        try:
            rules = self._robots.get(host)
            pause = max(self.min_interval, rules[1] if rules else 0)
            delay = self._last_request.get(host, 0) + pause - monotonic()
            if delay > 0:
                if delay >= _timeout(deadline):
                    raise TimeoutError("Source delay exceeds request deadline")
                sleep(delay)
            with self._budget_lock:
                if not self._requests_left:
                    raise SourceError("request_budget", "Source request budget exhausted")
                self._requests_left -= 1
            self._last_request[host] = monotonic()
            return self._exchange(host, path, deadline, limit)
        finally:
            lock.release()

    def _follow(self, url: str, deadline: float, *, robots: bool):
        for redirect in range(self.max_redirects + 1):
            host, path, url = self._url(url)
            if not robots:
                self._check_robots(host, url, deadline)
            status, headers, content = self._request(host, path, deadline, 512_000 if robots else self.max_bytes)
            if status not in _REDIRECTS:
                return status, headers, content, url
            location = headers.get("Location")
            if not location or redirect == self.max_redirects:
                raise SourceError("redirect_limit", "Invalid redirect or redirect limit reached")
            url = urljoin(url, location)
        raise AssertionError("unreachable")

    def _check_robots(self, host: str, url: str, deadline: float) -> None:
        if not self._robots_lock.acquire(timeout=_timeout(deadline)):
            raise TimeoutError("robots.txt check timed out")
        try:
            if host not in self._robots:
                status, headers, content, _ = self._follow(f"https://{host}/robots.txt", deadline, robots=True)
                if status not in (200, 404, 410):
                    raise SourceError(
                        "robots_unavailable", "Unable to establish robots permission", http_status=status,
                        retry_after=_retry_after(headers.get("Retry-After")) if status in (429, 503) else None,
                    )
                try:
                    policy = content.decode("utf-8-sig")
                except UnicodeError as exc:
                    raise SourceError("robots_unavailable", "Invalid encoding in robots.txt") from exc
                if policy.lstrip().startswith("<"):
                    raise SourceError("robots_unavailable", "robots.txt returned a markup page", http_status=status)
                rules = Protego.parse(policy)
                self._robots[host] = (rules, rules.crawl_delay(USER_AGENT) or 0)
            rules, _ = self._robots[host]
            if not rules.can_fetch(url, USER_AGENT):
                raise SourceError("robots_denied", "robots.txt does not permit the requested URL")
        finally:
            self._robots_lock.release()

    def fetch(self, url: str) -> Page:
        try:
            status, headers, content, final_url = self._follow(url, monotonic() + self.timeout, robots=False)
        except TimeoutError as exc:
            raise SourceError("timeout", "Source request timed out") from exc
        except ssl.SSLError as exc:
            raise SourceError("tls_error", "Source TLS verification failed") from exc
        except (OSError, HTTPException, UnicodeError) as exc:
            raise SourceError("network_error", "Source request failed") from exc
        if status != 200:
            raise SourceError(
                "http_status", f"Source returned HTTP {status}", http_status=status,
                retry_after=_retry_after(headers.get("Retry-After")) if status in (429, 503) else None,
            )
        if headers.get_content_type() not in ("text/html", "application/xhtml+xml"):
            raise SourceError("unexpected_content", "Source did not return an HTML page", http_status=status)
        return Page(final_url, content, datetime.now(UTC), headers.get_content_charset() or "utf-8")


def _retry_after(value: str | None) -> timedelta | None:
    if not value:
        return None
    try:
        if value.isascii() and value.isdigit():
            return timedelta(seconds=int(value))
        date = parsedate_to_datetime(value)
        return max(date - datetime.now(UTC), timedelta())
    except (TypeError, ValueError, OverflowError):
        return None
