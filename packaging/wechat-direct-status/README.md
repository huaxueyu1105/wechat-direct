# 微信直连连接诊断与版本查询

通过本地 stdio MCP 提供 `wechat_connector_status` 和 `wechat_connector_compatibility`。前者返回服务状态，后者返回随包发布的微信目标版本和平台，并可比较手动填写的版本号。运行服务需要 Node.js 22+。

在安装包解压目录运行 `node .\mcp-config.mjs minimax-code` 或 `node .\mcp-config.mjs workbuddy` 生成 stdio 配置。支持本地插件目录的 MiniMax Code 构建也可将本文件夹复制到 `mcode plugin marketplace list` 所列的 `local` 目录，再刷新 `/plugins`。
