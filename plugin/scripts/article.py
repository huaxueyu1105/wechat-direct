"""Read public WeChat articles without opening the chat backend."""

from datetime import datetime, timezone
from html.parser import HTMLParser
from http.client import HTTPException
import json
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


HOST = 'mp.weixin.qq.com'
MAX_HTML_BYTES = 6 * 1024 * 1024
MAX_REQUEST_BYTES = 16 * 1024
DEFAULT_TEXT_CHARS = 12000
MAX_TEXT_CHARS = 24000
ARTICLE_PARAMS = {
    '__biz': r'[A-Za-z0-9_+/=-]{1,256}',
    'mid': r'[0-9]{1,20}',
    'idx': r'[0-9]{1,6}',
    'sn': r'[0-9a-fA-F]{1,64}',
    'chksm': r'[0-9a-fA-F]{1,128}',
}


class ArticleError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def public_url(value):
    invalid = ArticleError('INVALID_ARTICLE_URL', '请提供 mp.weixin.qq.com 的 HTTPS 公众号文章链接。')
    if not isinstance(value, str):
        raise invalid
    value = value.strip()
    if len(value) > 4096 or any(c.isspace() or ord(c) < 32 or c in '\\\x7f' for c in value):
        raise invalid
    try:
        url = urlsplit(value)
    except ValueError:
        raise invalid from None
    if url.scheme != 'https' or url.netloc.lower() != HOST:
        raise invalid
    path = url.path.rstrip('/')
    if re.fullmatch(r'/s/[A-Za-z0-9_-]{1,128}', path):
        return f'https://{HOST}{path}'
    if path not in ('/s', '/mp/appmsg/show'):
        raise invalid
    try:
        pairs = parse_qsl(url.query, keep_blank_values=True, max_num_fields=96)
    except ValueError:
        raise invalid from None
    params = {}
    for key, text in pairs:
        if key not in ARTICLE_PARAMS:
            continue
        if key in params or not re.fullmatch(ARTICLE_PARAMS[key], text):
            raise invalid
        params[key] = text
    if not {'__biz', 'mid', 'idx'} <= params.keys():
        raise invalid
    # Share URLs can contain viewer-specific parameters. Send only article identifiers.
    return f'https://{HOST}{path}?{urlencode(params)}'


def access_required():
    return ArticleError('ARTICLE_ACCESS_REQUIRED', '微信要求验证或登录。可以在微信中打开文章后，另存为 HTML 再读取。')


def redirect_url(url, location):
    blocked = ArticleError('ARTICLE_REDIRECT_BLOCKED', '文章链接跳转到了其他页面。请使用原始公众号文章链接。')
    if not location:
        raise blocked
    try:
        target = urljoin(url, location)
        parts = urlsplit(target)
    except ValueError:
        raise blocked from None
    if parts.scheme == 'https' and parts.netloc.lower() == HOST and parts.path in (
        '/mp/wappoc_appmsgcaptcha', '/mp/verifycode', '/mp/auth',
    ):
        raise access_required()
    try:
        return public_url(target)
    except ArticleError:
        raise blocked from None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def read_html(stream):
    data = stream.read(MAX_HTML_BYTES + 1)
    if len(data) > MAX_HTML_BYTES:
        raise ArticleError('ARTICLE_TOO_LARGE', '文章网页超过 6 MiB。')
    try:
        return data.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ArticleError('ARTICLE_INVALID_HTML', '请使用 UTF-8 的公众号文章网页。') from None


def fetch_html(url):
    opener = build_opener(NoRedirect())
    for _ in range(4):
        request = Request(url, headers={'Accept': 'text/html,application/xhtml+xml'})
        try:
            with opener.open(request, timeout=8) as response:
                if response.headers.get_content_type() not in ('text/html', 'application/xhtml+xml'):
                    raise ArticleError('ARTICLE_INVALID_HTML', '微信返回的内容无法作为文章网页读取。')
                return read_html(response), url
        except HTTPError as error:
            with error:
                status = error.code
                location = error.headers.get('Location')
            if status in (301, 302, 303, 307, 308):
                url = redirect_url(url, location)
                continue
            if status in (401, 403):
                raise access_required() from None
            if status == 429:
                raise ArticleError('ARTICLE_RATE_LIMITED', '微信暂时限制访问，请稍后再试。') from None
            raise ArticleError('ARTICLE_UNAVAILABLE', f'微信文章当前无法读取（HTTP {status}）。') from None
        except (URLError, OSError, HTTPException):
            raise ArticleError('ARTICLE_NETWORK_ERROR', '连接微信文章页面失败，请检查网络后重试。') from None
    raise ArticleError('ARTICLE_REDIRECT_BLOCKED', '文章链接跳转次数过多。')


def saved_html(value):
    invalid = ArticleError('INVALID_ARTICLE_FILE', '请提供本机已保存文章的 .html 或 .htm 绝对路径。')
    if not isinstance(value, str) or not value or len(value) > 4096 or '\0' in value:
        raise invalid
    path = Path(value)
    if (not path.is_absolute() or path.suffix.lower() not in ('.html', '.htm')
            or path.anchor.startswith(('\\\\', '//')) or path.is_reserved()
            or any(':' in part for part in path.parts[1:])):
        raise invalid
    try:
        path = path.resolve(strict=True)
        if path.anchor.startswith(('\\\\', '//')) or not path.is_file():
            raise invalid
        with path.open('rb') as stream:
            return read_html(stream)
    except (OSError, RuntimeError):
        raise invalid from None


