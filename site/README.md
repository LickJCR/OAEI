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
