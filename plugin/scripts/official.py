"""Read article cards from the bound account's official-account snapshots only."""

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import re
import sqlite3
from xml.etree import ElementTree

MAX_PUSHES = 50
MAX_CARD_CHARS = 1024 * 1024
ID_PATTERN = r'oa:[0-9a-f]{32}'


class OfficialError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def contact_snapshot(reader):
    rel = next((rel for rel, *_ in reader._db_files if Path(rel).name == 'contact.db'), None)
    if not rel:
        raise OfficialError('DATABASE_NOT_READY', '公众号目录暂不可用。')
    return closing(reader._open(rel))


def check_reply_target(service, recipient):
    """Also guard older official accounts whose username does not start with gh_."""
    if not isinstance(recipient, str) or not recipient.strip():
        raise OfficialError('INVALID_ARGUMENT', '请提供已核实的联系人账号。')
    blocked = OfficialError('OFFICIAL_REPLY_BLOCKED', '公众号和订阅号入口不能作为代拟回复的收件人。')
    name = recipient.casefold()
    if name.startswith(('gh_', 'oa:')) or name in ('brandsessionholder', 'brandservicesessionholder'):
        raise blocked
    with contact_snapshot(service.reader()) as db:
        # An older contact schema must not make every personal reply fail.
        columns = {row[1] for row in db.execute('PRAGMA table_info(contact)')}
        if 'verify_flag' in columns:
            match = db.execute('SELECT 1 FROM contact WHERE username=? AND (verify_flag & 8) != 0 LIMIT 1',
                               (recipient,)).fetchone()
        elif db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='biz_info'").fetchone():
            match = db.execute('SELECT 1 FROM biz_info WHERE username=? LIMIT 1', (recipient,)).fetchone()
        else:
            return
        if match:
            raise blocked


def directory(reader, account, query):
    # A business record and the public-account flag are both required. Never
    # resolve a peer just because its nickname matches the requested account.
    with contact_snapshot(reader) as db:
        rows = db.execute("""
            SELECT DISTINCT c.username, c.nick_name, c.alias, c.remark
              FROM contact c JOIN biz_info b ON b.username=c.username
             WHERE c.local_type=1 AND c.delete_flag=0 AND (c.verify_flag & 8) != 0
               AND b.type IN (0,1) AND c.username<>'' AND instr(c.username,'@')=0
             ORDER BY c.nick_name, c.username
        """).fetchall()
    matches = []
    for user, nickname, alias, remark in rows:
        fields = [s.casefold() for s in (nickname, alias, remark, user) if s]
        if query and not any(query in s for s in fields):
            continue
        # The token is deliberately not a chat recipient ID or a poll cursor.
        token = 'oa:' + sha256((account + '\0' + user).encode()).hexdigest()[:32]
        matches.append((user, {'officialId': token, 'name': nickname or alias or remark,
                               'alias': alias or None, 'exact': query in fields}))
    return sorted(matches, key=lambda row: not row[1]['exact'])


def card_url(value):
    from article import ArticleError, public_url

    # Local cards can carry legacy HTTP links. Only HTTPS is ever returned.
    value = value.strip()
    if value.startswith('http://mp.weixin.qq.com/'):
        value = 'https:' + value[5:]
    try:
        return public_url(value)
    except ArticleError:
        return None


def articles(content, user):
    if (not isinstance(content, str) or len(content) > MAX_CARD_CHARS
            or re.search(r'<!\s*(DOCTYPE|ENTITY)', content, re.I)):
        return
    try:
        root = ElementTree.fromstring(content)
    except (ElementTree.ParseError, ValueError):
        return
    app = root.find('./appmsg')
    if root.tag != 'msg' or app is None or app.findtext('type') != '5':
        return
    for publisher in (root.findtext('fromusername'), app.findtext('mmreader/publisher/username')):
        if publisher and publisher.strip() != user:
            return
    # The envelope usually repeats the lead article. Do not fall back to it
    # when an explicit list contains only removed or non-public items.
    items = app.findall('./mmreader/category/item') or [app]
    for item in items[:32]:
        if item.findtext('del_flag', '0') not in ('', '0'):
            continue
        url = card_url(item.findtext('url', ''))
        title = item.findtext('title', '').strip()
        if not url or not title:
            continue
        summary = item.findtext('digest') or item.findtext('summary') or item.findtext('des') or ''
        stamp = item.findtext('pub_time', '').strip()
        published = None
        if re.fullmatch(r'[1-9][0-9]{8,9}', stamp):
            published = datetime.fromtimestamp(int(stamp), timezone.utc).isoformat()
        yield {'title': title[:1000], 'summary': summary.strip()[:2000] or None,
               'publishedAt': published, 'url': url}


