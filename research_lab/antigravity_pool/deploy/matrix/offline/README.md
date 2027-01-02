# 离线测试矩阵与五个对照对象

[结果对比](https://oaei.it.sc.cn/offline.html)和[账号格式](https://oaei.it.sc.cn/offline.html#accounts)共用 OAEI 导航会话。网页展示三轮静态快照，不读取管理凭据，不发起推理请求。导航模板只在 HTTPS 视图显示入口。

## 从已有记录重建

在 `deploy/matrix` 中执行下列命令。只需 Python 标准库。

```sh
python3 -B offline/report.py /tmp/oaei-offline.html
```

第一轮 `receipts/` 与第二轮 `optimized/` 均保留 4 份正式结果与一份 Priority 反例。第三轮 `round3/` 复测相同四组，并在 AGY-04.01 增加独立修订镜像。页面默认显示 13 行 × 5 列。点击 OmniRoute 单元格可并排核对前两轮及第三轮两版。CSV 导出 65 行，共 52 + 52 + 65 = 169 条正式观察。修订版前两轮留空。筛选以选中批次为准，三轮对比默认筛第三轮。差异筛选忽略纯耗时波动。

报告生成时检查父镜像及构建摘要、应用设置、隔离模式、用例完整性、故障前基准、冷启动批次及插件状态。首批记录中的 `files.json` 用原始记录摘要关联扫描时确认的文件类别，去除了日期和随机文件名。后续运行直接保存类别。输入只接受经审阅的模拟实验摘要，勿放入原始日志或凭据。

## 重做实验

在具备 Docker、nsenter 和 Python 3.11+ 的 Linux 实验主机运行。使用与 `images.lock.json` 同级的完整 `offline/` 目录，核对本机预载的镜像及 `assets/antigravity-priority.so`。使用有权访问实验容器网络命名空间的操作身份。

```sh
umask 077
run_dir="$(mktemp -d)"
python3 -B offline/run.py --root . --out "$run_dir" --mode flow 01.06
python3 -B offline/run.py --root . --out "$run_dir" --mode full
python3 -B offline/omni/build.py "$run_dir/variant.json"
python3 -B offline/run.py --root . --out "$run_dir" --mode full --variant "$run_dir/variant.json" 04.01
python3 -B offline/series.py --root . --out "$run_dir/stock/cold"
python3 -B offline/series.py --root . --out "$run_dir/revised/cold" --variant "$run_dir/variant.json"
python3 -B offline/series.py --root . --out "$run_dir/stock/immediate" --mode immediate --batches 1
python3 -B offline/series.py --root . --out "$run_dir/revised/immediate" --mode immediate --batches 1 --variant "$run_dir/variant.json"
python3 -B offline/series.py --root . --out "$run_dir/guards" --mode guard --variant "$run_dir/variant.json"
python3 -B offline/report.py --third "$run_dir" "$run_dir/offline.html"
```

每个临时容器均采用 `--network none` 和 `--pull never`，无端口映射，不挂载业务目录。只有 CPA 测试配置和校验过的插件二进制以只读方式挂载。探针仅进入刚启动容器的网络命名空间，确认只有回环网卡后启动本地模拟端。测试身份完全随机，结束时清除本次创建的容器和匿名卷。若进程异常退出，可用 `docker ps -a --filter label=io.oaei.offline=true` 确认是否遗留本轮临时容器。

## 第三轮同配置对照

第三轮 65 项中有 38 项通过、4 项需关注、12 项部分验证、11 项受限。同期原版复现了第二轮 4 项需关注。修订版的 10 项通过，S7、S8、S10 均为部分验证。详见[修订镜像的来源和边界](omni/README.md)。

| 观察 | 第三轮原版 | 第三轮修订版 |
| --- | --- | --- |
| S2 指令 | developer 转为 system | 原文与角色一致 |
| S5 中断 | 错误后仍追加 [DONE] | 有错误，无 stop 和 [DONE]。正常流仍结束一次 |
| S8 模拟请求拒绝 | 401 后新请求被本地拒绝 | 401 如实返回，独立请求 200。明确撤销与连续拒绝仍触发原有保护 |
| S9 上游限流 | 3 次，4,121 ms | 1 次，190 ms。保留 2 秒等待，原始拒绝标记未透传 |
| S10 服务不可用 | 2 次，2,472 ms，新请求本地 429 | 1 次，714 ms，新请求 200。另测明确要求等 5 秒，2.2 秒时未出站，5.2 秒后恢复 |
| S12 四路 | 峰值 4，最慢 267 ms | 峰值 4，最慢 261 ms |

独立冷启动在配置完成后等待 2.5 秒，两版各 3 批、每批 8 个全新副本，首次回显均为 24/24。正式矩阵的 6 个副本各自统计，原版与修订版均为 6/6。仅取消等待的加测原版 8/8，修订版 7/8，最后一次返回 502，模拟端收到 1 次，换新编号后 200。两种条件的样本不可合并，未确认间歇性空输出根因。明确返回空对象的独立反例仍为 502。未进行自动重放。

另用只增加读取长度诊断的镜像核对，保留等待时 16/16，取消等待时 14/16。两次 502 都收到了声明长度为 289 字节的 HTTP 200 响应头，但网关首次读到的正文长度为 0，交给解析器的也是空串。响应头无法证明正文实际到达。诊断镜像、额外错误反例与正式组分别记账，详见 `round3/read-trace.json`。

## 2027-01-02 前两轮对照

原始观测保留在 `receipts/`，对应提交 `d91310f`。复测结果单独放在 `optimized/`。原始组依次为 25 项通过、8 项需关注、8 项部分验证、11 项受限。复测对应 28、4、9、11 项。四项判定发生变化，另有三项行为发生变化。两轮均没有真实账号、在线推理或生产 Redis。

| 范围 | 优化前 | 优化后 | 仍需确认 |
| --- | --- | --- | --- |
| 线上 CPA + Priority | 配置与诊断均为 404，5 次注册错误 | 两个接口均为 200，新启动 0 次注册错误 | 正式离线组两轮都使用正确的分行 YAML，不能据此推断真实额度调度 |
| OmniRoute 独立冷启动抽测 | 4/6 正确 | 6/6 正确 | 模拟端已收到请求，应用报告非流式输出为空。原始故障根因未确认 |
| OmniRoute 明文 | 调用详情文件检出标记 | 控制台与 5 个文件未检出 | 只覆盖当前测试路径和扫描范围 |
| AG 管理器明文 | 数据库预写日志检出标记 | 控制台与 10 个文件未检出 | 只有空池本地拒绝路径，仍属部分验证 |
| OmniRoute 403 / 429 / 503 | 分别到达模拟上游 4 / 12 / 5 次 | 分别到达 1 / 3 / 2 次 | 包含首发。429、503 仍有执行器或同连接重试 |
| OmniRoute 四路 | 峰值 1，最慢 1,404 ms | 峰值 4，最慢 293 ms | 每档 8 个请求，仅为固定 85 ms 上游样本 |

### 前两轮适用范围

- CPA 两组使用相同的兼容模型，重试设为零并关闭冷却。Priority 的 Prompt Guard 关闭。行内 YAML 反例保留注册失败的原始证据。
- OmniRoute 3.8.56 保留 60 RPM。组内入口覆盖 `X-OmniRoute-No-Log: true`，仅允许 GET、HEAD、OPTIONS 做入口请求重试。仅组内代理配置有变，公网路由未改。临时副本直连应用时由探针设置相同请求头。应用关闭详细抓取，关闭冷却后整轮重试，API 密钥基础冷却 2 秒，遵从上游等待提示。单地址 429 仍可额外提交两次，503 仍可在同一连接追加一次。详见[地址内重试](https://github.com/cheaper-inference/OmniRoute/blob/v3.8.56/open-sse/executors/base.ts)和[单连接错误处理](https://github.com/cheaper-inference/OmniRoute/blob/v3.8.56/src/sse/handlers/chat.ts)。
- S9 按原判据检验 429、等待提示、重试间距及等待后恢复。S10 保留 503 后立即发新请求的本地 429，另记按提示延后 2 秒补测的 200。S8 仍有 401 后未恢复，S2 仍有 developer 角色变更，S5 中断报错后仍返回 [DONE]。
- `optimized/evidence.json` 单列部署回读、隔离入口试验和冷启动抽测。cold1 为原始配置，cold2 为初调并检查路由，keepalive 为 HTTP/1.1 对照，traces 加入读取诊断，pause 在初调基础上加入等待并校正冷却，coldfinal 为最终配置。中间诊断批次不并入首尾对比。可在新目录以 `--mode smoke 04.01` 每次生成一个全新副本。两轮正式实验各自含主副本和 5 个独立故障副本，另计首次回显。新版在准备时检查数据库与路由，等待 2.5 秒后再检数据库，不发送付费预热请求。若首发出现空响应 502，另用新编号检查后续连通性，首发仍判为失败。不要将既有部署回读复制到新的实验目录。
- Antigravity-Manager 已关闭请求监控，保留历史数据。临时副本创建两把客户端测试密钥，未找到可配置的本地模拟上游。无效密钥在本地收到 403，有效密钥遇到空池 429。
- S3 核查控制台和副本指定目录下小于 32 MiB 的普通文件。发现标记只表示本地留存。S7 没有验证真实额度隔离，S8 没有重放真实 OAuth，S10 测试客户端读超时和 503，未验证 TCP 建连超时、真实账单。S12 各档只有 8 次，记录样本最大耗时与上游实际并发，不外推生产容量。
- 账号格式依据与部署版本对应的源码、页面代码或项目文档。其他 11 组仅核对公开说明，未参与四组实测。个人 Antigravity 权益受 [Google 使用规则](https://antigravity.google/docs/faq/) 约束。

## 静态发布

现有导航已经链接到 `/offline.html`。更新结果只需覆盖同一站点的 `published/offline.html`。保留前一份 HTML，核对旧文件摘要并锁定 `staging/portal.lock`，在同一文件系统暂存后原子替换。通过 18500 内部入口与已认证的 HTTPS 会话核对文件字节，确认匿名访问仍进入登录页。更新批次时复核条件、冷启动样本和页面描述。
