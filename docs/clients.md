# 在其他 AI 客户端连接微信直连

在运行微信的同一台 Windows x64 电脑上，解压 **2.5.0-dev.3** 或更新的完整安装包。需要微信 4.2.0.13、Node.js 22+ 和 Python 3.12 x64。直接从解压目录运行 `mcp-config.mjs` 即可使用本地 MCP，无需运行用于注册 Codex 的 `install.cmd`。从源码运行时，先按 README 构建安装包，或使用同样构建好的 `plugin/` 运行时。

MiniMax Code 和 WorkBuddy 的独立 stdio 服务使用 Node.js 22+，配置步骤见 [MiniMax Code 和 WorkBuddy](#minimax-code-和-workbuddy)。

## 生成配置

在完整安装包的解压目录打开 PowerShell，按客户端运行其中一条命令。若 Python 3.12 x64 没有加入 PATH，也没有可用的 `py -3.12`，可以先设置 `$env:WECHAT_DIRECT_PYTHON = 'C:\Python312\python.exe'`，路径换成实际位置。

```powershell
node .\mcp-config.mjs kimi
node .\mcp-config.mjs gemini
node .\mcp-config.mjs claude-desktop
node .\mcp-config.mjs claude-code
node .\mcp-config.mjs deepseek
```

在源码根目录运行时，把 `.\mcp-config.mjs` 换成 `.\packaging\mcp-config.mjs`。生成器只输出 JSON。合并配置时只添加或替换 `wechat_direct` 这一项，保留同一文件里的其他设置。配置使用解压位置的绝对路径，移动目录后重新生成。

| 客户端 | 配置和检查 |
| --- | --- |
| Kimi Code CLI | 合并到 `~/.kimi-code/mcp.json`，旧版 Kimi CLI 使用 `~/.kimi/mcp.json`。新会话中用 `/mcp` 查看连接，旧版可用 `kimi mcp test wechat_direct`。 [Kimi Code MCP 文档](https://moonshotai.github.io/kimi-code/zh/customization/mcp.html) |
| Gemini CLI | 合并到 `~/.gemini/settings.json`，重启后运行 `gemini mcp list` 或在会话中输入 `/mcp list`。 [Gemini CLI MCP 文档](https://geminicli.com/docs/tools/mcp-server/) |
| Claude Desktop | 在设置的 Developer 页面打开本地配置，也可编辑 `%APPDATA%\Claude\claude_desktop_config.json`。合并后完全退出并重启 Claude Desktop。 [本地 MCP 配置文档](https://modelcontextprotocol.io/docs/develop/connect-local-servers) |
| Claude Code | 将输出保存为 UTF-8 JSON，如 `wechat-direct.mcp.json`。运行 `claude --mcp-config .\wechat-direct.mcp.json`，会话中用 `/mcp` 检查连接。 [Claude Code MCP 文档](https://code.claude.com/docs/en/mcp) |
| DeepSeek | 将 `deepseek` 的输出合并到 OpenCode 项目目录的 `opencode.json`。OpenCode 1.x 使用 `mcp.wechat_direct`，2.x 生成时加 `--opencode-v2`，使用 `mcp.servers.wechat_direct`。运行 `opencode mcp list` 检查连接，再在 OpenCode 中用 `/connect` 选择 DeepSeek、填写 API Key 并选择模型。 [OpenCode MCP 文档](https://opencode.ai/docs/mcp-servers/) · [DeepSeek 官方接入说明](https://api-docs.deepseek.com/quick_start/agent_integrations/opencode/) |

例如，可用以下 PowerShell 命令生成并启动一次 Claude Code 会话。DeepSeek 也可以使用相同的 Claude Code MCP 配置，再按官方说明将 Claude Code 的模型提供商设为 DeepSeek。 [DeepSeek 接入 Claude Code](https://api-docs.deepseek.com/quick_start/agent_integrations/claude_code/)

```powershell
node .\mcp-config.mjs claude-code | Set-Content -Encoding utf8 .\wechat-direct.mcp.json
claude --mcp-config .\wechat-direct.mcp.json
```

## 查询和发送

外部客户端配置默认只开放查询，例如微信状态、联系人、最近会话、聊天记录、发送结果和定时任务状态。先在客户端请求“查看微信直连状态”。如果尚未绑定账号，在解压目录运行以下命令，填写自己要绑定的微信号。已绑定的 Codex 用户默认共用 `%LOCALAPPDATA%\CodexWeChatDirect` 下的账号绑定、发送记录和任务。

```powershell
node .\plugins\wechat-desktop\scripts\wechat.mjs bind --account '<你的微信号>'
```

需要发送、切换账号、同步表情、管理定时任务等操作时，生成配置时加 `--full-access`，然后重新加载客户端的 MCP 配置。仅在明确授权后发送。同一逻辑发送必须沿用同一 `operationKey`，状态未知时只查询原操作。生成配置和检查连接均不会发送消息或启动定时执行器。

可用 `node .\mcp-config.mjs kimi --check` 检查 Node、Python 和本地 MCP 握手及工具列表，不需要登录模型账号或读取微信数据。配置适用于能启动本地 stdio MCP 的客户端。使用云模型时，客户端可能会把调用所返回的联系人、聊天等内容提交给该模型服务，请按需要缩小查询范围。

## MiniMax Code 和 WorkBuddy

这两个入口提供以下只读工具。生成配置和本地自检只需 Node.js 22+。

- `wechat_connector_status` 返回 stdio MCP 服务的运行状态。
- `wechat_connector_compatibility` 返回发布包的微信目标版本和平台。可传入 `clientVersion` 比较手动填写的四段版本号。比较结果仅表明版本号是否相符。

服务读取随包提供的公开兼容信息。两端的配置均拒绝 `--full-access`，只注册上述两个工具。

在含本适配的安装包解压目录运行对应命令。使用源码时，把 `.\mcp-config.mjs` 换成 `.\packaging\mcp-config.mjs`。

```powershell
node .\mcp-config.mjs minimax-code
node .\mcp-config.mjs workbuddy
```

两条命令都输出 `mcpServers.wechat-direct-status` 下的 stdio 配置。`command` 和脚本使用绝对路径。移动安装目录后重新生成配置。

### MiniMax Code 项目 MCP

1. 将生成的 `wechat-direct-status` 条目合并到要运行 MiniMax Code 的可信项目根目录 `.mcp.json` 的 `mcpServers` 中，保留已有服务器条目。没有该文件时，把生成的 JSON 以无 BOM 的 UTF-8 编码保存为 `.mcp.json`。
2. 从该目录启动 `mcode`，用 `/mcp` 核对项目配置，然后在会话中调用 `wechat_connector_status` 或 `wechat_connector_compatibility` 并查看工具结果。`configured` 表示已读入配置，实际工具发现或调用会触发连接。

支持 `mcode plugin marketplace list` 的构建也可将 `wechat-direct-status` 文件夹复制到命令列出的 `local` 目录，再刷新 `/plugins`。使用源码时，该文件夹位于 `packaging/` 下。官方 0.8.5 CLI 在 Windows 上验证了本地包发现和 MCP 工具发现，实际工具调用通过上面的项目 MCP 配置验证。

[MiniMax Code 项目 MCP 配置](https://github.com/MiniMax-AI/minimax-code/blob/main/packages/local-runtime-v2/docs/project-mcp.md) · [本地插件管理](https://github.com/MiniMax-AI/minimax-code/blob/main/docs/examples.md#4-manage-plugins) · [插件兼容规范](https://github.com/MiniMax-AI/MiniMax-Code-Plugins/blob/main/docs/plugin-compatibility.md)

### WorkBuddy 桌面端自定义连接器

在桌面端打开 **专家·技能·连接器 → 连接器 → 自定义连接器**，添加生成的 MCP 配置。如果界面按字段录入，选择 `stdio`，分别填入 `command` 和 `args`。脚本路径是 `args` 数组中的一个完整参数，路径含空格时也是同一个参数。启用连接器后，在 WorkBuddy 中检查并调用上述工具。

[WorkBuddy 桌面端连接器](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Connector#自定义连接器) · [WorkBuddy stdio MCP 字段](https://open.workbuddy.cn/docs/connector#mcp--skill-接入)

### 本地自检

给生成配置的命令加 `--check`，可在本机完成握手、工具发现和两项工具调用。

```powershell
node .\mcp-config.mjs minimax-code --check
node .\mcp-config.mjs workbuddy --check
```
