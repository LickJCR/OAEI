# 四组离线测试矩阵

[结果对比](https://oaei.it.sc.cn/offline.html)和[账号格式](https://oaei.it.sc.cn/offline.html#accounts)共用 OAEI 导航会话。网页展示本次测试的静态快照，不读取管理凭据，不发起推理请求。导航模板只在 HTTPS 视图显示入口。

## 从已有记录重建

在 `deploy/matrix` 中执行下列命令。只需 Python 标准库。

```sh
python3 -B offline/report.py /tmp/oaei-offline.html
```

`report.py` 从四份 `*-full.json` 和一份 Priority 反例生成 13 行、52 个单元格。它检查镜像摘要、隔离模式、用例完整性、故障前基准和插件状态。首批记录中的 `files.json` 用原始记录摘要关联扫描时确认的文件类别，去除了日期和随机文件名。后续运行直接保存类别。输入只接受经审阅的模拟实验摘要，勿放入原始日志或凭据。

## 重做实验

在具备 Docker、nsenter 和 Python 3.11+ 的 Linux 实验主机运行。将脚本放在与 `images.lock.json` 同级的 `offline/`，核对本机预载的镜像及 `assets/antigravity-priority.so`。使用有权访问实验容器网络命名空间的操作身份。

```sh
umask 077
run_dir="$(mktemp -d)"
python3 -B offline/run.py --root . --out "$run_dir" --mode flow 01.06
python3 -B offline/run.py --root . --out "$run_dir" --mode full
python3 -B offline/report.py --receipts "$run_dir" "$run_dir/offline.html"
```

每个临时容器均采用 `--network none` 和 `--pull never`，无端口映射，不挂载业务目录。只有 CPA 测试配置和校验过的插件二进制以只读方式挂载。探针仅进入刚启动容器的网络命名空间，确认只有回环网卡后启动本地模拟端。测试身份完全随机，结束时清除本次创建的容器和匿名卷。若进程异常退出，可用 `docker ps -a --filter label=io.oaei.offline=true` 确认是否遗留本轮临时容器。

## 本轮判定范围

- CPA 两组走相同的 OpenAI 兼容路径，额外重试为零、冷却关闭。Priority 使用分行 YAML，诊断和运行配置响应均为 200，Prompt Guard 关闭。无真实 Antigravity 凭据，未评价专用配额调度。行内对象对照复现了注册失败。2027-01-02 在已部署的 01.06 只读核对到 CPA 配置接口返回 200，两个插件接口返回 404。没有修改该组。
- OmniRoute 通过本地兼容节点运行，不连接在线 Redis。各故障场景从全新的副本开始。一次预跑出现原因未明的首次回显 502，未混入正式数据。五次正式故障实验均有正确的预热回显。未将 [DONE] 视为正常 stop，错误帧后仍发送 [DONE] 的情况单独标示，便于检查消费端。
- Antigravity-Manager 创建两把临时客户端密钥，保留空上游账号池。该版本未找到可配置的模拟上游。所有测试请求都发到实际网关。无效密钥在本地收到 403，有效密钥遇到空池 429。只判定有证据的本地鉴权和日志留存。
- S3 核查控制台和副本指定目录下小于 32 MiB 的普通文件。发现标记只表示本地留存。S7 没有验证真实额度隔离，S8 没有重放真实 OAuth，S10 测试客户端读超时和 503，未验证 TCP 建连超时、真实账单。S12 各档只有 8 次，记录样本最大耗时与上游实际并发，不外推生产容量。
- 账号格式依据与部署版本对应的源码、页面代码或项目文档。其他 11 组仅核对公开说明，未参与四组实测。个人 Antigravity 权益受 [Google 使用规则](https://antigravity.google/docs/faq/) 约束。

## 静态发布

先把生成的 HTML 放到导航服务的 `published/offline.html`，再更新 `navigation.html` 与由同一台账、审计记录生成的 `published/index.html`。保留前一份模板和首页供回退。使用现有 `staging/portal.lock` 协调发布，在同一文件系统暂存并原子替换。通过 18500 本机回读与已有 HTTPS 会话分别核对文件字节，确认匿名访问仍进入登录页。无需更改任何应用容器、路由、认证或证书。更新实验批次时复核页面中的当次说明和测试预期。
