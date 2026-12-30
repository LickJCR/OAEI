# 反重力兼容性与账号调度研究组

内部短名 `AGY-Pool`。本组维护 Antigravity、Gemini CLI 以及相关官方 CLI 桥接、HTTP 网关、账号调度器和插件的可追溯研究台账。

## 首批持续跟踪项目

| 项目 | 角色 | 当前基线 | 许可证 | 活跃度 | 相对风险 |
| --- | --- | --- | --- | --- | --- |
| [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) | upstream root | `main` / `ca3da71` | MIT | S | R4 |
| [Sub2API](https://github.com/Wei-Shaw/sub2api) | upstream root | `main` / `bc026cc` | LGPL-3.0 | S | R4 |
| [antigravity-claude-proxy](https://github.com/badrisnarayanan/antigravity-claude-proxy) | upstream root | `main` / `d208770` | MIT | A | R4 |
| [OpenCodex](https://github.com/lidge-jun/opencodex) | upstream root / source-verified pool | `dev` / `f6d25d1` | MIT | A+ | R4 |
| [OmniRoute](https://github.com/cheaper-inference/OmniRoute) | upstream root | `release/v3.8.57` | MIT | S | R4 |
| [ebi-agent-chat-relay](https://github.com/ebibibi/ebi-agent-chat-relay) | official CLI relay | `main` / `bd3e56d` | MIT | A- | R2 |

风险等级是研究室内部相对标签。它不表示 provider 的统计封禁概率。直接 OAuth、Cloud Code HTTP 网关和跨用户订阅池默认为高风险。官方 CLI relay 也需要单独遵守账号所有权和共享限制。

## 首批 20 个组合

项目台账记录“项目是什么”，组合台账记录“核心、管理器和插件如何组成一个可部署或可测试单元”。同一个 CPA 核心搭配不同管理器时，必须建立不同的组合 ID。`CPA Home + HMC`、`CPA + CPA Manager Plus`、`CPA + CPA-Dashboard` 和带 `antigravity-priority` 的变体不会合并成一条记录。

首批组合定义在 `ledger/combinations.json`，组件来源定义在 `ledger/components.json`。组合状态分为 `deployed`、`candidate`、`hold` 和 `deferred`。只有 `deployed` 组合进入 GHELP 容器栈，候选组合先经过源码、许可证、兼容性和沙箱回归。

当前首批 20 个组合中只有 `c01-cpa-native-panel` 已在 GHELP 技术部署。其余组合已经进入持续研究台账，后续按照管理器边界单独建镜像、单独做账号授权和单独记录回滚点。

## 研究边界

- 台账不保存 access token、refresh token、cookie、client secret 或账号密码。
- 直接 OAuth 项目只进入源码研究和合成测试线。
- 不吸纳反检测、指纹伪装、cookie 或 session 提取、配额绕过和账号批量生成能力。
- `provider_acceptance` 默认是 `unknown`。源码通过和 provider 接受是两项独立状态。
- 所有项目必须固定仓库、分支、提交或 release 后才能进入测试。

## 台账文件

`ledger/projects.json` 是项目台账。`ledger/components.json` 是核心、管理器、插件、监控器和工具的组件台账。`ledger/combinations.json` 是首批 20 个组合台账。`ledger/families.json` 记录 upstream、fork 和插件家族。`ledger/branches.json` 记录分支、派生实现和管理面。`ledger/lineage.json` 保存 GitHub fork、parent、source 和许可证复核快照。`ledger/audits/opencodex-account-pool.json` 保存 OpenCodex 固定提交的源码和公开 issue 复核。`ledger/audits/opencodex-bun-synthetic.json` 保存 Bun 合成测试摘要和日志哈希。`ledger/audits/github-webhook-smoke.json` 保存本地签名、去重和 worker 回归摘要。`ledger/audits/github-webhook-targeted-collector.json` 保存配额恢复后 push、release 定向 collector 的真实 GitHub REST metadata 回归。`ledger/schedules.json` 记录持续采集、Webhook 入队和复核周期。`schemas/project-ledger.schema.json` 与 `schemas/combination-ledger.schema.json` 描述机器可读字段。

OpenCodex 当前结论是 `source_verified_conditional`。源码已经覆盖 `google-antigravity` 的两账号以上 OAuth failover、账号选择、refresh、401、403、429、单次 5xx 轮换和聚合健康状态。固定提交 `f6d25d1c56fa7a0d53c8cff2de36871c5be891d0` 在服务器 Bun 1.5.0 下完成 6 个本地合成测试文件，共 258 项通过。测试没有使用真实账号、provider 请求或凭据，provider 接受仍保持 `unknown`。

GitHub Webhook receiver 监听 `127.0.0.1:9010/github/webhook`，校验 `X-Hub-Signature-256`，按 `X-GitHub-Delivery` 去重并把精简事件写入 SQLite。worker 每 30 秒处理队列。`push`、`release`、分支变化和 fork 事件会调用带 `--repo` 的定向 collector，`issues`、`discussion` 和 `ping` 事件只记录状态。现有 `/opt/101ai-https` Caddy 业务网关没有被修改，公开 GitHub Webhook 路由仍是待审批的独立 ingress 工作项。

公开 ingress 方案记录在 `deploy/GITHUB_WEBHOOK_INGRESS_PLAN.md`。该方案优先使用独立 HTTPS hostname，备选为经过审批的精确路径 route。两种方案都保持 receiver 的 localhost 绑定。
