# GitHub Webhook 公开 ingress 方案

## 当前状态

- receiver 已部署在 `127.0.0.1:9010/github/webhook`
- receiver 使用 `X-Hub-Signature-256` 校验签名
- delivery 使用 `X-GitHub-Delivery` 去重
- SQLite 队列位于 `/var/lib/oaei-agy-pool/webhook/events.sqlite3`
- 现有 `/opt/101ai-https` Caddy 业务网关没有修改
- 公开 GitHub Webhook 尚未注册

## 推荐方案

为研究室使用单独的 HTTPS 主机名，避免把研究室 ingress 混入现有业务域名的默认路由。

```text
GitHub Webhook
  -> https://<dedicated-webhook-host>/oaei/github/webhook
  -> Caddy dedicated host or explicitly approved route
  -> 127.0.0.1:9010/github/webhook
  -> SQLite queue
  -> 30-second worker
  -> targeted collector --repo <tracked-repository>
```

推荐的路径保留为 `/oaei/github/webhook`。receiver 内部路径仍然是 `/github/webhook`，公开 route 负责路径映射。公开 hostname、DNS、TLS 证书和 Caddy 变更由 ingress owner 单独审批。

## 备选方案

如果不能提供单独 hostname，可以在已有 hostname 下增加精确路径匹配。这个方案需要确认现有 Caddyfile 的 handler 顺序，必须避免被业务网关的通用 reverse proxy 抢先匹配。

```caddyfile
@oaei_github_webhook path /oaei/github/webhook
handle @oaei_github_webhook {
    reverse_proxy 127.0.0.1:9010
}
```

这段内容只作为 review fragment 保存，不会自动合并到 `/opt/101ai-https/Caddyfile`。

## GitHub Webhook 设置

在每个首批跟踪仓库的 Webhooks 设置中使用以下参数。

- Payload URL 使用批准后的 HTTPS URL
- Content type 使用 `application/json`
- Secret 使用服务器 `/etc/oaei-agy-pool/webhook.secret` 的同一值
- 选择 `Let me select individual events`
- 首批事件选择 `Pushes`、`Releases`、`Issues`、`Discussions`、`Forks`、`Create`、`Delete`
- 保留 `Ping` 用于首次连通性验证
- 关闭不需要的 deployment、package、workflow_job 等事件

receiver 只接受 `push`、`release`、`issues`、`discussion`、`fork`、`create`、`delete` 和 `ping`。其它事件会返回 400，不会进入队列。

## 上线前检查

1. 确认 DNS 指向 Caddy 所在服务器。
2. 确认 HTTPS 证书覆盖 dedicated hostname。
3. 确认 Caddy route 只转发到 `127.0.0.1:9010`。
4. 使用 `caddy validate` 检查配置，不 reload 业务配置之外的内容。
5. 先发送 GitHub Ping delivery，确认返回 202。
6. 检查 SQLite 中的 delivery 状态为 `queued` 或 `recorded`。
7. 让 worker 处理 Ping 和 Issues 事件，确认状态不产生失败重试。
8. 在 API 配额充足时发送一次 push 和一次 release，确认 targeted collector 只更新对应项目。
9. 检查 `projects.json` 的 `collection.status` 和 `head_commit`。
10. 保存 delivery id、collector 结果和 ledger revision 作为发布证据。

## 安全要求

- 只允许 HTTPS 对外提供 Webhook URL。
- 不把 webhook secret 放进 Git、Caddyfile 或项目台账。
- 不记录原始 payload、Authorization header 或 token。
- 保留 HMAC 校验和 delivery 去重。
- 不依赖固定 GitHub source IP 白名单，GitHub IP 范围会变化。
- 保持 receiver 进程的 localhost 绑定，公开面只由经过审批的 reverse proxy 暴露。
- 对公开 route 设置请求体限制、连接超时和访问日志脱敏。
- route 上线后先用 Ping 和 Issues 事件验证，push、release 定向 collector 通过后再扩大事件范围。

## 回滚

回滚只需要删除或注释专用 ingress route，运行 `caddy validate` 后 reload Caddy。receiver 和 worker 可以继续保持 localhost 运行，队列中的历史记录不会被删除。公开 Webhook delivery 会因 route 不可达而失败，但不会改变现有业务网关。

## 验收状态

公开 ingress 需要分开记录以下状态。

- `route_reviewed`
- `route_published`
- `signature_verified`
- `delivery_recorded`
- `worker_applied`
- `targeted_collector_verified`

本次工作只完成了 `signature_verified`、`delivery_recorded` 和本地 worker 回归。`route_reviewed`、`route_published` 和 GitHub 外部 delivery 仍然等待独立 ingress 审批。