def recent_posts(reader, user):
    shards = [rel for rel, *_ in reader._db_files
              if re.fullmatch(r'biz_message_[0-9]+\.db', Path(rel).name)]
    if not shards:
        raise OfficialError('OFFICIAL_FEED_UNAVAILABLE', '本机尚无公众号推送库。可直接用文章链接阅读。')
    pushes = []
    for rel in shards:
        with closing(reader._open(rel)) as db:
            tables = reader._find_msg_tables(user, [db])
            if not tables:
                continue
            maps = reader._shard_maps(tables)
            # Type 49 may encode the app message subtype in its high bits.
            # Exclude service notifications before applying the recent limit.
            rows = reader._shard_rows(tables, 'WHERE local_type IN (?,?)', (49, (5 << 32) | 49),
                                      order_ext=reader._MSG_ORDER_DESC, per_shard_limit=MAX_PUSHES + 1)
            for row in rows:
                message = reader._msg_row_to_dict(row, maps)
                if message['sender_username'] != user:
                    continue
                key = (row['sort_seq'], rel, row['local_id'])
                pushes.append((key, list(articles(message['content'], user))))
    pushes.sort(key=lambda entry: entry[0], reverse=True)
    unique = {}
    for _, items in pushes[:MAX_PUSHES]:
        for item in items:
            unique.setdefault(item['url'], item)
    return list(unique.values()), len(pushes) > MAX_PUSHES


def read(service, request):
    posts = request['action'] == 'official-posts'
    allowed = {'action', 'offset', 'limit', 'query'} | ({'officialId'} if posts else set())
    query = request.get('query', '')
    token = request.get('officialId')
    offset, limit = request.get('offset', 0), request.get('limit', 10)
    if (set(request) - allowed or type(offset) is not int or not 0 <= offset <= 2**31-1
            or type(limit) is not int or not 1 <= limit <= 50
            or not isinstance(query, str) or len(query) > 200 or '\0' in query
            or ('query' in request and not query.strip())
            or ('officialId' in request and (not isinstance(token, str) or not re.fullmatch(ID_PATTERN, token)))
            or (posts and ('query' in request) == ('officialId' in request))):
        raise OfficialError('INVALID_ARGUMENT', '请检查公众号名称、阅读编号和分页参数。')
    reader = service.reader()
    try:
        matches = directory(reader, service.live()['accountId'], query.strip().casefold())
        if not posts:
            exact = [account for _, account in matches if account['exact']]
            result = {'accounts': [account for _, account in matches[offset:offset+limit]],
                      'exactCount': len(exact),
                      'resolvedOfficialId': exact[0]['officialId'] if len(exact) == 1 else None}
            total = len(matches)
        else:
            selected = [(user, account) for user, account in matches
                        if (account['officialId'] == token if token else account['exact'])]
            if not selected:
                raise OfficialError('OFFICIAL_NOT_FOUND', '当前账号未找到精确匹配的公众号，请先查询公众号目录。')
            if len(selected) != 1:
                raise OfficialError('OFFICIAL_AMBIGUOUS', '有多个匹配的公众号，请核实后使用对应的 officialId。')
            user, account = selected[0]
            items, truncated = recent_posts(reader, user)
            result = {'account': account, 'articles': items[offset:offset+limit],
                      'recentPushLimit': MAX_PUSHES, 'olderPushesOmitted': truncated}
            total = len(items)
    except sqlite3.Error:
        raise OfficialError('OFFICIAL_FEED_UNAVAILABLE', '本机公众号目录或推送暂时无法读取。') from None
    return {**result, 'total': total, 'nextOffset': offset + limit if offset + limit < total else None}