ELEMENT_FIELDS = {
    'js_content': 'text',
    'activity-name': 'title',
    'js_name': 'accountName',
    'js_author_name': 'author',
    'author': 'author',
    'publish_time': 'publishedAt',
}
META_FIELDS = {
    'og:title': 'title',
    'og:url': 'url',
    'author': 'author',
    'article:author': 'author',
    'article:published_time': 'publishedAt',
    'og:article:published_time': 'publishedAt',
}
VOID_ELEMENTS = frozenset('area base br col embed hr img input link meta param source track wbr'.split())
LINE_BREAKS = frozenset('article blockquote br div h1 h2 h3 h4 h5 h6 hr li p pre section tr'.split())
SKIP_CONTENT = frozenset('script style template noscript iframe object svg'.split())
MEDIA_ELEMENTS = frozenset('img svg picture audio video iframe object embed mpvoice mpvideo'.split())
PUBLISH_TIMESTAMP = re.compile(r'''\bvar\s+ct\s*=\s*["']([0-9]{10})["']''')


class ArticlePage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.parts = {}
        self.meta = {}
        self.has_body = False
        self.has_media = False

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        _, parent, hidden = self.stack[-1] if self.stack else (None, None, False)
        field = parent or ELEMENT_FIELDS.get(attrs.get('id'))
        if not hidden and parent == 'text' and tag in MEDIA_ELEMENTS:
            self.has_media = True
        hidden = hidden or tag in SKIP_CONTENT
        if not hidden:
            if field:
                self.has_body |= field == 'text'
                if tag in LINE_BREAKS:
                    self.parts.setdefault(field, []).append('\n')
            elif tag == 'meta':
                key = META_FIELDS.get(attrs.get('property') or attrs.get('name'))
                if key and attrs.get('content'):
                    self.meta.setdefault(key, attrs['content'])
            elif tag == 'link' and attrs.get('rel') == 'canonical' and attrs.get('href'):
                self.meta.setdefault('url', attrs['href'])
        if tag not in VOID_ELEMENTS:
            if len(self.stack) >= 256:
                raise ArticleError('ARTICLE_INVALID_HTML', '文章网页的嵌套层级过深。')
            self.stack.append((tag, field, hidden))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID_ELEMENTS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            element, field, hidden = self.stack[index]
            if element == tag:
                del self.stack[index:]
                if field and not hidden and tag in LINE_BREAKS:
                    self.parts.setdefault(field, []).append('\n')
                break

    def handle_data(self, data):
        if not self.stack:
            return
        tag, field, hidden = self.stack[-1]
        if field and not hidden:
            self.parts.setdefault(field, []).append(data if tag == 'pre' else re.sub(r'\s+', ' ', data))
        elif tag == 'script' and not field and 'publishedAt' not in self.meta:
            match = PUBLISH_TIMESTAMP.search(data)
            if match:
                value = datetime.fromtimestamp(int(match[1]), timezone.utc)
                self.meta['publishedAt'] = value.isoformat()

    def field(self, key):
        lines = (' '.join(line.split()) for line in ''.join(self.parts.get(key, ())).splitlines())
        return '\n'.join(line for line in lines if line) or self.meta.get(key, '').strip()


def read_article(request):
    if set(request) - {'action', 'url', 'htmlFile', 'offset', 'maxChars'} or ('url' in request) == ('htmlFile' in request):
        raise ArticleError('INVALID_ARGUMENT', '请在 url 和 htmlFile 中选填一项。')
    offset = request.get('offset', 0)
    max_chars = request.get('maxChars', DEFAULT_TEXT_CHARS)
    if (type(offset) is not int or not 0 <= offset <= MAX_HTML_BYTES
            or type(max_chars) is not int or not 1 <= max_chars <= MAX_TEXT_CHARS):
        raise ArticleError('INVALID_ARGUMENT', '正文分页参数无效。')
    if 'url' in request:
        html, url = fetch_html(public_url(request['url']))
        source = 'publicUrl'
    else:
        html, url = saved_html(request['htmlFile']), None
        source = 'savedHtml'
    page = ArticlePage()
    page.feed(html)
    page.close()
    title = page.field('title')
    text = page.field('text')
    if not page.has_body or not title or not (text or page.has_media):
        if any(marker in html for marker in ('wappoc_appmsgcaptcha', '环境异常', '完成安全验证', '请输入验证码', '请在微信客户端打开')):
            raise access_required()
        raise ArticleError('ARTICLE_UNAVAILABLE', '页面中没有可读取的公众号文章。')
    if url is None and page.meta.get('url'):
        try:
            url = public_url(page.meta['url'])
        except ArticleError:
            pass
    end = offset + max_chars
    return {
        'source': source,
        'url': url,
        'title': title[:1000],
        'accountName': page.field('accountName')[:500] or None,
        'author': page.field('author')[:500] or None,
        'publishedAt': page.field('publishedAt')[:100] or None,
        'text': text[offset:end],
        'totalChars': len(text),
        'nextOffset': end if end < len(text) else None,
        'hasMedia': page.has_media,
    }


def main():
    try:
        raw = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
        if len(raw) > MAX_REQUEST_BYTES:
            raise ArticleError('REQUEST_TOO_LARGE', '文章读取请求过大。')
        request = json.loads(raw)
        if not isinstance(request, dict) or request.get('action') != 'article':
            raise ArticleError('INVALID_ARGUMENT', '文章读取请求无效。')
        output = {'ok': True, 'result': read_article(request)}
    except ArticleError as error:
        output = {'ok': False, 'error': {'code': error.code, 'message': str(error)}}
    except (ValueError, AssertionError, OverflowError, OSError):
        output = {'ok': False, 'error': {'code': 'ARTICLE_INVALID_HTML', 'message': '无法读取公众号文章网页。'}}
    print(json.dumps(output, ensure_ascii=False))
    return 0 if output['ok'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
