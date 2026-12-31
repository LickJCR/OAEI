# AGY-Pool server deployment

The research control plane and first-wave portal use the SSH alias `thinklog-claude-test`.
The [L2 test matrix and its navigation page](matrix/README.md) run on the separate G.Help application server.
Verify the intended server with its short hostname and local service health before deploying.
The Mac reaches the matrix through authorized SSH port forwarding.

The combination catalog keeps six distinct gateway and management stacks. `ledger/overlays.json` records plugins and desktop companions, while Home database choices and CPAMP modes stay under each combination's variants. The current compose stack materializes only `stack-cpa-native` as deployed, together with the separate official project containers documented by the navigation page. Candidate combinations are research records and are not started automatically.

The deployment keeps the OAEI checkout under `/opt/oaei-agy-pool/source/OAEI`, immutable validated releases under `/opt/oaei-agy-pool/releases/<commit>`, and an atomic `/opt/oaei-agy-pool/app` link to the active `research_lab/antigravity_pool` tree. Writable ledger state remains under `/var/lib/oaei-agy-pool/ledger`. The collector, lineage, audit and webhook services run as the non-login `oaei` system user.

The root-owned synchroniser at `/opt/oaei-agy-pool/sync_oaei_repo.py` is an approved-apply action. It fetches `LickJCR/OAEI` `main`, runs Python compilation, ledger validation and the AGY-Pool unit tests, then materialises a release. The app link changes only after validation succeeds. A webhook restart failure restores the previous release and writes `/var/lib/oaei-agy-pool/deploy/last_failure.json`. The active and previous revisions are recorded in `/var/lib/oaei-agy-pool/deploy/active.json`. The collector, lineage and audit units do not require this synchroniser, so a metadata run cannot silently publish a new OAEI release.

After validation, the synchroniser also atomically updates the existing portal root with `site/index.html` and the canonical `research_lab/antigravity_pool/ledger/research-taxonomy.json` as `portal/site/research-taxonomy.json`. The page reads the ledger at runtime. The Caddyfile and its existing routes remain unchanged. If a later service restart fails, the previous portal assets are restored with the previous release.

Collector, lineage and webhook worker writes call `scripts/sync_taxonomy.py`. The reconciler keeps the manual three-layer classification, records component and project observations, folds in branch snapshots and lineage summaries, and publishes the resulting runtime canonical file to the same portal asset path. The page refreshes this asset on load and every 60 seconds. Unknown components stay in `pending_nodes` until a researcher assigns their layer.

An approved release stages additions to projects, components, branches and families. Existing observations and local-only entries survive, and conflicting identities stop publication. The staged ledgers are validated together before replacement. Runtime files inherit the ledger directory's owner so the collector and worker can read them after a root-run sync. Rollback restores the previous input files unless a newer writer has changed them.

The sync timer stays disabled under the quota-aware profile. Review the update plan and the Git diff. Pass the reviewed 40-character target to the operator command. The apply command pins both revisions in the deployment directory until the systemd job finishes. A different active revision or fetched commit stops that job before validation. The static portal has no administrative HTTP endpoint.

```sh
sudo systemctl start oaei-agy-pool-source-watch.service
sudo cat /var/lib/oaei-agy-pool/deploy/update-plan.json
sudo /usr/bin/python3 /opt/oaei-agy-pool/app/scripts/automation_apply.py --approve-revision "$REVIEWED_COMMIT" --execute
```

After a successful switch the operator command triggers a fresh source watch. If that check fails, the command reports the active release and a pending portal refresh separately. The portal offers a diff and the pinned operator command only when the active and target revisions match the reviewed plan fields.

The scheduled collector estimates the cost of the actual inventory before network access. If the policy does not allow the run, it exits with code 4. Review the inventory and budget before resuming.

```sh
sudo systemctl enable --now oaei-agy-pool-collector.timer
sudo systemctl start oaei-agy-pool-collector.service
sudo systemctl status oaei-agy-pool-collector.timer --no-pager
journalctl -u oaei-agy-pool-collector.service -n 100 --no-pager
```

The weekly lineage and OpenCodex audit timers stay disabled in the default profile. Inspect their state without enabling them.

```sh
sudo systemctl status oaei-agy-pool-lineage.timer oaei-agy-pool-opencodex-audit.timer --no-pager
```

The webhook receiver is deliberately bound to `127.0.0.1:9010` so it does not alter the existing 101ai Caddy gateway. It validates `X-Hub-Signature-256`, deduplicates `X-GitHub-Delivery` in SQLite, and queues only tracked repositories. The worker runs every 30 seconds and invokes targeted metadata collection for push, release, branch and fork events.

The receiver and worker check the union of project and component repositories. A shared repository triggers a single targeted run covering every matching entry. Component-only events leave the project snapshot unchanged.

