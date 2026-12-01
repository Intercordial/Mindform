# Mindform 遥测栈

主人的遥测档案：一个 Mindform 和外界的一切往来（内核和模块经 `lib/otlp.py` 送出的记录，Claude Code 自己的日志、
traces 和指标）都送到这里，只有主人能读。这是一个 docker compose 项目，配一个主机上的 nginx 作为唯一的对外入口。

```
Mindform ──OTLP/HTTPS, Bearer <这个 mind 的 token>──▶ nginx (TLS, telemetry.example.org)
                                                     │ token → 租户；X-Scope-OrgID 由 nginx 设定，发送方设的作废；
                                                     │ Authorization 换成 collector 自己的密钥
                                                     ▼
                                     collector 127.0.0.1:4318 (HTTP) / :4317 (gRPC)
                                     │ logs ──▶ Loki    （按租户，永久保存）
                                     │ traces ─▶ Tempo  （按租户，保存 90 天）
                                     │ metrics ▶ Prometheus（带 tenant 标签，只收第一个 mind 的）
                                     ▼
主人 ──HTTPS──▶ nginx (grafana.example.org) ──▶ Grafana 127.0.0.1:3000 ──（compose 内部网络）──▶ Loki/Tempo/Prometheus
```

| 服务 | 镜像 | 端口 |
|---|---|---|
| collector | `otel/opentelemetry-collector-contrib:0.166.0` | 4318、4317，只发布在 127.0.0.1 |
| loki | `grafana/loki:3.7.11` | 不发布，只在内部网络 |
| tempo | `grafana/tempo:2.10.10` | 不发布，只在内部网络 |
| prometheus | `prom/prometheus:v3.16.0` | 不发布，只在内部网络 |
| grafana | `grafana/grafana:13.3.2` | 3000，只发布在 127.0.0.1 |

后端在一个 `internal` 网络里：主机、tailnet、公网都连不到它们，它们也连不出去。能碰到它们的只有 collector 和 Grafana。

## 租户和认证

- **一个 mind 一个租户**（如 `aki`），一个 bearer token。token 只能写，不能读。
- **租户不可伪造。** nginx 用 `/etc/nginx/mindform-telemetry/tokens.map` 把 `Authorization: Bearer <token>` 映射成租户，
  不认识的 token 得到 401；它把 `X-Scope-OrgID` 设成这个租户（发送方自己带的那个被覆盖），再把 `Authorization`
  换成 `COLLECTOR_TOKEN`。collector 用 `bearertokenauth` 只收带这个密钥的请求，所以主机上的其他进程也不能绕过 nginx
  直接写进某个租户；它用 `headers_setter` 把 nginx 定的租户转给 Loki 和 Tempo。
- **只有主人能读。** Loki、Tempo、Prometheus 没有对外端口。Grafana 关掉了匿名访问和注册，只有一个用户（主人，服务器管理员）。
  Grafana OSS 没有按数据源的权限，所以隔离按 org 做：每个 mind 一个 org，org 里的数据源带着它的租户头。
  第一个 mind 用 org 1（部署时改名为 mind 的名字）。
- **Prometheus 没有租户。** collector 给每个数据点打上 `tenant` 标签（发送方带的同名标签被覆盖），并且只把
  `MIND_TENANT`（第一个 mind）的指标送进 Prometheus，别的 mind 的指标丢弃。要给第二个 mind 存指标，换成 Mimir
  或给它单独一个 Prometheus。指标里没有内容（只有 Claude Code 的花费、token、会话计数），内容都在 Loki 里。
- **不缓冲。** collector 不批量、不排队：后端收下了才回 2xx，后端拒绝或不在，发送方就收到错误，留着记录重发
  （Mindform 的导出器有落盘的积压）。Loki 丢弃时间和内容都相同的重复行，所以重发无害。

## Loki 的设置为什么是这样

- `retention_period: 0s`：永久保存。compactor 打开只是为了删除 API（`deletion_mode: filter-and-delete`）。
- `reject_old_samples: false`、`max_chunk_age: 1440h`：接受旧时间戳，补录一个 mind 在遥测打开前的日子。
  同一个流里，乱序的写入最多可以落后最新一条 `max_chunk_age/2`（30 天）。
- `query_ingesters_within: 0`：查询总是问 ingester，刚写进去的（包括补录的旧记录）立刻查得到，不必等 flush。
- `max_line_size: 4MB`、`max_structured_metadata_size: 4MB`：正文和属性都可以很长（Mindform 的正文拆到 192 KB
  一段，属性合计 32 KB；Claude Code 把提示和回答放进属性，中文一个属性可达 48 KB 且写两遍）。

## 部署

需要：Docker（compose v2）、主机上的 nginx、两个域名的证书（Let's Encrypt，webroot `/var/www/acme`）。

