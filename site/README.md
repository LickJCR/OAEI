# OAEI navigation page

`index.html` is the first single-page navigation for the OAEI research institute.

The navigation keeps the institute directory at two levels, then shows a three-layer research taxonomy inside AGY-Pool.

```text
OAEI · 研究所
└── AGY-Pool · 反重力号池
```

The research table expands as `第一层 CPA 核心 → 第二层管理器或行为控制面 → 第三层归属变体、策略和运维工具`. Every second-layer row has a first-layer parent and every third-layer row has a second-layer parent. The canonical data is `research_lab/antigravity_pool/ledger/research-taxonomy.json`.

The page lists the official upstream projects currently in the AGY-Pool ledger and presents a first-wave plan of one isolated Docker container per project. The containers are a deployment plan only. The OAEI collector, lineage, audit and webhook services remain the research control plane on the GHELP server and are not started by this page. The three-layer taxonomy table refreshes its canonical JSON on page load and every 60 seconds.

Open the page locally with a static server from the OAEI root. The page first reads the canonical ledger from `research_lab/antigravity_pool/ledger/research-taxonomy.json` and uses the deployed `research-taxonomy.json` asset as the server-side fallback.

```sh
python3 -m http.server 4174 --directory .
# http://127.0.0.1:4174/site/index.html#taxonomy
```

## 组合更新

[本机操作面板](http://127.0.0.1:18401/#updates) 和已有门户使用同一个首页。维护入口由 Mac 登录用户的 LaunchAgent 提供。门户只从本机操作服务取得写入能力。服务不可用时，静态门户仍能读服务器最近发布的 `combination-versions.json`。

- 展开组合查看研究版本、上游默认分支提交、最新发布标签和关联组合。首次选用前以第一次采集到的提交和标签作为提醒基线。点击提交号可以在 GitHub 查看提交或差异。
- 勾选整组包含核心、管理器和已选用的扩展。单独勾选可选插件才会把它加入该组。冻结组合不能更新。上游只有标签变化且提交未变时只提醒。
- 选择多个组件后点击“更新所选”会直接切换服务器研究源码。以同一仓库提供的内置面板、不同运行模式共用一份源码。跨组合的选择和版本独立。
- “单独回滚”撤销一个组件上一次更新。“回滚上批”只撤销该组合最近一个有效批次中仍生效的变更。首次获取后回滚会恢复未选用状态。
- 这些操作不会切换运行容器、构建或运行上游代码。下方 OAEI 控制面自身的升级仍使用审批命令。

部署和回滚流程见 [部署说明](../research_lab/antigravity_pool/deploy/README.md#组合源码版本)。
