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
