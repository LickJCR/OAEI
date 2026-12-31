# AGY-Pool 第二层测试组

以 [test-groups.json](../../ledger/test-groups.json) 中的 `group_id` 关联三层归属、第三层变体、凭据槽和指标。每个第二层占用一个永久编号和一个端口。第一层的内部编号写在小数点前，第二层在该第一层下的编号写在小数点后。例如 `AGY-01.03 · CLIProxyAPI / CPA Manager Plus Manager Server` 使用 18503。第三层变体跟随第二层。

本批固定为 18501–18516。新测试组从 18517 追加，单独更新分配表、端口范围和测试断言。不要根据项目热度、列表排序或某组暂停而重排端口。07 为预留，只有 reservation.json，不启动监听。上游的 [Codex API 架构说明](https://github.com/jlcodes99/cockpit-tools/blob/eb7aed938cb2ba10b774bb83a9dd65c8a6b4c87c/docs/CODEX_API_SERVICE_HANDOFF.md) 描述了 Tauri 桌面端与本地网关的协作，仍需确认可单独部署的 Web 控制面。13 暂按 yetone/magpie 评估。研究候选、历史归属、许可证与供应商验收保留原台账结论。

## 主机范围

本批矩阵和 18500 导航服务暂时部署在 G.Help 应用服务器。原研究控制面和 18400 首批门户保留在 `thinklog-claude-test`。两台机器各自独立。部署前用已授权的 SSH 身份核对短主机名、G.Help 应用健康状态、已有容器、候选网段、端口与资源余量。新建测试机使用独立的本地管理凭据，禁止复制其他机器上的运行密钥。

## 服务器布局

- 独立目录 `/data/oaei-agy-pool/matrix-v1` 由 root 持有，权限 0700。按组建立 `groups/NN`，包括端口预留、Compose 定义、本组的入口配置和本地管理凭据。私有配置、初始密码、认证链接及环境文件仅留在服务器，不纳入 Git、导航页和审计文件。
- `matrix.py` 仅在服务器运行。它使用 Docker Compose、Python 3.11+、bcrypt、锁定的本地镜像与已校验的静态文件。`images.lock.json` 固定镜像引用与镜像 ID。脚本只使用本地已加载的镜像。各组有独立的 Compose 项目、私有网络、数据卷和凭据。入口容器单独接入本组前端网络，仅在服务器 `127.0.0.1` 发布一个端口。应用及数据库只连接组内网络，不向供应商发请求。
- `assets/panel-01.html` 来自 router-for-me/Cli-Proxy-API-Management-Center v1.29.9，`panel-08.html` 来自 BlueSkyXN/CPA-Panel-LTS v1-lts-0.2.23，`antigravity-priority.so` 来自 ygq-future/antigravity-priority v1.4.4。静态文件按脚本中的 SHA-256 校验并只读挂载。01、02、04、06 使用各自的 CPA 实例。04 的 Dashboard 以 dongshuyan/CPA-Dashboard 的 `4d5bf0fb0c395136cc8e03fcd6d3199901e54d60` 为基础，构建上下文只需要 Dockerfile 所列 Python 文件、依赖清单和模板。镜像重新构建后须独立核对新镜像 ID。
- 03 需要在全新实例上通过 [CPAMP 的初始化流程](https://github.com/cpamp-hq/cpamp) 创建独立管理密钥，选择 New Managed，管理路径为 `/console`，推理前缀为 `/inference`。将新建的管理和客户端密钥仅保存在本组受限文件中。已完成初始化的实例不要重新发放。05 首次启动会导入本组 SQLite 配置。
- 04 使用入口的 HTTP Basic 保护。13 手动登录时需要本组 magpie Web 登录链接，按映射后的独立主机名登录并保留浏览器会话。15 生成的初始控制台密码单独保存在本组 `initial-admin.txt`，权限 0600。应在可信终端私下处理所有管理密钥。禁止将上游账号、Cookie 或真实 token 放入项目目录。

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

## 服务器导航页与 Mac 访问

将 `portal.compose.yml`、`portal.Caddyfile`、`publish.sh`、`render.py`、`login.py`、`navigation.html`、`audit.py` 放在服务器矩阵目录。将 `MATRIX_NODE` 设为已经独立核对的服务器短主机名。发布步骤会检查主机是否相符、重新检查所有应用、生成导航页，并从服务器 18500 读回 HTML 和主机标头。导航容器只读挂载生成目录，使用独立的 Compose 项目。它不接入原业务反向代理或各测试组的网络。页面上的时间代表上一次完整核验的时间。

```sh
cd /data/oaei-agy-pool/matrix-v1
bash publish.sh "$MATRIX_NODE"
```

Mac 使用 SSH 本地转发访问页面。使用有权限读取目标机脱敏审计文件并获准转发的已有 SSH 配置，指定同一短主机名和已有 SSH 目标，按需传入 `--identity` 和 `--port`。密钥路径、实际地址和启动项保留在 Mac。安装器按服务端核验结果选择 18500 与已部署的组，跳过预留项。用户登录后由 launchd 维护 SSH 连接，断线时自动重新连接。

```sh
python3 install_tunnel_macos.py "$MATRIX_NODE" "$MATRIX_SSH_TARGET"
launchctl print "gui/$(id -u)/org.lickjcr.oaei.matrix-ssh"
```

浏览器打开安装器输出的 `http://<主机名>.localhost:18500/`。每组使用独立浏览器主机名，减少不同应用共用登录 Cookie 的影响。localhost 是 SSH 的本机端点。服务器与本机各自只绑定回环地址。通过 SSH 读回的导航页应与服务器 `published/index.html` 的 SHA-256 相同，`X-OAEI-Node` 应等于期望短主机名，每组入口的 `X-OAEI-Group` 应对应原台账编号。打开 18504 和 18513 时，未登录会先收到 401。

临时停用转发可执行 `launchctl bootout "gui/$(id -u)/org.lickjcr.oaei.matrix-ssh"`。若需同时取消登录自启，将用户目录 `Library/LaunchAgents/org.lickjcr.oaei.matrix-ssh.plist` 移出 LaunchAgents。停用转发不会停止远端服务。

## HTTPS 一键登录

在 [测试组导航](https://oaei.it.sc.cn/) 点击对应行的「一键登录」。已部署的 15 组各有一个按钮，预留的 AGY-01.07 保持未开放。点击会在该组自己的域名打开新标签页。仅允许已通过客户端证书验证的设备。首次访问某个域名时，浏览器仍可能要求选择设备证书。应用自身的首次使用条款、合规确认等流程由使用者本人处理。

按钮只向目标站点提交组编号，无需本机剪贴板服务。会话到期后回到导航再点一次。普通「打开」和「复制登录信息」保留为手动入口。SSH 导航没有一键登录按钮。服务配置、验证和回退详见 [signin](signin/README.md)。

## 手动登录与剪贴板

每组使用一个主机名，第一层和第二层编号合在同一个标签内，例如 `agy-01-03.<主机名>.localhost:18503/console`。端口保持固定，路径留给应用自己的页面、接口和回调。只换端口不能隔离同主机的 Cookie，详见 [RFC 6265 §8.5](https://www.rfc-editor.org/rfc/rfc6265#section-8.5)。本批导航直接指向 05 的管理员连接页、12 的登录页和 16 的管理后台，保留台账里的应用根入口用于服务审计。

| 端口尾号 | 复制内容 | 使用方法 |
| --- | --- | --- |
| 01、02、03、05、06、08、09 | 管理密钥 | 粘贴到本组的管理密钥框。03 使用 CPAMP 初始化后的管理员密钥。 |
| 04、12、16 | 账号和密码 | 04、16 为 `admin`，12 为 `admin@agy12.test`。可点击账号或「复制密码」分开填写。04 是浏览器认证弹窗。 |
| 10、11、14、15 | 管理密码 | 14 使用 Web 管理密码。15 使用应用签发的初始控制台密码。 |
| 13 | 专属登录链接 | 首次登录时把链接粘贴到浏览器地址栏并回车。链接含密钥，建议使用无痕窗口，勿发送或保存。 |
| 07 | 无 | 预留，无管理凭据。 |

在已经装好转发的 Mac 上，用当前登录用户运行安装器。需要 Python 3、Xcode 命令行工具和已有的服务器 SSH 授权。服务器端的 `login.py` 与私有配置放在一起，禁止放入 `published`。

```sh
python3 install_copy_macos.py "$MATRIX_NODE"
launchctl print "gui/$(id -u)/org.lickjcr.oaei.matrix-copy"
```

复制来源限定为默认 SSH 导航 `http://<主机名>.localhost:18500/` 和指定 HTTPS 导航 `https://oaei.it.sc.cn/`。不允许应用子域名、离线快照或其他主机请求复制。Mac 用户级服务仅监听 `127.0.0.1:18402`，校验来源、当前用户的浏览器连接和 SSH 监听进程。点击后按固定编号和字段通过 SSH 请求本组管理信息。服务端检查主机、审计记录、预留信息与私有文件权限。浏览器只接收结果标志，不接收密码或密钥。不要直接运行 SSH 读取命令、记录标准输出或开启请求追踪。

本机助手把本次内容标为敏感且仅限本机，60 秒后检查剪贴板版本，只清除这次写入且尚未替换的内容。第三方剪贴板工具和浏览器历史仍可能留存信息。修改管理员密码后，需由运维同步更新对应私有文件，按钮不会从应用反查新密码。不要将管理密码、客户端 API Key 和供应商账号混用。

单独停用复制可执行 `launchctl bootout "gui/$(id -u)/org.lickjcr.oaei.matrix-copy"`。如需取消登录自启，再将用户目录 `Library/LaunchAgents/org.lickjcr.oaei.matrix-copy.plist` 移出 LaunchAgents。助手程序位于用户目录 `Library/Application Support/OAEI/matrix-copy`。安装器会拒绝覆盖已有启动项或目录。

## 独立 HTTPS 域名

导航在 `https://oaei.it.sc.cn/` 下按第二层编号生成 HTTPS 主机名。例如 `AGY-01.03` 指向 `https://agy-01-03.oaei.it.sc.cn/console`。页面与复制地址不显示内部端口。容器仍绑定服务器回环地址，18500 服务导航，18501–18516 只用于内部映射。07 没有解析、代理或登录入口。SSH 访问保留原有端口表和本地转发，方便回退。

发布前需要分别核对主机名、DNS 记录、可信的服务器证书、访问保护和各应用返回的组编号。将 HTTPS 来源加入本机助手前应先验证该域名由预期的受保护导航服务控制。首次复制时浏览器可能要求允许本地网络访问。仅在指定导航域名上授权。13 的专属登录链接由助手按已验证的请求来源选择 HTTPS 或 SSH 地址，不接受浏览器提交的目标域名。

域名页面的预览和服务器回环代理测试不代表公网 DNS 已切换。阿里云管理凭据及其签名工具仅在受控的 Mac 上保管，部署文件中不包含云账号密钥。
