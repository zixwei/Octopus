# Cue Octopus webhook 验签器

仓库内脚本 `fleet-kit/scripts/cue_octopus_verify_webhook.py` 是 Cue 当前生产验签器的版本化副本。它只读取 stdin 和固定位置的 secret 文件，不访问网络、不读取 Hub 任务、不 ACK，也不输出请求正文、header、任务 ID 或 secret。

## Hub 请求格式

Hub 对 `timestamp + "." + raw_body` 计算 HMAC-SHA256，并发送：

- 原始头 `X-Octopus-Timestamp` 与 `X-Octopus-Signature`；
- Hub 发送端只发送上述 `X-Octopus-*` 原始头，不会镜像到别名头。验签器另外容忍 `X-Request-ID` 与 `Idempotency-Key` 作为 Cue Trigger 保留元数据时的别名；这是验签器侧兼容，不代表 Hub 会发送这些别名。

验签器分别将原始头与别名视为同一字段集合。每组必须恰有一个值；原始头和别名同时出现即拒绝。Header 名大小写不敏感；数组值只接受单元素数组。Body 按 UTF-8 原字节验签，不解析后再序列化。签名必须是 `sha256=` 加 64 位小写十六进制。时间戳必须为十进制 Unix 秒，允许偏差为 ±300 秒（边界包含在内）。

## Secret 与安装

生产入口固定读取 `~/.config/cue-octopus/webhook-secret`（当前 Cue 环境的绝对路径为 `/home/ubuntu/.config/cue-octopus/webhook-secret`）。它必须是当前用户拥有的普通文件，不能是符号链接，POSIX 权限必须恰为 `0600`。Secret 按文件字节原样使用；不会剥除尾随换行。超长、空、无法按 UTF-8 解码或文件权限不合规时均拒绝。

将仓库脚本安装到 Trigger 指令使用的位置：

```bash
install -D -m 0755 fleet-kit/scripts/cue_octopus_verify_webhook.py \
  /home/ubuntu/.local/libexec/cue-octopus-verify-webhook.py
```

Secret 只能通过安全通道写入固定文件，不要将其放进仓库、命令行参数、环境变量、日志或聊天内容。切勿为了测试暂时替换生产 secret。

## 调用约定

把完整 Trigger wrapper 的原始 JSON 字节直接传给脚本 stdin。只有进程退出码为 0 且 stdout 字节精确为 `{"ok":true}\n` 时，调用方才可继续解析同一 wrapper 的 body；其他结果必须停止，不发 Hub 请求、不读取任务、不 ACK。

```python
result = subprocess.run(
    ["/home/ubuntu/.local/libexec/cue-octopus-verify-webhook.py"],
    input=wrapper_path.read_bytes(),
    capture_output=True,
    timeout=5,
)
if result.returncode != 0 or result.stdout != b'{"ok":true}\n':
    return
```

## 离线变体矩阵

在仓库根目录运行：

```bash
python -m pytest -q fleet-kit/tests/test_cue_octopus_verify_webhook.py
```

测试为每次运行临时生成密钥，覆盖原始签名头、Trigger 别名、混合大小写、重复头、数组头、体内容变化、签名格式、±300 秒边界、错误时间戳、权限、符号链接、FIFO 与字符设备快速拒绝、密钥尾随换行、超大输入、畸形 wrapper、静态输出、网络隔离和固定 secret 路径。测试不会读取生产 secret 或连接 Hub。

该脚本只验证 Trigger wrapper 的 HMAC，不解析 body、不访问 Hub 或处理任务。本次仓库变更提供可复用的验签 gate；任何生产调用方都必须先验签，再解析同一 wrapper 的 body 并交给后续逻辑处理。
