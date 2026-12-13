<div align="center">

# Bookcast

多 Agent 播客与抖音爆款文案生成平台

![CI](https://github.com/JaJum/bookcast/actions/workflows/ci.yml/badge.svg)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-TypeScript-61DAFB?logo=react&logoColor=black)
![AutoGen](https://img.shields.io/badge/AutoGen-Multi--Agent-5B4BDB)
![MCP](https://img.shields.io/badge/MCP-Tools-111111)
![DeepSeek](https://img.shields.io/badge/DeepSeek-Flash-4D6BFE)
![License](https://img.shields.io/badge/License-MIT-green)

</div>

## 整体架构

![播客架构图](docs/architecture-podcast.svg)

![抖音爆款架构图](docs/architecture.svg)


多 Agent 播客与抖音爆款文案生成平台：从主题找书、资料研究，到文稿生成、评审、配音、发布包，一条链路走完。

## 两个栏目

### 播客
策划 → 研究（搜索+证据筛选）→ 撰稿 → 评审，多轮改稿。支持 1-4 人、中文/英文、自定义音色复刻与 TTS 配音。

### 抖音爆款
2-3 分钟单人命运反差文案，聚焦单个人物或事件（如「罗辑人物传」「古筝行动」），对标抖音爆款解读形态：
- 开场结局钩子 / 环境定调，命运反差句式推进
- 名场面与标志台词必写锚点，重新定义式金句，观众代入，留白收尾
- 评审按文学感优先的爆款标准打分（钩子/细节/代入/节奏）
- 生成附发布包：标题、封面大字、简介、话题、置顶评论、封面图提示词、配音情绪标注、合集连载规划
- 字幕 SRT 导出、一键复制口播稿、低沉男声旁白预设

## 技术栈
- 后端：FastAPI + RQ/Redis + AutoGen 多 Agent + MCP 搜索工具
- 前端：React + TypeScript（深色模式一键切换）
- 模型：OpenAI 兼容接口，针对 DeepSeek Flash（阿里云百炼）专项适配——分环节思考档位、JSON 模式、关思考防空正文
- TTS：CosyVoice2（SiliconFlow），支持自定义音色复刻

## 快速开始

### Docker（推荐）
```bash
cp backend/.env.example backend/.env   # 填入 LLM/TTS/搜索 API key
docker compose up --build             # API+3个Worker+Redis+前端
# 打开 http://127.0.0.1:5173
```

### 本地开发
环境：Python 3.12、Node 20 LTS、Redis 7。
```bash
# 后端
cd backend && pip install -r requirements.txt && cp .env.example .env
python -m alembic upgrade head
uvicorn app.main:app --port 8000
# 三个 Worker（各开一个终端）
python worker.py --queue research
python worker.py --queue podcast
python worker.py --queue audio
# 前端
cd frontend && npm ci && npm run dev   # http://localhost:5173
# MCP 工具（可选）
cd backend/mcp-servers && npm install   # Windows 需 Node 20 LTS，见 issue #19
```

### 环境变量（backend/.env）
| 变量 | 说明 |
|---|---|
| LLM_API_KEY / LLM_BASE_URL / LLM_MODEL | 大模型（OpenAI 兼容，默认 DeepSeek Flash） |
| TTS_API_KEY | CosyVoice 配音（SiliconFlow） |
| TAVILY_API_KEY | 搜索 |
| REDIS_URL | 任务队列 |
| DATABASE_URL | 默认 SQLite |
| AUTH_REGISTRATION_CODE | 注册口令（不设则禁止注册） |

### 测试
```bash
cd backend && python -m pytest tests -q
cd frontend && npm run build
```

### 常见错误
- 任务一直排队：检查三个 Worker 是否启动，`GET /health/deep` 看 workers.missing
- Windows 任务秒失败：确认已更新到含 WindowsWorker 的版本（TimerDeathPenalty）
- 生成为空：推理模型思考耗尽 token，确认 LLM_ENABLE_THINKING 配置

## 说明
本项目源于与同学合作的校企合作项目，现为独立维护版本，重点发展抖音爆款栏目。



AutoGen DiGraph 编排，搜索走 MCP 工具，任务队列 RQ/Redis，前端 React+TS。

## 生成样例（抖音爆款·罗辑）

> 他白天混课堂，晚上混夜店，只想舒服地过完这辈子。却成了整个三体文明，点名要杀的人。
> ……五十四年，他对着一堵墙坐着，握着两个世界的开关。

发布包自动生成：标题「浪子成了执剑人」、封面大字「最敢同归于尽」、话题、置顶评论、封面图提示词、下一期推荐。

## 成本与耗时
- 单期抖音爆款：约 1-3 分钟生成（DeepSeek Flash，关思考写稿+低思考策划/评审）
- 单期 token 量级：输入数万、输出数千，人民币分级成本
- 播客长稿：按时长与改稿轮次线性增长

## 容量边界与扩展路径
当前架构（SQLite + 单机 Redis/RQ）适合个人与小团队（约 ≤10 并发用户、日生成 ≤200 集）。SQLite 写锁是首要瓶颈：多用户同时生成会排队。扩展路径：① 先加 worker 进程数；② 数据库切 Postgres（改 `DATABASE_URL`，Alembic 迁移已就绪）；③ Redis 独立部署 + 多队列分流。超出此规模请勿直接公网开放注册。

## 完整样例
一集抖音爆款的完整产物（文案+发布包+分镜）见 [docs/sample-episode.md](docs/sample-episode.md)。音频由平台内 CosyVoice 配音生成，克隆仓库后本地生成即可试听。


> 安全残余：资料抓取已做 SSRF 校验（#10），DNS rebinding 的 TOCTOU 窗口未完全消除，公网部署建议出站防火墙兜底。
