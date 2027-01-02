# OmniRoute 3.8.56 对照镜像

[原始源码](https://github.com/cheaper-inference/OmniRoute/tree/dcb2fac2d1ddf7b9e3258e775c689906ffb22d6e)以 MIT 授权，见随附 LICENSE。原版镜像固定为 `images.lock.json` 的 10 号镜像。上游仓库、已运行容器、锁文件与原始镜像均保持原样。

## 构建边界

在预载原版镜像的实验主机从 matrix 目录执行 `python3 -B offline/omni/build.py /path/to/new/variant.json`。输出文件必须是新路径。构建器新建从未启动且无网络的原版容器，通过 Docker 复制实际发行版中 8 个编译后的服务端 JS 文件。逐个检查 SHA-256 和唯一替换位置，调用原版镜像中的 Node 对变更做语法检查。修改后的文件、策略模块与许可证写入该临时副本，然后保存为独立镜像。不会从应用容器提交任何层，也不包含业务数据。由时间戳等构建元数据导致的镜像 ID 变化记录在每次的清单内。

`chunks.json` 是输入锁。`variant.json` 记录父镜像、衍生镜像、构建代码摘要以及输出文件摘要。实验使用精确镜像 ID 并核对父镜像和构建标签。原版继续使用原锁。这里直接修改锁定发行物的 JavaScript，便于隔离依赖和编译器差异。上游源码没有重新编译，也未向上游发布。升级后必须重新核对代码位置与语义，构建器遇到不匹配会停止。

## 代码定位

| 上游源码 | 在该发行版中的变更 | 检查 |
| --- | --- | --- |
| [roleNormalizer.ts](https://github.com/cheaper-inference/OmniRoute/blob/dcb2fac2d1ddf7b9e3258e775c689906ffb22d6e/open-sse/services/roleNormalizer.ts) | 自定义 OpenAI 兼容供应商默认保留 developer，模型显式覆盖仍优先 | S2 |
| [streamHandler.ts](https://github.com/cheaper-inference/OmniRoute/blob/dcb2fac2d1ddf7b9e3258e775c689906ffb22d6e/open-sse/utils/streamHandler.ts) | Chat 合成错误帧保留错误信息，不再跟随 [DONE]。正常流终止不变 | S5 |
| [chat.ts](https://github.com/cheaper-inference/OmniRoute/blob/dcb2fac2d1ddf7b9e3258e775c689906ffb22d6e/src/sse/handlers/chat.ts) | 限定自定义兼容节点、静态密钥、非组合直连。关闭执行器内部重试和 503 同连接重试。明确请求拒绝与一次性无等待提示的 503 保留原错误，下一条独立请求可达上游 | S4、S8、S9、S10 |
| [auth.ts](https://github.com/cheaper-inference/OmniRoute/blob/dcb2fac2d1ddf7b9e3258e775c689906ffb22d6e/src/sse/services/auth.ts) | 本地地址预设会关闭等待提示。仅对上述直连的 503，在管理员启用等待提示且响应有有效 Retry-After 时采用有上限的等待值，保留更长的原有冷却 | guards/backoff |

`policy.cjs` 不改变入站鉴权。401 必须明确指向请求拒绝且没有凭据失效信号。含挑战、失效、撤销信号或未知错误的 401 按原逻辑处理。30 秒内同连接再次收到匹配错误会使用原有保护，成功后清除该连接的计数。进程内最多保留 512 个连接 ID 和时间戳。OAuth 刷新、组合与真实供应商返回格式未验证。单测使用 `node --test offline/omni/policy.test.cjs`。

不把空对象包装为成功，也不自动重放生成请求。就绪检查和配置后等待沿用第二轮，额外用取消等待的样本检查首次 502。请保留 `AGY-04.01` 原版作同期对照。复测完成后只保留两份指定镜像，运行中的入口不加载实验补丁。

## 空响应诊断

`trace.patch` 只用于单独的诊断镜像，记录 HTTP 状态、声明长度、流状态、第一次读取的字符串长度与解析器输入长度。对本次仅包含 ASCII 的合成回显，字符数可以和声明字节数比较。响应头不能证明接收方已收到全部正文。诊断版不用于评分。

在原版镜像和测试主机条件相同的情况下，可从 matrix 目录把探针复制到临时路径复测。不要对正式镜像构建目录直接打补丁。

```sh
trace_dir="$(mktemp -d)"
cp -R offline/. "$trace_dir/"
(cd "$trace_dir" && patch -p1 < omni/trace.patch)
python3 -B "$trace_dir/omni/build.py" "$trace_dir/variant.json"
python3 -B "$trace_dir/series.py" --root . --mode immediate --batches 2 --variant "$trace_dir/variant.json" --out "$trace_dir/immediate" > "$trace_dir/immediate.log"
for series in ready1 ready2
do
  python3 -B "$trace_dir/series.py" --root . --mode smoke --batches 1 --variant "$trace_dir/variant.json" --out "$trace_dir/$series" > "$trace_dir/$series.log"
done
python3 -B offline/omni/read_trace.py "$trace_dir" "$trace_dir/read-trace.json"
```

本次诊断中取消等待的两批按顺序执行，保留等待的两批并行执行。诊断指标只定位读取阶段，不能排除机器负载、连接关闭时序或其他因素。原始测试与修订均不依赖诊断代码。
