# OAEI navigation page

`index.html` is the first single-page navigation for the OAEI research institute.

The hierarchy is kept at two levels.

```text
OAEI · 研究所
└── AGY-Pool · 反重力号池
```

The page lists the six official upstream projects currently in the AGY-Pool ledger and presents a first-wave plan of one isolated Docker container per project. The six containers are a deployment plan only. The OAEI collector, lineage, audit and webhook services remain the research control plane on the GHELP server and are not started by this page.

Open the page locally with a static server from the OAEI root.

```sh
python3 -m http.server 4174 --directory site
```
