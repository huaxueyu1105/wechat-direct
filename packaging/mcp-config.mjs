import {spawnSync} from 'node:child_process';
import {existsSync} from 'node:fs';
import {homedir} from 'node:os';
import {join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {parseArgs} from 'node:util';

const connectorClients = ['minimax-code', 'workbuddy'];
const clients = ['kimi', 'gemini', 'claude-desktop', 'claude-code', 'deepseek', ...connectorClients];
const usage = [
  '用法：node mcp-config.mjs <kimi|gemini|claude-desktop|claude-code|deepseek> [--full-access] [--check] [--opencode-v2]',
  '      node mcp-config.mjs <minimax-code|workbuddy> [--check]',
].join('\n');

function checkStdio({command, args, env}, toolNames = []) {
  const requests = [
    {id:1,method:'initialize',params:{protocolVersion:'2025-11-25',capabilities:{},clientInfo:{name:'wechat-direct-check',version:'1'}}},
    {method:'notifications/initialized'},
    {id:2,method:'tools/list'},
  ];
  for (const name of toolNames) {
    requests.push({id: requests.length, method: 'tools/call', params: {name, arguments: {}}});
  }
  const child = spawnSync(command, args, {
    env:env ? {...process.env,...env} : undefined,
    input:requests.map(request => JSON.stringify({jsonrpc:'2.0',...request})).join('\n')+'\n',
    encoding:'utf8', timeout:10000, windowsHide:true,
  });
  if (child.error || child.status !== 0) throw new Error(child.error?.message || child.stderr || 'MCP 服务启动失败。');
  return child.stdout.trim().split('\n').map(line => JSON.parse(line));
}

async function main() {
  const {values, positionals} = parseArgs({allowPositionals:true, options:{
    'full-access':{type:'boolean'}, 'opencode-v2':{type:'boolean'}, check:{type:'boolean'}, help:{type:'boolean'},
  }});
  if (values.help) return console.log(usage);
  const [client] = positionals;
  if (positionals.length !== 1 || !clients.includes(client) || (values['opencode-v2'] && client !== 'deepseek')) {
    throw new Error(usage);
  }

  if (connectorClients.includes(client)) {
    if (values['full-access']) throw new Error('MiniMax Code 和 WorkBuddy 的配置仅开放诊断和公开兼容信息。');
    const name = 'wechat-direct-status';
    const toolNames = ['wechat_connector_status', 'wechat_connector_compatibility'];
    const directory = new URL('./wechat-direct-status/', import.meta.url);
    const entry = {
      type: 'stdio',
      command: process.execPath,
      args: [fileURLToPath(new URL('mcp-status.mjs', directory))],
    };
    if (!existsSync(entry.args[0]) || !existsSync(new URL('compatibility.json', directory))) {
      throw new Error('缺少 stdio 服务文件，请使用完整源码或含该服务的安装包。');
    }
    if (!values.check) return console.log(JSON.stringify({mcpServers:{[name]:entry}}, null, 2));
    const [initialized, listed, status, compatibility] = checkStdio(entry, toolNames);
    const tools = listed?.result?.tools;
    if (initialized?.result?.serverInfo?.name !== name || initialized.result.protocolVersion !== '2025-11-25'
        || tools?.length !== toolNames.length || !toolNames.every(name => tools.some(tool => tool.name === name))
        || status?.result?.structuredContent?.ok !== true
        || typeof compatibility?.result?.structuredContent?.targetVersion !== 'string') {
      throw new Error(`${client} 本地 MCP 自检失败。`);
    }
    return console.log(`${client} 本地 MCP 握手、工具发现和两项工具调用正常。`);
  }

  const bundleScripts = new URL('./plugins/wechat-desktop/scripts/', import.meta.url);
  const scripts = existsSync(new URL('mcp-server.mjs', bundleScripts))
    ? bundleScripts
    : new URL('../plugin/scripts/', import.meta.url);
  const {pythonPath} = await import(new URL('wechat.mjs', scripts));
  const command = process.execPath;
  const args = [fileURLToPath(new URL('mcp-server.mjs', scripts))];
  if (!values['full-access']) args.push('--read-only');
  const env = {
    WECHAT_DIRECT_PYTHON:pythonPath(),
    LOCALAPPDATA:process.env.LOCALAPPDATA || join(homedir(), 'AppData', 'Local'),
    ...(process.env.WECHAT_DIRECT_DATA ? {WECHAT_DIRECT_DATA:resolve(process.env.WECHAT_DIRECT_DATA)} : {}),
  };
  const stdio = {command, args, env};

  if (values.check) {
    const [initialized, listed] = checkStdio(stdio);
    const tools = listed?.result?.tools;
    if (initialized?.result?.protocolVersion !== '2025-11-25' || !tools?.some(tool => tool.name === 'wechat_status')
        || tools.some(tool => tool.name === 'wechat_send_text') !== Boolean(values['full-access'])) {
      throw new Error('MCP 握手或工具权限检查失败。');
    }
    return console.log(`MCP 连接正常，发现 ${tools.length} 个${values['full-access'] ? '' : '查询'}工具。`);
  }

  const name = 'wechat_direct';
  if (client === 'deepseek') {
    const local = {type:'local', command:[command,...args], environment:env};
    const mcp = values['opencode-v2']
      ? {servers:{[name]:{...local,codemode:false}}}
      : {[name]:{...local,enabled:true,timeout:125000}};
    return console.log(JSON.stringify({mcp},null,2));
  }
  const config = {mcpServers:{[name]:{
    ...stdio,
    ...(client === 'claude-code' ? {type:'stdio'} : {}),
    ...(client === 'gemini' ? {timeout:125000,trust:false} : {}),
    ...(client === 'kimi' ? {toolTimeoutMs:125000} : {}),
  }}};
  console.log(JSON.stringify(config,null,2));
}

main().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