The worker reserves five requests in SQLite before each attempt, including retries and delayed deliveries. It allows up to 100 estimated targeted REST requests per rolling hour. Events over budget remain queued. Missing GitHub authentication moves collecting events to `blocked_auth` without making an anonymous request.

```sh
sudo systemctl enable --now oaei-agy-pool-webhook.service
sudo systemctl enable --now oaei-agy-pool-webhook-worker.timer
sudo systemctl status oaei-agy-pool-webhook.service oaei-agy-pool-webhook-worker.timer --no-pager
```

`oaei-agy-pool-webhook.caddy.fragment` is a review-only ingress fragment. It is not applied automatically because `/opt/101ai-https` is an existing business gateway.

The services call the public GitHub REST API. They load an optional root-owned environment file at `/etc/oaei-agy-pool/github.env`. The file should contain only `GITHUB_TOKEN=<fine-grained-token>` and have mode `0640` with owner `root:oaei`. The repository includes `github.env.example` without a real credential. The token is never written to the ledger or printed in logs.

The automation control policy is published beside the portal as `automation-policy.json`. The default profile keeps the webhook receiver, targeted metadata collection, six-hour cached metadata collection, synthetic regression and local plan generation automatic. Weekly lineage and OpenCodex source audit are `prepare_only` and remain disabled as unattended timers until an operator approves the generated plan. Release application is manual and must keep an atomic rollback point. Recursive fork sweeps and global code search are disabled.

`oaei-agy-pool-source-watch.timer` runs `automation_watch.py` every six hours. It compares the public OAEI `main` revision with `/var/lib/oaei-agy-pool/deploy/active.json` and writes `/var/lib/oaei-agy-pool/deploy/update-plan.json` plus the read-only portal status at `automation-status.json`. A detected update stays pending until the operator starts the validated synchroniser.

All three metadata writers fail closed. A partial GitHub response or an unauthenticated rate-limit response leaves the previous valid ledger snapshot in place and marks the systemd unit failed for operator review. The repository synchroniser also fails closed and keeps the previous application release active when candidate validation fails.

## 组合源码版本

版本入口位于 [本机主面板](http://127.0.0.1:18401/#updates)。操作服务绑定 Mac 的 127.0.0.1，校验发起连接的本机用户、Host、Origin 和会话请求头。只允许本机面板和已有的 `http://oaei.localhost:18400` 门户。SSH 目标为 `thinklog-claude-test`，命令固定为降权运行版本控制器。浏览器不能指定服务器、下载地址、提交号、文件路径或命令。

在已验证的服务器版本下，首次使用时可从已核对的首批四份本地 Git 源码建立基线。仅当现有目录和锁定提交完全一致时才使用 seed。已有记录时不得重新 seed。普通刷新使用 report。两者都由 oaei 账号执行。

```sh
sudo -u oaei /usr/bin/python3 -I /opt/oaei-agy-pool/app/scripts/combination_versions.py seed
sudo -u oaei /usr/bin/python3 -I /opt/oaei-agy-pool/app/scripts/combination_versions.py report
```

在 Mac 仓库根目录以当前登录用户安装面板。后续变更本机面板脚本或静态资源后可以再次运行安装器，安装失败会恢复上一版 LaunchAgent 配置。

```sh
python3 research_lab/antigravity_pool/deploy/install_panel_macos.py
launchctl print gui/$(id -u)/org.lickjcr.oaei.panel
```

- 更新候选取自运行台账 projects、components、combinations 和 overlays。Collector、lineage 和 Webhook 调用 taxonomy 发布时同步生成只读摘要。刷新面板只读现有台账，不触发全量采集。
- 点击更新后，服务使用受限 Git 配置按提交浅取公开仓库。版本来源由服务器台账确定，只有状态为 ok 的完整 40 位提交可选。发布标签只用于提醒。所有仓库按组合独立固定，多个角色共用同一仓库时合并为一个源码单元。
- 源码以 git archive 压缩包保存，包含提交树中的文件。不会下载子模块内容、展开 Git LFS 对象或执行构建。版本库为 `/var/lib/oaei-agy-pool/versions`，研究工具从 `current/<组合 ID>/` 取用归档，并参考 `current/manifest.json` 中的提交和 SHA-256。对象按仓库和提交复用。旧版本用于离线回滚，当前没有自动清理。
- 同批次先准备全部源码并验证，再次检查版本和成员关系，用原子链接切换整批。遇到回执不确定时刷新最近操作并核对当前版本。回滚复用保留的归档，校验失败则保持原指针。不会写入 first-wave 源码、运行数据、容器和 Caddy 配置。
- 需要关闭本机操作入口时，执行 `launchctl bootout gui/$(id -u)/org.lickjcr.oaei.panel`。停止本机服务不会更改服务器上已选用的版本。
