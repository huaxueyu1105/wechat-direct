"""Synthetic snapshots only. No login, personal database or network required."""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugin/scripts'))
import official
from wechat import WeChat, dispatch


URL = 'https://mp.weixin.qq.com/s/First'
ITEM = '<item><title>第一篇</title><url>http://mp.weixin.qq.com/s/First?key=private</url>' \
       '<pub_time>1700000000</pub_time><digest>标题下的摘要</digest></item>'


def card(items=ITEM, publisher='gh_test'):
    return f"""<msg><appmsg><type>5</type><title>不要重复头条</title><url>{URL}</url>
      <mmreader><category>{items}</category><publisher><username>{publisher}</username></publisher></mmreader>
      </appmsg><fromusername>gh_test</fromusername></msg>"""


class OfficialTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.service = WeChat(self.root)
        self.service.live = lambda: {'accountId': 'synthetic-account'}
        # Exercise the real shard and message converters on plain SQLite fixtures.
        self.reader = object.__new__(self.service.module().WeChatDB)
        self.service.reader = lambda: self.reader
        self.reader._db_files = [(name, name, 0) for name in
                                 ('contact.db', 'message_0.db', 'biz_message_0.db', 'biz_message_1.db')]
        self.opened = []

        def readonly(rel):
            self.assertIn(rel, ('contact.db', 'biz_message_0.db', 'biz_message_1.db'))
            self.opened.append(rel)
            db = sqlite3.connect((self.root / rel).as_uri() + '?mode=ro', uri=True)
            db.row_factory = sqlite3.Row
            return db

        self.reader._open = readonly
        with closing(sqlite3.connect(self.root / 'contact.db')) as db:
            db.executescript("""
                CREATE TABLE contact(username, nick_name, alias, remark, local_type, delete_flag, verify_flag);
                CREATE TABLE biz_info(username, type);
                INSERT INTO contact VALUES ('gh_test', '周刊', 'weekly', '我的周刊', 1, 0, 24),
                    ('legacy', '周刊', 'another', '', 1, 0, 8),
                    ('peer', '周刊', 'personal', '', 1, 0, 0),
                    ('gh_gone', '已删除', '', '', 1, 1, 8),
                    ('gh_other', '未关注', '', '', 0, 0, 8),
                    ('gh_orphan', '无记录', '', '', 1, 0, 8);
                INSERT INTO biz_info VALUES ('gh_test', 0), ('legacy', 1), ('peer', 0),
                    ('gh_gone', 0), ('gh_other', 0);
            """)
        self.table = 'Msg_' + hashlib.md5(b'gh_test').hexdigest()
        for shard in (0, 1):
            with closing(sqlite3.connect(self.root / f'biz_message_{shard}.db')) as db:
                db.executescript(f"""
                    CREATE TABLE Name2Id(user_name);
                    INSERT INTO Name2Id VALUES ('gh_test'),('peer');
                    CREATE TABLE {self.table}(local_id INTEGER PRIMARY KEY, local_type, real_sender_id,
                        create_time, message_content, source, packed_info_data, compress_content, server_id, sort_seq);
                """)

    def push(self, shard, seq, xml, sender=1, kind=(5 << 32) + 49):
        with closing(sqlite3.connect(self.root / f'biz_message_{shard}.db')) as db:
            db.execute(f'INSERT INTO {self.table} VALUES(NULL,?,?,0,?,NULL,NULL,NULL,0,?)',
                       (kind, sender, xml, seq))
            db.commit()

    def read(self, action='official-posts', **params):
        return dispatch(self.service, {'action': action, **params})

    def test_directory_pagination_excludes_personal_contacts_and_fails_on_ambiguity(self):
        page = self.read('official-accounts', query='周刊', limit=1)
        self.assertEqual((page['total'], page['exactCount'], page['nextOffset']), (2, 2, 1))
        self.assertIsNone(page['resolvedOfficialId'])
        self.assertNotIn('recipientId', page['accounts'][0])
        with self.assertRaises(official.OfficialError) as error:
            self.read(query='周刊')
        self.assertEqual(error.exception.code, 'OFFICIAL_AMBIGUOUS')
        self.assertEqual(self.read('official-accounts', query='%')['total'], 0)
        self.assertEqual(self.read('official-accounts', query='我的')['exactCount'], 0)
        self.assertEqual(set(self.opened), {'contact.db'})

    def test_official_id_cannot_select_another_account_or_a_personal_chat(self):
        token = self.read('official-accounts', query='weekly')['resolvedOfficialId']
        self.assertRegex(token, '^oa:[0-9a-f]{32}$')
        self.service.live = lambda: {'accountId': 'different-account'}
        for args in ({'officialId': token}, {'query': 'personal'}, {'query': '周'}, {'query': 'gh_gone'}):
            with self.assertRaises(official.OfficialError) as error:
                self.read(**args)
            self.assertEqual(error.exception.code, 'OFFICIAL_NOT_FOUND')
        self.assertEqual(set(self.opened), {'contact.db'})

    def test_malformed_selectors_cannot_invoke_chat_or_open_snapshots(self):
        invalid = [{}, {'officialId': 'peer'}, {'query': ' '}, {'query': 'x', 'limit': True},
                   {'query': 'x', 'offset': -1}, {'query': 'x', 'limit': 51},
                   {'query': 'x', 'recipientId': 'peer'}, {'query': 'x', 'officialId': 'oa:' + 'a'*32}]
        with patch.object(self.service, 'reader', side_effect=AssertionError('unexpected account access')):
            for args in invalid:
                with self.subTest(args=args), self.assertRaises(official.OfficialError):
                    self.read(**args)

    def test_multi_article_cross_shard_order_deduplication_and_safe_links(self):
        self.push(0, 1, card(ITEM.replace('First', 'Old').replace('第一篇', '旧文章')))
        self.push(0, 2, card())
        self.push(1, 3, card(ITEM + """
            <item><title>第二篇</title><summary>摘要二</summary>
              <url><![CDATA[http://mp.weixin.qq.com/s?__biz=YWJj&mid=1&idx=2&sn=abc&uin=private]]></url></item>
            <item><title>外链</title><url>https://example.invalid/s/unsafe</url></item>
            <item><title>已撤回</title><url>https://mp.weixin.qq.com/s/Gone</url><del_flag>1</del_flag></item>"""))
        token = self.read('official-accounts', query='WEEKLY')['resolvedOfficialId']
        with patch('article.fetch_html', side_effect=AssertionError('network access')):
            first = self.read(officialId=token, limit=2)
            tail = self.read(query='我的周刊', offset=first['nextOffset'])
        self.assertEqual(first['total'], 3)
        self.assertEqual([a['title'] for a in first['articles'] + tail['articles']], ['第一篇', '第二篇', '旧文章'])
        self.assertEqual(first['articles'][0], {'title': '第一篇', 'summary': '标题下的摘要',
                         'publishedAt': '2023-11-14T22:13:20+00:00', 'url': URL})
        self.assertEqual(first['articles'][1]['url'], 'https://mp.weixin.qq.com/s?__biz=YWJj&mid=1&idx=2&sn=abc')
        self.assertIsNone(tail['nextOffset'])
        for private in ('private', 'gh_test', 'recipientId', 'cursor', 'serverId', 'operationKey'):
            self.assertNotIn(private, json.dumps(first))
        self.assertFalse((self.root / 'operations.sqlite3').exists())

    def test_ignores_wrong_senders_templates_foreign_publishers_and_unsafe_xml(self):
        self.push(0, 1, card(), sender=2)
        self.push(0, 2, card(publisher='another'))
        self.push(0, 3, card(), kind=1)
        self.push(0, 4, card().replace('<type>5</type>', '<type>109</type>'))
        self.push(0, 5, '<!DOCTYPE msg>' + card())
        self.push(0, 6, '<broken')
        self.push(0, 7, card(ITEM.replace('mp.weixin.qq.com', 'mp.weixin.qq.com.evil')))
        self.assertEqual(self.read(query='weekly')['articles'], [])

    def test_recent_window_and_single_card(self):
        self.push(0, 1, card())
        self.push(1, 2, '<msg><appmsg><type>5</type><title>单篇</title><des>简介</des>'
                   '<url>https://mp.weixin.qq.com/s/Single</url></appmsg></msg>')
        self.push(1, 3, '<msg><appmsg><type>109</type></appmsg></msg>', kind=(109 << 32) + 49)
        with patch.object(official, 'MAX_PUSHES', 1):
            page = self.read(query='weekly')
        self.assertTrue(page['olderPushesOmitted'])
        self.assertEqual([a['summary'] for a in page['articles']], ['简介'])

    def test_missing_business_shard_never_falls_back_to_private_messages(self):
        self.reader._db_files = self.reader._db_files[:2]
        with self.assertRaises(official.OfficialError) as error:
            self.read(query='weekly')
        self.assertEqual(error.exception.code, 'OFFICIAL_FEED_UNAVAILABLE')
        self.assertEqual(self.opened, ['contact.db'])

    def test_contextual_replies_are_blocked_for_official_accounts_only(self):
        self.service.send = Mock(return_value={'mock': True})
        self.service.send_sticker = Mock(return_value={'mock': True})
        for action in ('send-reply', 'send-sticker'):
            for recipient in ('legacy', 'gh_test', 'brandSessionHolder', 'oa:' + 'a'*32):
                with self.subTest(action=action, recipient=recipient), self.assertRaises(official.OfficialError) as err:
                    self.read(action, recipientId=recipient, scene='casual')
                self.assertEqual(err.exception.code, 'OFFICIAL_REPLY_BLOCKED')
        self.service.send.assert_not_called()
        self.service.send_sticker.assert_not_called()
        self.assertEqual(self.read('send-reply', recipientId='peer', scene='thanks')['mock'], True)
        self.service.send.assert_called_once()

    def test_older_contact_schema_does_not_break_personal_reply(self):
        with closing(sqlite3.connect(self.root / 'contact.db')) as db:
            db.executescript('DROP TABLE biz_info; ALTER TABLE contact DROP COLUMN verify_flag;')
        self.service.send = Mock(return_value={'mock': True})
        self.read('send-reply', recipientId='peer', scene='thanks')
        self.service.send.assert_called_once()
