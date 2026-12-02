"""Read text from a public HTTPS endpoint."""
import http.client
import ipaddress
import socket
from html.parser import HTMLParser
from urllib.parse import urlsplit

MAX_BYTES = 2_000_000


class PageText(HTMLParser):
    hidden = {"script", "style", "noscript", "head", "template"}
    breaks = {"p", "li", "div", "br", "section", "article", "tr", "h1", "h2", "h3"}

    def __init__(self):
        super().__init__()
        self.ignored = []
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden:
            self.ignored.append(tag)
        if not self.ignored and tag in self.breaks:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.ignored:
            if tag == self.ignored[-1]:
                self.ignored.pop()
        elif tag in self.breaks:
            self.parts.append("\n")
        elif tag in {"td", "th"}:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.ignored:
            self.parts.append(data.replace("\n", " "))


def read_page(url):
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.port not in (None, 443)):
        raise ValueError("請使用公開 HTTPS 網址")
    addresses = socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)
    candidates = [ipaddress.ip_address(address[4][0]) for address in addresses]
    public = [str(address) for address in candidates if address.is_global and not address.is_multicast]
    if not public:
        raise ValueError("網址未指向公開網路")
    connection = http.client.HTTPSConnection(parsed.hostname, timeout=12)
    # Connect to the validated address while retaining the hostname for TLS verification.
    connection._create_connection = lambda _address, timeout, source: socket.create_connection(
        (public[0], 443), timeout, source)
    target = parsed.path or "/"
    if parsed.query:
        target += "?" + parsed.query
    try:
        connection.request("GET", target, headers={"User-Agent": "DocumentCharts/1.0", "Accept-Encoding": "identity"})
        response = connection.getresponse()
        if response.status != 200 or response.headers.get_content_type() not in {"text/html", "text/plain"}:
            raise ValueError("僅支援直接回傳文字或 HTML 的網址")
        content = response.read(MAX_BYTES + 1)
        if len(content) > MAX_BYTES:
            raise ValueError("網頁超過大小限制")
        text = content.decode(response.headers.get_content_charset() or "utf-8", errors="replace")
        if response.headers.get_content_type() == "text/html":
            parser = PageText()
            parser.feed(text)
            text = "".join(parser.parts)
        return text
    finally:
        connection.close()


def run(request):
    url = request["url"]
    blocks = []
    for line in read_page(url).splitlines():
        line = " ".join(line.split())
        if line:
            blocks.append({"source": f"{url} · 文字區塊 {len(blocks) + 1}", "text": line})
    return {"tables": [], "text": blocks, "warnings": []}
