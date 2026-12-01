# relay

Mindform 自带的 Nostr 中继：`relay.py`，标准库加 `websockets`，存储是 SQLite。实现 NIP-01、NIP-11、NIP-40、NIP-42。
它只为“成员”服务，Gate 的测试也用它当中继。

## 规则

策略文件（`--policy`，JSON，改了自动重读）：

| 键 | 含义 |
|---|---|
| `members` | 成员的公钥（npub 或 hex）：主人、各个 Mindform。空：不限。 |
| `kinds` | 保存的 kind。默认 `0, 1059, 10050, 30570, 1570, 1571, 22242`。 |
| `url` | 中继自己的地址，NIP-42 的 AUTH 事件要带着它。空：不查。 |

- 礼物包装（kind 1059）只收寄给成员的（`p` 标签）；其他 kind 只收成员签名的。所以任何人都能给成员写信，
  成员发给外人的信要走对方的中继。
- 礼物包装只给收件人读：可能匹配到 1059 的订阅必须先 AUTH，`#p` 里只能是 AUTH 过的公钥。其他事件公开：
  任何人都能来查证书和吊销。
- kind 20000–29999 只转发不保存；带 NIP-40 `expiration` 的事件过期后不再给出，也不收已过期的。
- 可替换（0、3、10000–19999）和可寻址（30000–39999）的事件，较新的替换较旧的。

## 部署

在一台主人和 Mindform 都连得上的机器上，从仓库根目录：

```
cd system/relay
mkdir -p data && sudo chown 7447 data           # 容器里以 uid 7447 运行
cp policy.example.json data/policy.json          # 写上 url 和成员
echo RELAY_HOST=relay.example.org > .env         # 指向这台机器的域名
docker compose up -d
```

Caddy 在 443 上做 TLS（自动申请证书），转给中继的 7447。然后在每个 Mindform 上：

```
mindform config set modules.gate.relays '["wss://relay.example.org"]'
mindform config set modules.gate.enabled true
```

机器上已经有反向代理占着 443（例如 nginx）时，只起中继：`docker compose up -d relay`，它在 `127.0.0.1:7447`；
在已有的代理里给它一个域名（`$connection_upgrade` 要在 `http` 块里定义：`map $http_upgrade $connection_upgrade { default upgrade; "" close; }`）：

```
server {
    listen 443 ssl;
    server_name relay.example.org;
    # ssl_certificate ... 与其他站点相同
    location / {
        proxy_pass http://127.0.0.1:7447;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;   # map $http_upgrade: "upgrade", or "close" for NIP-11 over plain HTTP
        proxy_read_timeout 1h;
    }
}
```

新的成员加进 `data/policy.json` 即可，不用重启。数据在 `data/relay.db`，备份它就够了。

## 两地都连得上

主人在中国大陆、Mindform 的宿主机在境外（比如欧洲）时，中国大陆到境外公共中继（`relay.damus.io` 等）的连接经常不通，
欧洲到大陆的机器一般是通的。可选的做法：

1. **两个中继，都写进 `relays`**（推荐）。一个在欧洲（宿主机上），一个在离主人近、两边都通的地方：
   香港、东京、新加坡的 VPS，线路最好是 CN2 GIA 一类。Gate 向每个中继发布、从每个中继读取，重复的按 ID 去掉；
   一边不通时另一边照常。
2. **大陆的云主机**（阿里云、腾讯云）。从大陆最稳；用域名和 443 端口对外服务需要 ICP 备案。欧洲连过去一般没问题。
3. **一个境外中继加 Cloudflare 代理**。最省事，但 Cloudflare 的普通网络在大陆的可达性不稳定；它的中国网络需要企业版和备案。

不管哪种，都用标准的 `wss://域名:443` 和正规证书：非标准端口和自签证书更容易被干扰。
主人的手机或电脑上的 Nostr 客户端（例如 0xchat、Amethyst，支持 NIP-17 的）要把同样的中继设为私信中继。

## 不做的

- 不限速，不限每个连接的流量；成员以外的人能往里写寄给成员的礼物包装，一个陌生人可以塞满它。
- 不实现 NIP-09 删除、NIP-45 计数、NIP-50 搜索。
- `members` 为空时它是一个开放中继：只用于测试。
