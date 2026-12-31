# AGY-Pool server deployment

The first deployment target is the SSH alias `thinklog-claude-test`.

The combination catalog keeps six distinct gateway and management stacks. `ledger/overlays.json` records plugins and desktop companions, while Home database choices and CPAMP modes stay under each combination's variants. The current compose stack materializes only `stack-cpa-native` as deployed, together with the separate official project containers documented by the navigation page. Candidate combinations are research records and are not started automatically.

The deployment keeps the OAEI checkout under `/opt/oaei-agy-pool/source/OAEI`, immutable validated releases under `/opt/oaei-agy-pool/releases/<commit>`, and an atomic `/opt/oaei-agy-pool/app` link to the active `research_lab/antigravity_pool` tree. Writable ledger state remains under `/var/lib/oaei-agy-pool/ledger`. The collector, lineage, audit and webhook services run as the non-login `oaei` system user.

The root-owned synchroniser at `/opt/oaei-agy-pool/sync_oaei_repo.py` is an approved-apply action. It fetches `LickJCR/OAEI` `main`, runs Python compilation, ledger validation and the AGY-Pool unit tests, then materialises a release. The app link changes only after validation succeeds. A webhook restart failure restores the previous release and writes `/var/lib/oaei-agy-pool/deploy/last_failure.json`. The active and previous revisions are recorded in `/var/lib/oaei-agy-pool/deploy/active.json`. The collector, lineage and audit units do not require this synchroniser, so a metadata run cannot silently publish a new OAEI release.

After validation, the synchroniser also atomically updates the existing portal root with `site/index.html` and the canonical `research_lab/antigravity_pool/ledger/research-taxonomy.json` as `portal/site/research-taxonomy.json`. The page reads the ledger at runtime. The Caddyfile and its existing routes remain unchanged. If a later service restart fails, the previous portal assets are restored with the previous release.

Collector, lineage and webhook worker writes call `scripts/sync_taxonomy.py`. The reconciler keeps the manual three-layer classification, records component and project observations, folds in branch snapshots and lineage summaries, and publishes the resulting runtime canonical file to the same portal asset path. The page refreshes this asset on load and every 60 seconds. Unknown components stay in `pending_nodes` until a researcher assigns their layer.

The sync timer stays disabled under the quota-aware profile. Generate and review an update plan first, then start `oaei-agy-pool-sync.service` only for an explicitly approved release.

```sh
sudo systemctl disable --now oaei-agy-pool-sync.timer
sudo systemctl start oaei-agy-pool-sync.service
sudo systemctl status oaei-agy-pool-sync.service --no-pager
```

```sh
sudo systemctl enable --now oaei-agy-pool-collector.timer
sudo systemctl start oaei-agy-pool-collector.service
sudo systemctl status oaei-agy-pool-collector.timer --no-pager
journalctl -u oaei-agy-pool-collector.service -n 100 --no-pager
```

The weekly lineage and OpenCodex audit timers use the same non-login user and state directory.

```sh
sudo systemctl enable --now oaei-agy-pool-lineage.timer
sudo systemctl enable --now oaei-agy-pool-opencodex-audit.timer
sudo systemctl status oaei-agy-pool-lineage.timer oaei-agy-pool-opencodex-audit.timer --no-pager
```

The webhook receiver is deliberately bound to `127.0.0.1:9010` so it does not alter the existing 101ai Caddy gateway. It validates `X-Hub-Signature-256`, deduplicates `X-GitHub-Delivery` in SQLite, and queues only tracked repositories. The worker runs every 30 seconds and invokes targeted metadata collection for push, release, branch and fork events.

The worker has a local budget of 100 targeted REST requests per rolling hour. A five-request event that would exceed the budget stays queued for the next window. Missing GitHub authentication moves collecting events to `blocked_auth` without making an anonymous request.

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
