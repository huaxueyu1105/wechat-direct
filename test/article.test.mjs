import test from 'node:test';
import assert from 'node:assert/strict';
import {copyFileSync,existsSync,mkdirSync,mkdtempSync,rmSync,writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';

const scripts = new URL('../plugin/scripts/', import.meta.url);

function directory(t) {
  const root = mkdtempSync(join(tmpdir(), 'wechat-article-test-'));
  t.after(() => rmSync(root, {recursive:true,force:true}));
  return root;
}

function callTool(id, name, args = {}) {
  return {jsonrpc:'2.0',id,method:'tools/call',params:{name,arguments:args}};
}

function run(args, options = {}) {
  const child = spawnSync(process.execPath, args, {encoding:'utf8', windowsHide:true, timeout:10000, ...options});
  assert.ifError(child.error);
  assert.equal(child.status, 0, child.stderr || child.stdout);
  return child.stdout.trim();
}

test('CLI and read-only MCP read a saved article without opening chat state', t => {
  const root = directory(t);
  const html = join(root, '示例公众号.html');
  writeFileSync(html, '<h1 id="activity-name">测试文章</h1><div id="js_content"><p>第一段</p><p>第二段</p></div>');
  // A file at the state path would break any invocation of the chat backend.
  const env = {...process.env, WECHAT_DIRECT_DATA:html};
  const cli = fileURLToPath(new URL('wechat.mjs', scripts));
  const first = JSON.parse(run([cli, 'article', '--html-file', html, '--max-chars', '3'], {env}));
  assert.equal(first.result.text, '第一段');
  const request = callTool(1, 'wechat_article', {htmlFile:html,offset:first.result.nextOffset});
  const server = fileURLToPath(new URL('mcp-server.mjs', scripts));
  const tail = JSON.parse(run([server, '--read-only'], {env,input:JSON.stringify(request)+'\n'}));
  assert.equal(tail.result.isError, false);
  assert.equal(tail.result.structuredContent.result.text, '\n第二段');
  assert.equal(tail.result.structuredContent.result.nextOffset, null);
});

test('latest by name reads one public URL after lookup and labels a blocked preview', t => {
  const root = directory(t);
  const cli = join(root, 'wechat.mjs');
  copyFileSync(new URL('wechat.mjs', scripts), cli);
  const pool = new URL('send-pool.mjs', scripts);
  if (existsSync(pool)) copyFileSync(pool, join(root, 'send-pool.mjs'));
  const id = 'oa:'+'a'.repeat(32);
  writeFileSync(join(root, 'wechat.py'), `
import sys, json
req = json.load(sys.stdin)
assert req.pop("action") == "official-posts" and req.pop("limit") == 1
assert req in ({"query":"测试周刊"}, {"officialId":"${id}"})
path = "First" if "query" in req else "Blocked"
card = {"summary":"推送摘要", "url":"https://mp.weixin.qq.com/s/"+path}
print(json.dumps({"ok":True, "result":{"account":{"officialId":"${id}"}, "articles":[card]}}))
`);
  writeFileSync(join(root, 'article.py'), `
import sys, json
req = json.load(sys.stdin)
assert req.pop("action") == "article"
if req == {"url":"https://mp.weixin.qq.com/s/First", "maxChars":4}:
    print(json.dumps({"ok":True, "result":{"text":"文章正文","url":req["url"]}}))
else:
    assert req == {"url":"https://mp.weixin.qq.com/s/Blocked"}
    print(json.dumps({"ok":False, "error":{"code":"ARTICLE_ACCESS_REQUIRED"}}))
`);
  const result = JSON.parse(run([cli, 'article', '--query', '测试周刊', '--max-chars', '4']));
  assert.equal(result.result.text, '文章正文');
  const blocked = spawnSync(process.execPath, [cli,'article','--official-id',id],
    {encoding:'utf8',windowsHide:true,timeout:10000});
  assert.equal(blocked.status, 2);
  const {error} = JSON.parse(blocked.stdout);
  assert.equal(error.code, 'ARTICLE_ACCESS_REQUIRED');
  assert.equal(error.details.source, 'localPush');
  assert.equal(error.details.card.summary, '推送摘要');
  assert.equal(error.details.card.text, undefined);
  for (const args of [['--url','https://mp.weixin.qq.com/s/First'],['--offset','1'],['--official-id',id]]) {
    const rejected = spawnSync(process.execPath, [cli,'article','--query','测试周刊',...args],
      {encoding:'utf8',windowsHide:true,timeout:10000});
    assert.equal(JSON.parse(rejected.stdout).error.code, 'INVALID_ARGUMENT');
  }
});

test('pending article reads and an overload leave a personal poll and reply runnable', t => {
  const root = directory(t);
  const fixture = join(root, 'scripts');
  mkdirSync(fixture);
  writeFileSync(join(root, 'plugin.json'), '{"version":"test"}');
  const server = join(fixture, 'mcp-server.mjs');
  copyFileSync(new URL('mcp-server.mjs', scripts), server);
  const pool = new URL('send-pool.mjs', scripts);
  if (existsSync(pool)) copyFileSync(pool, join(fixture, 'send-pool.mjs'));
  writeFileSync(join(fixture, 'wechat.mjs'), `
    let activeReads = 0;
    let completeReply;
    const reply = new Promise(resolve => { completeReply = resolve; });
    export async function invoke(request) {
      if (['article','official-accounts','official-posts'].includes(request.action)) {
        activeReads++;
        await reply;
        return {ok:true,result:{title:'模拟文章'}};
      }
      if (request.action === 'sessions') return {ok:true,result:{sessions:[{username:'test-peer'}]}};
      if (request.action === 'poll') return {ok:true,result:{cursor:request.cursor,activeReads}};
      if (request.action === 'send-reply') {
        completeReply();
        return {ok:true,result:{recipientId:request.recipientId,text:request.text,activeReads}};
      }
      throw new Error('Unexpected action');
    }
  `);
  const article = {url:'https://mp.weixin.qq.com/s/TestArticle'};
  for (const second of [callTool(2,'wechat_article',article),callTool(2,'wechat_official_accounts'),
                        callTool(2,'wechat_official_posts',{query:'测试周刊'})]) {
    const input = [
      callTool(1, 'wechat_article', article),
      second,
      callTool(3, 'wechat_article', article),
      callTool(4, 'wechat_sessions'),
      callTool(6, 'wechat_poll', {recipientId:'test-peer',cursor:'original-cursor',timeout:0}),
      callTool(5, 'wechat_send_reply', {recipientId:'test-peer',text:'测试回复',scene:'casual',operationKey:'test-reply'}),
    ].map(row => JSON.stringify(row)).join('\n')+'\n';
    const replies = run([server], {input}).split(/\r?\n/).map(JSON.parse);
    const results = new Map(replies.map(reply => [reply.id, reply]));
    assert.equal(results.size, 6);
    assert.deepEqual(results.get(6).result.structuredContent.result,{cursor:'original-cursor',activeReads:2});
    assert.equal(results.get(3).error.code, -32001);
    assert.deepEqual(results.get(4).result.structuredContent.result.sessions, [{username:'test-peer'}]);
    assert.deepEqual(results.get(5).result.structuredContent.result,
      {recipientId:'test-peer',text:'测试回复',activeReads:2});
    for (const id of [1, 2]) assert.equal(results.get(id).result.structuredContent.result.title, '模拟文章');
  }
});
