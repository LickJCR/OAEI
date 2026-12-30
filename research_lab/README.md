# 开源 AI 代理工程研究所

这是 OAEI 项目中的研究所工程目录。研究所负责长期跟踪开源 AI 代理、官方 CLI 桥接、订阅账号调度和相关插件。

当前首个研究组是 **反重力兼容性与账号调度研究组**，英文名为 **Antigravity Compatibility and Account Scheduling Group**，内部短名为 `AGY-Pool`。研究范围覆盖 Antigravity、Gemini CLI 及其账号池、调度器、OAuth 刷新、配额和错误状态机。

研究所采用三级结构。研究所是最高层，AGY-Pool 是与未来其他研究组并列的研究组，项目发现、身份调度、合规规则、验证版本属于 AGY-Pool 下面的工作方向。工作方向不单独升格为研究组，只有形成独立主题、独立台账和独立发布节奏时才升级。

AGY-Pool 当前保留四个工作方向。

- `DISCOVERY-LINEAGE` 负责项目发现、活跃度和 upstream/fork/插件谱系。
- `AUTH-SCHED` 负责 OAuth、账号调度、配额和 401/403/429 等状态机。
- `GOV-SUPPLY` 负责许可证、供应链和官方规则变化。
- `VERIFY-RELEASE` 负责沙箱回归、能力对比、台账和版本发布。

## 目录

```text
research_lab/
├── institute.json
├── groups.json
└── antigravity_pool/
    ├── README.md
    ├── ledger/
    │   ├── projects.json
    │   ├── families.json
    │   ├── branches.json
    │   ├── lineage.json
    │   ├── audits/
    │   │   ├── opencodex-account-pool.json
    │   │   ├── opencodex-bun-synthetic.json
    │   │   ├── github-webhook-smoke.json
    │   │   └── github-webhook-targeted-collector.json
    │   └── schedules.json
    ├── deploy/
    │   ├── oaei-agy-pool-collector.service
    │   ├── oaei-agy-pool-collector.timer
    │   ├── oaei-agy-pool-lineage.service
    │   ├── oaei-agy-pool-lineage.timer
    │   ├── oaei-agy-pool-opencodex-audit.service
    │   ├── oaei-agy-pool-opencodex-audit.timer
    │   ├── oaei-agy-pool-webhook.service
    │   ├── oaei-agy-pool-webhook-worker.service
    │   ├── oaei-agy-pool-webhook-worker.timer
    │   ├── oaei-agy-pool-webhook.caddy.fragment
    │   ├── GITHUB_WEBHOOK_INGRESS_PLAN.md
    │   └── github.env.example
    ├── schemas/
    │   └── project-ledger.schema.json
    ├── scripts/
    │   ├── collect_github.py
    │   ├── collect_lineage.py
    │   ├── audit_opencodex.py
    │   ├── run_opencodex_synthetic.py
    │   ├── github_webhook_receiver.py
    │   ├── validate_ledgers.py
    │   └── github_webhook_worker.py
    └── tests/
        ├── test_ledgers.py
        └── test_webhooks.py
```

## 台账命令

在 OAEI 项目根目录运行。

```sh
python3 research_lab/antigravity_pool/scripts/validate_ledgers.py
python3 research_lab/antigravity_pool/scripts/collect_github.py --dry-run
python3 research_lab/antigravity_pool/scripts/collect_github.py --write
python3 research_lab/antigravity_pool/scripts/run_collection.py
python3 research_lab/antigravity_pool/scripts/collect_lineage.py --dry-run
python3 research_lab/antigravity_pool/scripts/audit_opencodex.py --dry-run
python3 -m unittest research_lab.antigravity_pool.tests.test_ledgers
```

采集脚本默认只读取 GitHub 公共仓库 metadata、默认分支最近提交、最新 release、许可证 endpoint 和分支快照。`--write` 才会写入台账。可以通过 `GITHUB_TOKEN` 提高 GitHub API 的限额，脚本不会把 token 写入文件或输出到日志。

## 研究边界

- 直接 OAuth 或 Cloud Code 网关默认为研究线，不能自动进入主用版本。
- 研究台账不保存 access token、refresh token、cookie、client secret 或账号密码。
- 不研究或吸纳反检测、指纹伪装、cookie 提取、session 提取、配额绕过和账号批量生成能力。
- `provider_acceptance` 默认是 `unknown`。源码通过和 provider 接受是两项独立状态。
- 任何项目都必须固定仓库、分支、提交或 release 后才能进入测试。
