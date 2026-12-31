# AGY-Pool first-wave runtime

The first-wave runtime uses the SSH alias `thinklog-claude-test`.
The [L2 test matrix](../matrix/README.md) runs separately on the verified G.Help application host.
Check the host identity before operating either stack.

The stack keeps every project on a loopback-only host port and serves one
navigation page through a small Caddy portal on `127.0.0.1:18400`. The portal
uses `*.oaei.localhost` hostnames so each upstream keeps its own root-relative
dashboard paths and websocket behavior.

Use this first-wave command only if the authorized SSH profile permits local forwarding.

```sh
ssh -N -L 18400:127.0.0.1:18400 thinklog-claude-test
```

Then open `http://oaei.localhost:18400/`. The page links to the six hostnames
below. Each link remains local to the tunnel and reaches only the matching
loopback service on the first-wave host.

| hostname | service | source | host port |
| --- | --- | --- | --- |
| `sub2api.oaei.localhost:18400` | existing Sub2API deployment | `Wei-Shaw/sub2api` | `8080` |
| `cliproxy.oaei.localhost:18400` | CLIProxyAPI | `router-for-me/CLIProxyAPI` | `18317` |
| `agproxy.oaei.localhost:18400` | antigravity-claude-proxy | `badrisnarayanan/antigravity-claude-proxy` | `18318` |
| `opencodex.oaei.localhost:18400` | OpenCodex | `lidge-jun/opencodex` | `18319` |
| `omniroute.oaei.localhost:18400` | OmniRoute | `cheaper-inference/OmniRoute` | `18320` |
| `ebi.oaei.localhost:18400` | Ebi Agent Chat Relay console | `ebibibi/ebi-agent-chat-relay` | `18323` |

The first-wave count is six application entries. Sub2API already has its
PostgreSQL and Redis dependencies. OmniRoute runs its own Redis sidecar. Those
dependency containers are shown separately by Docker and are excluded from the
six application-entry count.

The stack uses the following pinned source or release references from the
AGY-Pool ledger.

```text
CLIProxyAPI              ca3da71e2d62c4a08c41539b24cbb854a0c85db5
antigravity-claude-proxy d208770fa1ab67869506ddfcd10c3f9f2e34fe44
OpenCodex               f6d25d1c56fa7a0d53c8cff2de36871c5be891d0
OmniRoute               v3.8.56
ebi-agent-chat-relay    bd3e56db7585a2b3d2703ca9d5ebfc69ff444831
```

The provision script creates random local management secrets under the server
deployment directory with mode `0600`. It never writes OAuth tokens, refresh
tokens, cookies or client secrets to the OAEI repository. Account login remains
a manual step in each project's own UI.

The portal is deliberately separate from `/opt/101ai-https`. Existing Caddy is
not modified by this stack.
