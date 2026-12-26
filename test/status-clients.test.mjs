import test from 'node:test';
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {cp, copyFile, mkdtemp, mkdir, readFile, rm, stat} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {isAbsolute, join} from 'node:path';
import {fileURLToPath} from 'node:url';

const packageName = 'wechat-direct-status';
const packageSource = fileURLToPath(new URL('../packaging/wechat-direct-status/', import.meta.url));
const generator = fileURLToPath(new URL('../packaging/mcp-config.mjs', import.meta.url));
const statusTool = 'wechat_connector_status';
const compatibilityTool = 'wechat_connector_compatibility';
const compatibility = JSON.parse(await readFile(join(packageSource, 'compatibility.json'), 'utf8'));

function run(command, args, options = {}) {
  const child = spawnSync(command, args, {encoding: 'utf8', windowsHide: true, timeout: 15000, ...options});
  assert.ifError(child.error);
  return child;
}

function output(command, args, options) {
  const child = run(command, args, options);
  assert.equal(child.status, 0, child.stderr);
  return child.stdout.trim();
}

async function createFixture(t) {
  const root = await mkdtemp(join(tmpdir(), '微信 插件 MCP-'));
  t.after(() => rm(root, {recursive: true, force: true}));
  return root;
}

function checkProtocol({command, args}, cwd, protocolVersion) {
  const fakeState = join(cwd, '合成 微信状态');
  const call = (id, name, args = {}) => ({id, method: 'tools/call', params: {name, arguments: args}});
  const requests = [
    {id: 1, method: 'initialize', params: {protocolVersion, capabilities: {}, clientInfo: {name: '合成客户端', version: '1'}}},
    {method: 'notifications/initialized'},
    {id: 2, method: 'ping'},
    {id: 3, method: 'tools/list'},
    call(4, statusTool),
    call(5, compatibilityTool),
    call(6, compatibilityTool, {clientVersion: compatibility.targetVersion}),
    call(7, compatibilityTool, {clientVersion: '0.0.0.0'}),
    call(8, compatibilityTool, {clientVersion: 'invalid-version'}),
    call(9, compatibilityTool, {extra: '合成数据'}),
    call(10, statusTool, {extra: '合成数据'}),
    call(11, 'wechat_messages'),
    call(12, 'wechat_contacts'),
    call(13, 'wechat_send_text'),
    call(14, 'wechat_schedule_create'),
  ];
  const input = requests.map(request => JSON.stringify({jsonrpc: '2.0', ...request})).join('\n') + '\n';
  const replies = output(command, args, {
    cwd,
    input,
    env: {
      PATH: process.env.PATH,
      SystemRoot: process.env.SystemRoot,
      LOCALAPPDATA: fakeState,
      WECHAT_DIRECT_DATA: fakeState,
    },
  }).split('\n').map(JSON.parse);
  assert.deepEqual(replies.map(reply => reply.id), requests.filter(request => request.id).map(request => request.id));
  const [hello, ping, list, status, target, matching, mismatching, ...rejected] = replies;
  assert.equal(hello.result.protocolVersion, protocolVersion);
  assert.equal(hello.result.serverInfo.name, packageName);
  assert.deepEqual(ping.result, {});
  assert.deepEqual(list.result.tools.map(tool => tool.name), [statusTool, compatibilityTool]);
  assert.ok(list.result.tools.every(tool => tool.annotations.readOnlyHint));
  const expected = [
    {ok: true, transport: 'stdio', scope: 'connection-diagnostics'},
    compatibility,
    {...compatibility, clientVersion: compatibility.targetVersion, matchesTargetVersion: true},
    {...compatibility, clientVersion: '0.0.0.0', matchesTargetVersion: false},
  ];
  for (const [index, reply] of [status, target, matching, mismatching].entries()) {
    assert.equal(reply.result.isError, false);
    assert.deepEqual(JSON.parse(reply.result.content[0].text), expected[index]);
    assert.deepEqual(reply.result.structuredContent, protocolVersion >= '2025-06-18' ? expected[index] : undefined);
  }
  assert.ok(rejected.every(reply => reply.error.code === -32602));
  return assert.rejects(stat(fakeState), {code: 'ENOENT'});
}

test('source connector publishes only the supported platform and release target', async () => {
  const file = new URL('../plugin/runtime/support.json', import.meta.url);
  const {clientVersion, platform} = JSON.parse(await readFile(file, 'utf8'));
  assert.deepEqual(compatibility, {targetVersion: clientVersion, platform});
});

test('MiniMax Code local package launches its contained stdio server after copying', async t => {
  const root = await createFixture(t);
  const marketplace = join(root, '本地 插件');
  await mkdir(marketplace);
  const installed = join(marketplace, packageName);
  await cp(packageSource, installed, {recursive: true});

  const manifest = JSON.parse(await readFile(join(installed, 'plugin.json'), 'utf8'));
  const config = JSON.parse(await readFile(join(installed, 'mcp.json'), 'utf8'));
  assert.equal(manifest.$schema, 'https://agent-plugins.org/schemas/1.0.0/plugin.schema.json');
  assert.equal(manifest.name, packageName);
  assert.equal(config.$schema, 'https://agent-plugins.org/schemas/1.0.0/mcp.schema.json');
  const entry = config.mcpServers[packageName];
  assert.deepEqual(entry, {type: 'stdio', command: 'node', args: ['${PLUGIN_ROOT}/mcp-status.mjs']});
  const args = entry.args.map(arg => arg.replace('${PLUGIN_ROOT}', installed));
  await checkProtocol({...entry, args}, root, '2025-11-25');
});

for (const [client, protocol] of [['minimax-code', '2025-03-26'], ['workbuddy', '2024-11-05']]) {
  test(`${client} source config starts stdio with an absolute executable and script`, async t => {
    const root = await createFixture(t);
    const config = JSON.parse(output(process.execPath, [generator, client], {cwd: root}));
    const entry = config.mcpServers[packageName];
    assert.deepEqual(entry, {type: 'stdio', command: process.execPath, args: [join(packageSource, 'mcp-status.mjs')]});
    assert.ok(isAbsolute(entry.command) && isAbsolute(entry.args[0]));
    await checkProtocol(entry, root, protocol);
  });
}

test('direct configs and checks work from an extracted bundle without the WeChat backend', async t => {
  const root = await createFixture(t);
  const bundle = join(root, '解压 的安装包');
  await mkdir(bundle);
  await cp(packageSource, join(bundle, packageName), {recursive: true});
  const bundledGenerator = join(bundle, 'mcp-config.mjs');
  await copyFile(generator, bundledGenerator);

  for (const client of ['minimax-code', 'workbuddy']) {
    const config = JSON.parse(output(process.execPath, [bundledGenerator, client], {cwd: root}));
    const entry = config.mcpServers[packageName];
    assert.deepEqual(entry.args, [join(bundle, packageName, 'mcp-status.mjs')]);
    await checkProtocol(entry, root, '2025-06-18');
    assert.match(output(process.execPath, [bundledGenerator, client, '--check'], {cwd: root}), /两项工具调用正常/);

    const rejected = run(process.execPath, [bundledGenerator, client, '--full-access'], {cwd: root});
    assert.equal(rejected.status, 1);
    assert.equal(rejected.stdout, '');
  }
});
