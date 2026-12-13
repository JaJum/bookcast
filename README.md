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
后端与前端分别启动，配置见 `.env.example`。Windows 本地运行细节见仓库历史文档或 issue。

## 说明
本项目源于与同学合作的课程项目，现为独立维护版本，重点发展抖音爆款栏目。

## 架构

```mermaid
flowchart LR
    A[主题/人物] --> B[策划 Planner]
    B --> C[研究 Researcher<br/>搜索+证据筛选]
    C --> D[撰稿 Writer]
    D --> E[评审 Critic<br/>爆款打分]
    E -->|不通过| D
    E -->|通过| F[发布包+配音+字幕]
```

AutoGen DiGraph 编排，搜索走 MCP 工具，任务队列 RQ/Redis，前端 React+TS。

## 生成样例（抖音爆款·罗辑）

> 他白天混课堂，晚上混夜店，只想舒服地过完这辈子。却成了整个三体文明，点名要杀的人。
> ……五十四年，他对着一堵墙坐着，握着两个世界的开关。

发布包自动生成：标题「浪子成了执剑人」、封面大字「最敢同归于尽」、话题、置顶评论、封面图提示词、下一期推荐。

## 成本与耗时
- 单期抖音爆款：约 1-3 分钟生成（DeepSeek Flash，关思考写稿+低思考策划/评审）
- 单期 token 量级：输入数万、输出数千，人民币分级成本
- 播客长稿：按时长与改稿轮次线性增长
