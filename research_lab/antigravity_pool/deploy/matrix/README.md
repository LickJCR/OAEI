# AGY-Pool 第二层测试组

以 [test-groups.json](../../ledger/test-groups.json) 中的 `group_id` 关联三层归属、第三层变体、凭据槽和指标。每个第二层占用一个永久编号和一个端口。第一层的内部编号写在小数点前，第二层在该第一层下的编号写在小数点后。例如 `AGY-01.03 · CLIProxyAPI / CPA Manager Plus Manager Server` 使用 18503。第三层变体跟随第二层。

本批固定为 18501–18516。新测试组从 18517 追加，单独更新分配表、端口范围和测试断言。不要根据项目热度、列表排序或某组暂停而重排端口。07 为预留，只有 reservation.json，不启动监听。上游的 [Codex API 架构说明](https://github.com/jlcodes99/cockpit-tools/blob/eb7aed938cb2ba10b774bb83a9dd65c8a6b4c87c/docs/CODEX_API_SERVICE_HANDOFF.md) 描述了 Tauri 桌面端与本地网关的协作，仍需确认可单独部署的 Web 控制面。13 暂按 yetone/magpie 评估。研究候选、历史归属、许可证与供应商验收保留原台账结论。

## 服务器布局

- 独立目录 `/data/oaei-agy-pool/matrix-v1` 由 root 持有，权限 0700。按组建立 `groups/NN`，包括端口预留、Compose 定义、本组的入口配置和本地管理凭据。私有配置、初始密码、认证链接及环境文件仅留在服务器，不纳入 Git、导航页和审计文件。
- `matrix.py` 仅在服务器运行。它使用 Docker Compose、Python 3.11+、bcrypt、锁定的本地镜像与已校验的静态文件。`images.lock.json` 固定镜像引用与镜像 ID。脚本只使用本地已加载的镜像。各组有独立的 Compose 项目、私有网络、数据卷和凭据。入口容器单独接入本组前端网络，仅在服务器 `127.0.0.1` 发布一个端口。应用及数据库只连接组内网络，不向供应商发请求。
- `assets/panel-01.html` 来自 router-for-me/Cli-Proxy-API-Management-Center v1.29.9，`panel-08.html` 来自 BlueSkyXN/CPA-Panel-LTS v1-lts-0.2.23，`antigravity-priority.so` 来自 ygq-future/antigravity-priority v1.4.4。静态文件按脚本中的 SHA-256 校验并只读挂载。01、02、04、06 使用各自的 CPA 实例。04 的 Dashboard 以 dongshuyan/CPA-Dashboard 的 `4d5bf0fb0c395136cc8e03fcd6d3199901e54d60` 为基础，构建上下文只需要 Dockerfile 所列 Python 文件、依赖清单和模板。镜像重新构建后须独立核对新镜像 ID。
- 03 需要在全新实例上通过 [CPAMP 的初始化流程](https://github.com/cpamp-hq/cpamp) 创建独立管理密钥，选择 New Managed，管理路径为 `/console`，推理前缀为 `/inference`。将新建的管理和客户端密钥仅保存在本组受限文件中。已完成初始化的实例不要重新发放。05 首次启动会导入本组 SQLite 配置。
- 04 使用入口的 HTTP Basic 保护。13 首次打开需要本组 magpie Web 登录链接，按映射后的独立主机名登录并保留浏览器会话。15 生成的初始控制台密码单独保存在本组 `initial-admin.txt`，权限 0600。应在可信终端私下处理所有管理密钥。禁止将上游账号、Cookie 或真实 token 放入项目目录。

## 维护与回读

服务器部署目录内放置脚本、镜像锁及同一版 test-groups.json。按需指定组号，例如仅更新本批第 2 组。预留变化或镜像 ID 不一致会阻止该组继续。单组暂停用 Compose stop，恢复用 start，保留数据卷。

```sh
cd /data/oaei-agy-pool/matrix-v1
umask 077
python3 matrix.py 2
docker compose -f groups/02/compose.json ps
python3 audit.py > audit.next.json && mv audit.next.json audit.json
```

`audit.py` 校验组归属、运行状态、锁定镜像、网络成员、独占数据卷、容器权限、端口绑定、管理凭据隔离、HTTP 响应和组标头。04 和 13 额外检查未登录与本组登录后的响应。脚本只跟随同源重定向。快照如有异常会以非零状态结束。对照测试和上游验收独立进行。

## 导航页

在 Mac 仓库的本目录中，用服务器导出的脱敏 audit.json 和本地台账生成单文件页面。页面只显示上次核验结果，不主动跨网访问应用。

```sh
mkdir -p "$HOME/Library/Application Support/OAEI/navigation"
python3 render.py audit.json "$HOME/Library/Application Support/OAEI/navigation/index.html"
```

只将生成的单个 HTML 文件放入静态根目录。导航服务仅监听 Mac 的 127.0.0.1:18500，可用只读挂载的 Caddy file-server 提供。也可直接打开生成的 HTML。服务器现有门户中 `/matrix.html` 是相同静态副本。刷新快照后应核对两份页面哈希。

默认链接按组使用 `http://{id}.oaei.localhost` 和本组端口。浏览器实际访问应用需要已获授权的同端口映射。使用其他获授权的 HTTPS 入口时可在“访问地址”中临时改写主机模板。建议每个组使用独立主机名，避免同一主机下不同端口共用 Cookie。页面不会设置转发、代理或访问控制。
