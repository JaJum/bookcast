# MCP servers

需要 Node 20 LTS（见 .nvmrc）。`better-sqlite3`（gutenberg 依赖）在 Node 24 + Windows
无预编译包，会回退 node-gyp 并要求 Visual Studio C++ 工具链。

```bash
nvm use        # 或手动切换到 Node 20 LTS
npm install
```

若必须用 Node 24：安装 Visual Studio Build Tools（"使用 C++ 的桌面开发"工作负载）后重试；
或用 Docker 部署（后端镜像已含 build-essential）。安装失败时研究功能降级为 Tavily/豆包搜索，
不影响播客/抖音生成。
