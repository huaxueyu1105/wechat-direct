from email.message import Message
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugin' / 'scripts'))
import article


SHORT = 'https://mp.weixin.qq.com/s/TestArticle'
LONG = 'https://mp.weixin.qq.com/s?__biz=YWJj%3D&mid=123&idx=1&sn=abc123'
HTML = f'''<!doctype html><html><head>
<meta property="og:title" content="备用标题">
<meta property="og:url" content="{SHORT}?tracking=1">
<script>var ct = "1700000000";</script></head><body>
<h1 id="activity-name">示例 &amp; 标题</h1><a id="js_name">测试公众号</a>
<span id="js_author_name">示例作者</span>
<div id="js_content"><p>第一段 😀</p><section>第二<span>段</span><br>第三行</section>
<template><p>不显示的模板</p></template><script>window.alert('脚本')</script>
<img data-src="https://mmbiz.qpic.cn/example.png"></div>
<div>留言区</div></body></html>'''


def http_error(url, status, location=None):
    headers = Message()
    if location:
        headers['Location'] = location
    return HTTPError(url, status, 'test', headers, BytesIO())


class ArticleTest(unittest.TestCase):
    def test_normalizes_public_links_and_drops_viewer_parameters(self):
        self.assertEqual(article.public_url(SHORT + '?key=private&scene=1#rd'), SHORT)
        self.assertEqual(article.public_url(LONG + '&uin=private#rd'), LONG)

    def test_rejects_invalid_or_non_article_targets_before_fetch(self):
        for url in (
            'file:///C:/private.html', 'http://mp.weixin.qq.com/s/TestArticle',
            'https://mp.weixin.qq.com@localhost/s/TestArticle', 'https://mp.weixin.qq.com.evil/s/TestArticle',
            'https://mp.weixin.qq.com:8443/s/TestArticle', 'https://mp.weixin.qq.com/mp/profile_ext?action=home',
            'https://mp.weixin.qq.com/s?mid=123&idx=1', LONG + '&mid=456',
        ):
            with self.subTest(url=url), patch.object(article, 'fetch_html') as fetch:
                with self.assertRaises(article.ArticleError) as error:
                    article.read_article({'url': url})
                self.assertEqual(error.exception.code, 'INVALID_ARTICLE_URL')
                fetch.assert_not_called()

    def test_checked_redirect_reads_body_and_ignores_page_code(self):
        document = BytesIO(HTML.encode())
        document.headers = Message()
        document.headers['Content-Type'] = 'text/html; charset=utf-8'
        with patch.object(article, 'build_opener') as build:
            open_page = build.return_value.open
            open_page.side_effect = [http_error(SHORT, 302, LONG + '&uin=private'), document]
            result = article.read_article({'url': SHORT})
        requests = [call.args[0] for call in open_page.call_args_list]
        self.assertEqual([req.full_url for req in requests], [SHORT, LONG])
        self.assertTrue(all(req.get_method() == 'GET' and not req.has_header('Cookie') for req in requests))
        self.assertEqual(result['source'], 'publicUrl')
        self.assertEqual(result['url'], LONG)
        self.assertEqual(result['title'], '示例 & 标题')
        self.assertEqual(result['accountName'], '测试公众号')
        self.assertEqual(result['author'], '示例作者')
        self.assertEqual(result['publishedAt'], '2023-11-14T22:13:20+00:00')
        self.assertEqual(result['text'], '第一段 😀\n第二段\n第三行')
        self.assertTrue(result['hasMedia'])

    def test_off_site_and_verification_redirects_are_not_followed(self):
        for location, expected in (
            ('https://127.0.0.1/s/TestArticle', 'ARTICLE_REDIRECT_BLOCKED'),
            ('/mp/wappoc_appmsgcaptcha?target=article', 'ARTICLE_ACCESS_REQUIRED'),
        ):
            with self.subTest(location=location), patch.object(article, 'build_opener') as build:
                open_page = build.return_value.open
                open_page.side_effect = http_error(SHORT, 302, location)
                with self.assertRaises(article.ArticleError) as error:
                    article.read_article({'url': SHORT})
                self.assertEqual(error.exception.code, expected)
                open_page.assert_called_once()

    def test_saved_article_pagination_uses_unicode_characters(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '保存的文章.html'
            path.write_text(HTML, encoding='utf-8-sig')
            args = {'htmlFile': str(path)}
            with patch.object(article, 'fetch_html') as fetch:
                first = article.read_article({**args, 'maxChars': 5})
                tail = article.read_article({**args, 'offset': first['nextOffset']})
                fetch.assert_not_called()
            self.assertEqual(first['source'], 'savedHtml')
            self.assertEqual(first['url'], SHORT)
            self.assertEqual(first['text'], '第一段 😀')
            self.assertEqual(first['text'] + tail['text'], '第一段 😀\n第二段\n第三行')
            self.assertIsNone(tail['nextOffset'])

    def test_distinguishes_empty_pages_verification_and_media_only_articles(self):
        for html, expected in (
            ('<div>请完成安全验证</div>', 'ARTICLE_ACCESS_REQUIRED'),
            ('<h1 id="activity-name">文章已删除</h1>', 'ARTICLE_UNAVAILABLE'),
        ):
            with self.subTest(expected=expected), patch.object(article, 'fetch_html', return_value=(html, SHORT)):
                with self.assertRaises(article.ArticleError) as error:
                    article.read_article({'url': SHORT})
                self.assertEqual(error.exception.code, expected)
        html = '<meta property="og:title" content="图文"><div id="js_content"><img src="image"></div>'
        with patch.object(article, 'fetch_html', return_value=(html, SHORT)):
            result = article.read_article({'url': SHORT})
        self.assertEqual(result['text'], '')
        self.assertTrue(result['hasMedia'])

    def test_bounded_html_and_non_article_files(self):
        with patch.object(article, 'MAX_HTML_BYTES', 4):
            with self.assertRaises(article.ArticleError) as error:
                article.read_html(BytesIO(b'12345'))
            self.assertEqual(error.exception.code, 'ARTICLE_TOO_LARGE')
        with self.assertRaises(article.ArticleError) as error:
            article.read_article({'htmlFile': str(Path.cwd() / 'account.json')})
        self.assertEqual(error.exception.code, 'INVALID_ARTICLE_FILE')