```bash
# 1. 把这个目录拷到部署的位置（不是 git 工作区：.env 和 data/ 只在部署里）
sudo mkdir -p /data/mindform-telemetry
sudo cp -r system/telemetry/. /data/mindform-telemetry/
cd /data/mindform-telemetry

# 2. 设置和密钥
cp .env.example .env && chmod 600 .env
#    填 MIND_TENANT、MIND_NAME、GRAFANA_ROOT_URL、GRAFANA_ADMIN_USER，其余用 openssl 生成：
for k in MIND_TOKEN_rem COLLECTOR_TOKEN GRAFANA_SECRET_KEY; do sed -i "s|^$k=.*|$k=$(openssl rand -hex 32)|" .env; done
sed -i "s|^GRAFANA_ADMIN_PASSWORD=.*|GRAFANA_ADMIN_PASSWORD=$(openssl rand -base64 33 | tr -d '/+=\n' | cut -c1-32)|" .env

# 3. 数据目录，各归各的容器用户
sudo mkdir -p data/{loki,tempo,prometheus,grafana}
sudo chown 10001:10001 data/loki data/tempo      # loki、tempo
sudo chown 65534:65534 data/prometheus           # prometheus (nobody)
sudo chown 472:0 data/grafana                    # grafana
sudo chmod 750 data/*

# 4. 启动
docker compose up -d
docker compose ps

# 5. 第一次启动后：把 org 1 改成 mind 的名字（只需一次）
set -a; . ./.env; set +a
printf 'user = "%s:%s"\n' "$GRAFANA_ADMIN_USER" "$GRAFANA_ADMIN_PASSWORD" | \
  curl -s -K - -X PUT -H 'Content-Type: application/json' -d "{\"name\":\"$MIND_NAME\"}" http://127.0.0.1:3000/api/orgs/1

# 6. nginx：两个 vhost 和 token 表（会先 nginx -t，不过就恢复原来的 vhost、不 reload）
sudo ./install telemetry.example.org grafana.example.org
```

`install` 是一个例子：它假定 nginx 的 `sites-available/sites-enabled` 布局、Let's Encrypt 的证书路径，
在有 `/etc/nginx/snippets/edge-https.conf` 的主机上（:443 由 stream 边缘转发）用它代替 `listen 443`。
它把密钥写进 `/etc/nginx/mindform-telemetry/`（root，600），vhost 文件本身不含密钥。改了 `.env` 里的 token 就重跑一次。

密钥要另存一份（如密码库）：`GRAFANA_SECRET_KEY` 加密 Grafana 库里数据源的租户头，恢复 Grafana 时必须是同一个值。

## 一个 Mindform 怎样接入

在 Mindform 那边（宿主机上，用 boot 工具；值从标准输入给，不进命令行和 shell 历史）：

```bash
sed -n 's/^MIND_TOKEN_rem=//p' /data/mindform-telemetry/.env | ./mindform -C <本体> secret set TELEMETRY_TOKEN
```

然后在本体的 `mindform.toml` 里打开 `[telemetry]`（`enabled = true`、`endpoint = "https://telemetry.example.org"`、
`token_env = "TELEMETRY_TOKEN"`，要 Claude Code 自己的遥测再加 `claude_code = true`），重启内核。
内核、模块和 `tools/backfill.py` 都往 `<endpoint>/v1/logs` 送，Claude Code 往 `/v1/logs`、`/v1/traces`、`/v1/metrics` 送，
全部带 `Authorization: Bearer <token>`。gRPC（`<host>:443`）也可以。

检查一条记录到没到：

```bash
docker compose exec -T grafana wget -qO- --header 'X-Scope-OrgID: aki' \
  'http://loki:3100/loki/api/v1/query?query=sum(count_over_time({service_name="mindform"}[1d]))'
```

## 再加一个 mind

1. `.env` 里加 `MIND_TOKEN_<租户>=$(openssl rand -hex 32)`，重跑 `sudo ./install …`。
2. 在 Grafana 里新建一个 org（服务器管理员：Administration → Organizations，或 `POST /api/orgs`），记下它的 id N；
   主人自动是它的 Admin。
3. 复制 `grafana/provisioning/datasources/mind.yaml` 和 `dashboards/mind.yaml` 为 `<租户>.yaml`，把 `orgId` 改成 N、
   `${MIND_TENANT}` 换成新租户；`docker compose restart grafana`。org 必须先存在，否则 Grafana 启动失败。
4. 指标见上面“Prometheus 没有租户”。

## 升级

镜像版本都钉死在 `docker-compose.yml` 里。升级一个服务：读它的发布说明（Loki、Tempo 的配置项会在大版本间改名或移除），
改版本号，然后

```bash
docker compose pull <服务> && docker compose up -d <服务>
docker compose logs --tail 50 <服务>
```

先备份 `data/`。配置改了（`loki/config.yaml` 等）同样 `docker compose up -d --force-recreate <服务>`。
Loki 的 schema（`tsdb`、`v13`）要换时只能加一段新的 `from:` 日期，不能改旧的。

## 备份

全部状态在 `data/`（Loki 的块、索引和 WAL；Tempo；Prometheus；Grafana 的 SQLite 库）加上 `.env`。

```bash
cd /data/mindform-telemetry
docker compose stop loki grafana          # 停下写入，得到一致的副本（发送方会积压并在之后重发）
sudo tar -C /data/mindform-telemetry -czf /备份/mindform-telemetry-$(date +%F).tgz data .env
docker compose start loki grafana
```

Loki 是档案本身，应当定期备份到另一台机器；Tempo 和 Prometheus 可以不备份。恢复：停栈，放回 `data/`（保持属主），
用同一个 `.env` 启动。

## 删除

Loki 的删除 API 只在内部网络上（没有对外入口），例如删掉某个租户里的一类记录：

```bash
docker run --rm --network mindform-telemetry_store curlimages/curl:8.11.1 -s -X POST -H 'X-Scope-OrgID: aki' \
  "http://loki:3100/loki/api/v1/delete?query=%7Bservice_name%3D%22mindform-selftest%22%7D&start=<unix秒>&end=<unix秒，不能在未来>"
```

请求 10 分钟内可以撤销（`delete_request_cancel_period`），之后由 compactor 执行。Tempo 没有删除 API，只能等过期。
Prometheus 的删除要 `--web.enable-admin-api`，默认没开。
