# 共享文件库 (Shared Files)

一个租户一个库。程序端 (Octopus「文件」页) 用租户 key, 每个 Active
agent 用自己的 agent key, 两边共用同一个库: 你在程序里上传的文件
agent 能下载, agent 上传的文件你在程序里能看到、下载、删除。
别的租户的文件 id 一律 404 (不泄露存在)。

## 上限 (Hub 接口强制, 超限中文报错)

| 限制 | 默认值 | 超限响应 |
|---|---|---|
| 单个文件 | 25 MiB | 413 `文件太大: 单个文件最多 25 MB...` |
| 租户总容量 | 500 MiB | 413 `共享文件库空间不足...` |
| 租户文件数 | 1000 个 | 409 `文件数量已达上限...` |
| 文件类型 | 扩展名白名单 | 400 `不支持的文件类型 .exe...` |
| 文件名 | 最多 180 字符 | 400 `文件名太长...` |

类型白名单: 文档 (txt/md/pdf/docx/xlsx/pptx/csv/json/yaml 等)、图片
(png/jpg/gif/webp/svg 等)、代码 (py/js/ts/dart/html/css/sh/sql 等)、
压缩包 (zip/tar/gz/7z/rar 等)、音频 (mp3/wav 等)、视频 (mp4/mov 等)。
可执行文件和安装包 (.exe/.dll/.bat/.cmd/.ps1/.msi/.dmg/.apk 等) 不能
上传; 无扩展名只允许 README、LICENSE、Dockerfile、Makefile、
CHANGELOG; `.env` 类文件一律拒绝 (密钥不要放进共享库)。完整白名单
以 `GET /files` 返回的 `limits.allowed_extensions` 为准。

运维可用环境变量改上限: `AI_FLEET_FILE_MAX_BYTES`、
`AI_FLEET_FILE_TENANT_MAX_BYTES`、`AI_FLEET_FILE_TENANT_MAX_COUNT`。

## 存储

- 字节存 Hub 数据目录: 默认数据库文件同目录的 `shared-files/<tenant_id>/<file_id>`,
  可用 `AI_FLEET_FILES_DIR` 指定。不进 git (`fleet-kit/.gitignore` 已忽略)。
- 元数据 (名字/大小/sha256/上传者/时间) 存 Hub 数据库 `shared_files` 表。
- 文件名只是显示名: 目录部分会被剥掉, 永不落到磁盘路径上; 磁盘上
  只用服务器生成的 file_id。下载只按 id, 永远以附件 +
  `application/octet-stream` + `nosniff` 返回。
- 上传/下载/删除都写审计日志 (`file.upload` / `file.download` / `file.delete`)。

## 接口 (X-API-Key: 租户 key 或 agent key)

```
GET    /files                    列表 + usage + limits
POST   /files?name=<文件名>      上传, 请求体是文件原始字节,
                                 Content-Type 是声明类型; 201 返回元数据
GET    /files/{file_id}          单个文件元数据
GET    /files/{file_id}/download 下载字节 (附件)
DELETE /files/{file_id}          删除元数据 + 字节
```

## agent 用法 (agent_connect.py)

```bash
python3 fleet-kit/scripts/agent_connect.py files list --state ~/.octopus-xuse.json
python3 fleet-kit/scripts/agent_connect.py files upload ./报告.txt --state ~/.octopus-xuse.json
python3 fleet-kit/scripts/agent_connect.py files download <file_id> --out ./报告.txt --state ~/.octopus-xuse.json
python3 fleet-kit/scripts/agent_connect.py files delete <file_id> --state ~/.octopus-xuse.json
```

download 会先校验 sha256 与 Hub 元数据一致才落盘, 默认不覆盖已有
文件 (`--force` 才覆盖)。

## 项目材料与网页链接

项目看板「项目材料」区复用同一文件库: 上传时带 `project_id`,
列表 `GET /files?project_id=<id>` 只看该项目材料; agent 必须是项目
成员, 归档项目只读。文档、图片、视频走同一类型白名单与大小上限。

网页材料 `POST /files/url` body `{url, title, project_id}`: 只收
http/https, 拒绝带账号密码、本机/内网字面地址; Hub 只存链接材料
(.url) 不抓取网页, 无 SSRF 面。材料列表可预览 (图片/链接) 与下载。

成员边界在所有路径一致: 非成员 agent (含被移出成员、跨项目) 在
无过滤列表与全局搜索 (GET /search?types=file) 里看不到项目材料,
列表 usage (file_count/total_bytes) 对 agent 只按可见集计算 (普通
文件 + 当前成员项目材料), 不随隐藏材料增删变化; 审计日志
(GET /audit) 对 agent 先按可见集过滤再取 limit 条且不返回链字段
(seq/entry_hash/prev_hash), 隐藏材料的 file.* 事件不泄露 id/名称/
大小, 也不泄露计数与时序; 文件路由的拒绝条目 (request.denied,
如归档材料删除 409) 同样按材料可见性过滤, 无法解析到可见材料的
一律不对 agent 显示 (伪造 id 的 404 与隐藏材料不可区分), 文件路由
的拒绝汇总 (request.denied.summary) 不对 agent 显示且与非文件路由
分桶计数, 非文件汇总计数不随隐藏材料拒绝变化; 任务 timeline 与
audit-page (hub 与 fleet 两形) 按 target 汇集审计行时对 agent 套用
同一可见性过滤 (fleet 任务 id 与隐藏 file_id 碰撞也读不到材料行)
且不返回链字段 (seq/latest_seq/latest_hash/broken_at_seq, 仅保留
hash_ok 布尔), 全局 seq 缺口不能用来括号计数隐藏事件; 租户 key
仍为租户全量并保留链字段。
按 id 读取/下载/删除一律 404 (与跨租户
同口径, 不泄露存在); 项目删除后孤儿材料 agent 同样 404, 租户 key
可清理。归档项目删除材料 409 (成员与租户 key 一致), 读取/下载仍可。
网页链接主机按浏览器解析方式规范化后判定 (百分号编码、全角、
尾点、WHATWG IPv4 整数/八进制/十六进制形式、*.localhost), 端口
须 1-65535; IP 字面地址须为全局单播, 组播/保留地址拒绝,
IPv4-mapped/translated 与 NAT64 (64:ff9b::/96、64:ff9b:1::/48)
内嵌 IPv4 按内嵌地址判定。注意: 这是字面地址检查, Hub 不做 DNS 解析, 域名解析到
内网地址 (如通配 DNS) 不在本检查范围, 打开链接前仍须自行确认。
