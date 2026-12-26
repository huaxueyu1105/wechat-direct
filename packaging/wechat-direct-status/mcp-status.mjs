import {readFileSync} from 'node:fs';
import {createInterface} from 'node:readline';

const serverInfo = {name: 'wechat-direct-status', version: '1.1.0'};
const protocols = ['2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05'];
const readOnlyAnnotations = {readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false};
const versionPattern = '^[0-9]{1,5}(\\.[0-9]{1,5}){3}$';
const isClientVersion = new RegExp(versionPattern);
const {targetVersion, platform} = JSON.parse(readFileSync(new URL('./compatibility.json', import.meta.url), 'utf8'));
const compatibility = {targetVersion, platform};
let protocolVersion;

const statusTool = {
  name: 'wechat_connector_status',
  description: '检查本机 MCP 连接，返回诊断服务的运行状态。',
  inputSchema: {type: 'object', properties: {}, additionalProperties: false},
  annotations: readOnlyAnnotations,
};
const compatibilityTool = {
  name: 'wechat_connector_compatibility',
  description: '查询发布包的微信目标版本和平台，可比较手动填写的四段版本号。',
  inputSchema: {
    type: 'object',
    properties: {clientVersion: {type: 'string', pattern: versionPattern}},
    additionalProperties: false,
  },
  annotations: readOnlyAnnotations,
};

function error(id, code, message) {
  return {jsonrpc: '2.0', id, error: {code, message}};
}

function toolResult(value) {
  const result = {content: [{type: 'text', text: JSON.stringify(value)}], isError: false};
  if (protocolVersion >= '2025-06-18') result.structuredContent = value;
  return result;
}

function handleRequest(request) {
  if (request?.jsonrpc !== '2.0' || typeof request.method !== 'string') {
    return error(null, -32600, 'Invalid request');
  }
  const {id, method, params} = request;
  if (id === undefined) return;
  if (typeof id !== 'number' && typeof id !== 'string') {
    return error(null, -32600, 'Invalid request ID');
  }
  const reply = result => ({jsonrpc: '2.0', id, result});
  switch (method) {
    case 'initialize': {
      const requested = params?.protocolVersion;
      if (typeof requested !== 'string') return error(id, -32602, 'Missing protocol version');
      protocolVersion = protocols.includes(requested) ? requested : protocols[0];
      return reply({protocolVersion, serverInfo, capabilities: {tools: {}}});
    }
    case 'ping':
      return reply({});
    case 'tools/list':
      return reply({tools: [statusTool, compatibilityTool]});
    case 'tools/call': {
      const {name, arguments: args = {}} = params ?? {};
      if (!args || typeof args !== 'object' || Array.isArray(args)) {
        return error(id, -32602, 'Tool arguments must be an object');
      }
      const keys = Object.keys(args);
      if (name === statusTool.name) {
        if (keys.length) return error(id, -32602, 'This tool takes no arguments');
        return reply(toolResult({ok: true, transport: 'stdio', scope: 'connection-diagnostics'}));
      }
      if (name !== compatibilityTool.name) return error(id, -32602, 'Unknown tool');
      if (keys.some(key => key !== 'clientVersion')) return error(id, -32602, 'Unknown argument');
      const {clientVersion} = args;
      if (clientVersion === undefined) return reply(toolResult(compatibility));
      if (typeof clientVersion !== 'string' || !isClientVersion.test(clientVersion)) {
        return error(id, -32602, 'clientVersion must have four numeric components');
      }
      return reply(toolResult({...compatibility, clientVersion, matchesTargetVersion: clientVersion === targetVersion}));
    }
    default:
      return error(id, -32601, 'Method not found');
  }
}

const input = createInterface({input: process.stdin, crlfDelay: Infinity});
const send = response => process.stdout.write(JSON.stringify(response) + '\n');
for await (const line of input) {
  if (line.length > 128 * 1024) {
    send(error(null, -32600, 'Request too large'));
    continue;
  }
  let request;
  try {
    request = JSON.parse(line);
  } catch {
    send(error(null, -32700, 'Invalid JSON'));
    continue;
  }
  const response = handleRequest(request);
  if (response) send(response);
}
