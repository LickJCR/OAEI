# AGY-Pool server deployment

The first deployment target is the SSH alias `thinklog-claude-test`.

The deployment keeps source code under `/opt/oaei-agy-pool/app` and writable ledger state under `/var/lib/oaei-agy-pool/ledger`. The service runs as the non-login `oaei` system user.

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

```sh
sudo systemctl enable --now oaei-agy-pool-webhook.service
sudo systemctl enable --now oaei-agy-pool-webhook-worker.timer
sudo systemctl status oaei-agy-pool-webhook.service oaei-agy-pool-webhook-worker.timer --no-pager
```

`oaei-agy-pool-webhook.caddy.fragment` is a review-only ingress fragment. It is not applied automatically because `/opt/101ai-https` is an existing business gateway.

The services call the public GitHub REST API. They load an optional root-owned environment file at `/etc/oaei-agy-pool/github.env`. The file should contain only `GITHUB_TOKEN=<fine-grained-token>` and have mode `0640` with owner `root:oaei`. The repository includes `github.env.example` without a real credential. The token is never written to the ledger or printed in logs.

All three writers fail closed. A partial GitHub response or an unauthenticated rate-limit response leaves the previous valid ledger snapshot in place and marks the systemd unit failed for operator review.
