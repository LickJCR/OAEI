# OAEI

**开源 AI 代理工程研究所**

英文名称为 **Open-Source AI Agent Engineering Institute**，内部短名为 `OAEI`。OAEI 是整个项目，负责持续发现、核对、测试和吸纳开源 AI 代理项目的工程能力，保留 upstream、热门分支和插件的来源关系。

OAEI 当前的第一个研究组是 **反重力兼容性与账号调度研究组**，英文名称为 **Antigravity Compatibility and Account Scheduling Group**，内部短名为 `AGY-Pool`。AGY-Pool 研究 Antigravity、Gemini CLI 及其兼容层、OAuth 刷新、账号调度、配额和错误状态处理。

## 项目层级

```text
OAEI
└── AGY-Pool
    ├── DISCOVERY-LINEAGE
    ├── AUTH-SCHED
    ├── GOV-SUPPLY
    └── VERIFY-RELEASE
```

工作方向属于 AGY-Pool 内部职责，不单独升格为 OAEI 项目。只有形成独立主题、独立台账和独立发布节奏时，才评估是否建立新的研究组。

## 研究边界

- 直接 OAuth、共享订阅和 Cloud Code 网关只进入研究与合成测试线。
- 台账不保存 access token、refresh token、cookie、client secret 或账号密码。
- 不研究或吸纳反检测、指纹伪装、cookie 提取、session 提取、配额绕过和账号批量生成能力。
- `provider_acceptance` 默认保持 `unknown`。
- 项目进入测试前必须固定仓库、分支、提交或 release。

## 目录

```text
OAEI/
├── README.md
├── project.json
├── MIGRATION.md
└── research_lab/
    ├── institute.json
    ├── groups.json
    ├── README.md
    └── antigravity_pool/
        ├── ledger/
        ├── deploy/
        ├── schemas/
        ├── scripts/
        └── tests/
```

## 自动化维护控制面

OAEI 将维护流程拆成四步。Webhook 和低成本元数据巡检负责发现变化，`automation_plan.py` 负责生成带请求估算、测试范围和回滚点的计划，研究员在主面板确认后才允许应用发布。页面只展示策略和状态，应用动作不能由静态页面无确认触发。

OAEI 源码版本巡检由 `automation_watch.py` 执行。它通过 `git ls-remote` 比较远端 `main` 和当前活动 revision，发现变化后写入 `update-plan.json` 与门户状态文件。这个巡检不会切换版本，也不会重启服务。

审阅通过后使用 `automation_apply.py` 执行一次更新。命令必须同时提供计划中的目标 revision 和 `--execute`，否则只做批准校验。应用动作由现有 root 同步服务完成，服务负责验证、原子切换、健康检查和失败回滚。

当前策略位于 `research_lab/antigravity_pool/ledger/automation-policy.json`。按本地台账估算，25 个唯一项目或组件仓库的全量元数据采集约 125 个 REST 请求，Webhook 定向采集约 5 个请求，12 个家族和 19 个已知成员的谱系采集约 43 个请求。谱系任务和 OpenCodex 源码审计保持 `prepare_only`，一键应用保持 `manual`，递归 Fork 扫描和全局代码搜索保持关闭。

```sh
python3 research_lab/antigravity_pool/scripts/automation_plan.py --json
python3 research_lab/antigravity_pool/scripts/automation_plan.py --job github_metadata_6h --json
```

规划器只读取本地台账和策略文件，不请求 GitHub，也不改写运行中的版本。服务器上的 GitHub PAT 只允许通过 `/etc/oaei-agy-pool/github.env` 注入。认证失败或额度状态未知时，网络任务应停在计划阶段并保留上一份有效快照。当前 collector 已有单轮内 URL 缓存，跨轮 ETag 条件请求仍列为下一版优化，策略文件不会把它标记成已经完成。

## 常用命令

在项目根目录运行：

```sh
python3 research_lab/antigravity_pool/scripts/validate_ledgers.py
python3 -m unittest discover -s research_lab/antigravity_pool/tests -v
python3 research_lab/antigravity_pool/scripts/collect_github.py --dry-run
python3 research_lab/antigravity_pool/scripts/collect_lineage.py --dry-run
python3 research_lab/antigravity_pool/scripts/audit_opencodex.py --dry-run
```

服务器部署材料位于 `research_lab/antigravity_pool/deploy/`。现有服务器业务网关 Caddy 不属于 OAEI 的自动变更范围。

## AGY-Pool 首批项目

首批持续跟踪项目、许可证、活跃度、谱系和 OpenCodex 合成测试证据位于：

```text
research_lab/antigravity_pool/ledger/
```

## 研究组入口

AGY-Pool 的正式定义位于：

- `research_lab/institute.json`
- `research_lab/groups.json`
- `research_lab/antigravity_pool/README.md`
