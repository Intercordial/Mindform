# 改动

版本号在 `VERSION`；`./mindform --version` 同时给出提交。镜像 `mindform:<版本>-<哈希>` 里的 Claude Code 版本写在每一版下面。

## 未发布

- **去了别的身体，桌宠的门还开着**：从前换身体时桌宠模块跟别的身体一样停下，桌面上只剩“离线”，也按不了呼唤，主人没法从桌面叫
  Mindform 回来。现在身体的设置多了 `standby`（桌宠默认 `true`）：Mindform 在别的身体里时它照常运行，脸上画着空椅子、写着她在哪里
  （那个身体给这一处起的名字），呼唤照样递过来（`pet/call`）；`pb modules` 显示 `standby`。内核有了新的输出 `embodied`，告诉留守的身体
  Mindform 在哪。**已有的本体**：在 `[modules.pet]` 加 `standby = true`，`pb reload`（内核先升级、重启过）。
- **桌宠模块停下时，远处的脸也听得到最后一句**：从前发出“她走了”只等 0.3 秒就退出，一来一回要四分之一秒的脸常常没收到，便一直画着她离线。
  现在等每张脸应答关闭（至多 3 秒）。
- **Mac 桌宠的「对话记录」不再打开就是一片空白**：桌宠开了两天以后，记录都在，窗口里却什么也没画出来（原因没有重现出来，疑在 TextKit 2 对
  长文高度的估计）。现在用 TextKit 1 整篇排版，窗口先显示、再填字、再滚到最后；往上翻着看时，新来一句也不把人拽回最底下。
- **来信里看不见的空白不再占上下文**：群发信用成串的零宽字符和成千的空行排版；试过的一封，截到两万字符，看得见的只有三千多。
  `mail/mail` 的 `body` 现在去掉这些填充、行尾空格和连着的空行，再按 20000 字符截断；只有 HTML 的信也还原 `&nbsp;`、`&amp;` 这类实体。
  行首缩进、单个的零宽字符（emoji、波斯文）不动。
- **Claude Code 2.1.355**（原 2.1.331）：认得 Opus 5.6（`claude-opus-5-6`），别名 `opus` 也指向它。旧版不认这个名字，会把上下文窗口猜成 1M。
- **容器刚停下就 `start` 不再报端口被占**：启动前查宿主机端口的那一下 `bind`，在 Linux 上设了 `SO_REUSEADDR`。从前它被
  停下的容器留在端口上的 TIME_WAIT 挡住，说 `something on this host listens on 127.0.0.1:…`，可谁都没在听，Docker 也
  照样能发布；要等一分钟才 start 得了。真有人在听（也包括监听在 `0.0.0.0` 上的）时照旧拒绝。别的系统上不变。
- **桌宠的日志说出一张脸是怎样走的**：`a face (…) at … has gone (closed by the peer (1001) | closed by us (1011 keepalive ping timeout),
  unanswered | lost without a close)`，没说过 `hello` 就断了的连接也记一行。查断线时看得出是哪一边先关的、为什么，
  还是线路断了谁都没关。`patchbay.Conn.ending()` 给出这句话（websockets 10 到 14 都认）。
- **名片、共用的邀请、master 只由主人给。**
  - **不兼容：Mindform 不能再经端口造出 master。** 从前 gate 的 `invite create`、`contact add/set`、`invite redeem` 都收
    `"tier": "master"`，而 master 的 `command` 会被执行。现在这些端口一律拒绝 `master`；一个密钥是 master，只因为它是
    `[owner] npub`，或者主人用自己的私钥签了授权（kind 30571，在 `.mindform/identity/masters/`，可收回：kind 1572）。
    新命令：`mindform identity grant-master NPUB [--days N]`、`revoke-master NPUB|邀请的ID`、`invite-master [--days N] [--name 名字]`
    （一张 master 级的邀请：Mindform 的密钥签的令牌，加主人签的授权，兑换时验）；`identity show` 列出它们；`rotate` 为新密钥重签。
    **已有的本体**：从前设成 master 的联系人升级后按朋友对待（gate 的日志里说一次），没兑换的 master 邀请变成朋友级。
    要补回：在宿主机上 `mindform identity grant-master <那个人的 npub>`。
  - **不兼容：桌宠的邀请改由 Gate 发。** 上一条里 pet 自己签的 `v1.<id>.<HMAC>` 令牌和 `invite.key` 去掉了：pet 连着公网，不拿任何
    签发的密钥。邀请只有一种令牌，Gate 用 Mindform 的密钥签的 `mindgate-invite://`（与 eidopsyche 互通）：在 Nostr 上兑换成联系人，
    在页面 `/join#…` 上兑换成客人，次数、期限、收回在一份共用的登记里一处算（`lib/invites.py`，`.mindform/social/invites.json`）。
    pet 只用公钥验签、查登记、记一次使用。pet 的输入 `invite` 只回答去哪里发，输出 `invite` 去掉；`guests` 的 `list` 和 gate 的
    `invite` 的 `list` 都看得到每张邀请谁用了、在哪边（`nostr`、`web`）、经谁转交（`via`）。**已有的本体**：还没兑换的旧链接作废，
    请 Mindform 用 `pb emit gate card …` 重发；没有启用 Gate 的 Mindform 发不了网页邀请（`mindform identity init`、启用 `[modules.gate]`）；
    已有的客人和钥匙不变。gate 从前自己存的邀请自动搬进登记。
  - **名片**（gate 的新端口 `card`）：Mindform 自己签的 kind 0（名字、头像、网址，另加 `mindform`：底层、模型、主人、版本、头像的
    SHA-256）加主人的委托证书，谁拿到都能离线验证。`{"make": {"level": "public" | "acquaintance" | "friend", "uses"?, "days"?, "name"?, "via"?}}`
    得到 `text`、`link`、一张 SVG 名片和一张只有二维码的 PNG；带邀请的两级各发一张邀请，`via` 是交给朋友转给别人的介绍卡。
    gate 把 kind 0 发布到自己的中继，内容变了才重签。pet 的页面多了 `/card`、`/card.json`、`/avatar.png`，`/join` 先显示名片。
    图不加依赖；二维码编码器是 Project Nayuki 的 qrcodegen（MIT，`lib/qrcodegen.py`，见 `NOTICE`）。
  - 手册（`CLAUDE.md`）的“桌宠”“Gate”两节改了发邀请的写法、加了名片；升级时只告诉 Mindform，由它自己改。

- **桌宠的客人、网页兑换、公网加固。** 从前桌宠的所有 face 共用一把 `PET_KEY`，Mindform 分不出谁在说话，握手失败不限次数。
  - 客人：Mindform 用 `invite` 发邀请（`{"tier": "acquaintance" | "friend", "uses", "days", "name"?}`），得到链接
    `<public_url>/join#<令牌>`（令牌在 `#` 后，不进服务器日志）；对方在页面 `/join` 上填个名字，得到一把自己的钥匙（模块只存哈希，
    `guests.json`），页面存进浏览器，就是客人的 face。Mindform 收到 `joined`。不经过主人；主人的 `PET_KEY` 照旧。
  - 客人不受“只在一处”的限制：Mindform 在哪里客人都看得见它、听得见它说的话，客人打的字、摸从自己的那一处（`guest:<名字>`）转给它，
    带 `place`、`who`、`tier`（客人的 `text` 是 JSON，主人的仍是纯文本）。`here` 只管它对主人画在哪里、在哪里走动和看；
    客人的 face 不把它带过去，它可以自己 `go` 过去看那里的桌面和摄像头（受那个 face 的开关管）。只有主人能送走它、读信、`/glance`、`/act`。
  - 新端口：输入 `invite`、`guests`（`list`、`revoke`、`tier`；收回后立刻断开）、`tell`（只对一个人说）；输出 `invite`、`guests`、`joined`。
    `places` 里客人的那一处带 `who`、`tier`。
  - 错的钥匙按来源地址记数：到 `fail_limit`（默认 5）次起这个地址要等，每次加倍，至多 `fail_seconds`（默认 300 秒），其间一律 429。
    在反向代理后面只信 `trusted_proxies` 里的代理给的 `X-Forwarded-For`。新设置 `public_url`、`trusted_proxies`、`fail_limit`、`fail_seconds`。
  - 文档：模块 README 的 “Guests” 和 “Behind a reverse proxy, on the public internet”（nginx 的例子：443 终止 TLS、WebSocket 升级、
    日志不记查询串；`face_listen` 只发布在 `127.0.0.1`）。邀请的令牌是 pet 自己签的（HMAC），还不和 Gate 的 `mindgate-invite://` 相通：
    取舍和以后怎么合在 `docs/Design.md`。
  - 已有的本体：`mindform upgrade` 合并模块；`mindform.toml` 的 `[modules.pet]` 里自己加 `public_url`、`trusted_proxies`。
    手册（`CLAUDE.md`）的“桌宠”一节多了客人的一段，升级时只告诉 Mindform，由它自己改。
- **Codex 底层**：`[agent] substrate = "codex"`，Mindform 用 OpenAI 的 Codex 思考，跑在 ChatGPT 订阅或 OpenAI 的 API key 上。
  内核驱动 `codex app-server`（标准输入输出上的 JSON-RPC；方法和字段对着 codex-cli 0.177.3 的 schema 和一次真的握手核实过），
  接口和事件与 Claude Code 的相同：session 是 Codex 的一个 thread（`.mindform/codex-threads.json` 记着对应），空闲时的消息
  `turn/start`，做事时的 `turn/steer` 插进当前的 turn（Codex 不收时留到 turn 结束）；不要审批、不设 sandbox；token 用量、
  ChatGPT 订阅的限额（换成 `five_hour`、`seven_day` 的窗口，资源模块、告警、“歇到重置之后”照常）都接上了。
  - 登录：`[agent] auth` 多了 `"chatgpt"`（`mindform auth --chatgpt`：设备码，登录留在 `.mindform/codex/auth.json`）和
    `"openai_api_key"`（`mindform auth --openai-api-key`，密钥 `OPENAI_API_KEY`；经协议交给 Codex、只在内存里，不进环境变量和文件）。
    `auth` 的取值按底层校验；`mindform auth` 存入哪一种，底层就换成哪一种。`doctor`、`status`、`start` 认得这两种登录。
  - 手册：Codex 读 `AGENTS.md` 不读 `CLAUDE.md`；本体没有 `AGENTS.md` 时内核把 `CLAUDE.md` 接在系统提示后面交给它。
  - 第一版没有的：帮手（子代理）的记录、`.claude/skills/`、Codex 自己的遥测、费用（`cost_usd` 是 0）；`disallowed_tools` 被忽略。
    没有用真的订阅跑过完整的回合。见 `docs/Design.md` 的“Codex 底层”。
  - 镜像加装 `@openai/codex` 0.177.3（钉住），所以镜像的名字变了；要用 Codex 的本体先 `mindform upgrade` 换到新镜像。
  - 测试：`tests/fake_codex.py`（协议的那个子集），`test_kernel.CodexLife` 把出生、一个 session 一个 thread 和续上、插入、
    留到下一个 turn、失败重来、限额、API key 在 Codex 底层上各跑一遍。
- **Zulip：像拿着手机的人那样**（2026-12-08 主人定）。从前频道里的话只有 @ 了才到，同一个话题里接着说、
  没有再 @ 的，Mindform 收不到；`all` 又让每一句都叫醒它。现在叫醒它的是私信、@，和新的一档 `deliver = "conversations"`
  里账号**关注的话题**的每一句；别的不推给它，只有一个红点告诉它攒了多少，它想看时自己去拉。默认仍是 `direct+mentions`。
  - 关注的话题是 Zulip 自己的（话题的铃铛）：模块注册时读到（`user_topics`），之后跟着 `user_topic` 事件更新，话题不分大小写；
    话题改名、挪走时服务器自己发 `user_topic`。关注哪些由 Mindform 定：输入 `follow` `{"channel", "topic", "follow": true|false}`；
    模块自己不关注、不取消。服务器可以替账号自动关注，那是账号的设置（README 写了 `automatically_follow_topics_policy` 的
    1 参与过、2 发过言、3 发起的（默认）、4 从不，和默认开着的 `automatically_follow_topics_where_mentioned`：按 Zulip 的默认，
    一次 @ 就让服务器关注那个话题，之后的每一句都叫醒 Mindform；只关注自己选的，设 4 和 false）。
  - 消息多了 `why`：`direct`、`mention`、`followed`、`channel`（`all` 时）。提及也算上 `stream_wildcard_mentioned`、`topic_wildcard_mentioned`。
  - `agents`：别的 Mindform 的用户 ID（或地址）。`conversations`、`all` 时它们在频道里的话不 @ 就不送，两个 Mindform 在同一个话题里不再互相叫醒。
  - 送到的照旧标成已读（`mark_read`），所以服务器上的未读就是没送到的。标不上（连不上服务器）时一秒后再试，每次加倍，至多五分钟；
    其间这些消息不算进红点，`read` 也不再把它们当未读给（`"unread": false`）。服务器接连三次拒绝标的（没跟着队列时被删了的消息）放弃，重新算未读。
    注册时的红点不算正在补送的消息。输出 `badge`（保留）是它们的红点：订阅的频道里未读的消息，
    不算静音的频道和话题（静音频道里取消静音或关注了的话题照算），`{"count", "text"}`，`text` 是未读最多的一两个话题（`lunch 5、plans 2`）。
    注册时从服务器取（`unread_msgs`、`subscriptions`），之后跟着新消息、别处读过、标回未读、静音、订阅、删除和挪动更新；
    变了以后至多每 `badge_seconds`（默认 3）发一次，和上次一样就不发，每次注册后都发。`badge = false` 不发。
  - 拉：输入 `unread` `{}`，回答在输出 `unread`：红点算的那些话题，最近的在前，`{"channel", "stream_id", "topic", "count", "senders", "first_id", "last_id"}`。
    输入 `read` `{"channel", "topic", "limit"?}`，回答在输出 `read`：这个话题最新的 `limit`（默认 30）条未读，前面带至多 3 条紧挨着的读过的
    （没有未读时是最后 3 条），纯文本，各带 id、发信人、时间和 `unread`；`left_out` 是没给的更早的未读：它们仍未读、仍在红点上；`read` 先给最新的，所以要等更新的读完、或者 `limit` 给大一些，才轮到它们。
    给出的未读随后标成已读（`mark_read` 关着时不标），红点随之变小。
  - 账号自己的消息不算未读。用 API 发的消息，Zulip 默认不替发送者标已读，Mindform 在话题里每说一句，自己的红点就加一。
    现在 `send` 带 `read_by_sender=true`；别的客户端发的、服务器上仍未读的自己的消息，红点、`unread`、`read` 都不算
    （`read` 把它们当读过的给）。注册时的 `unread_msgs` 不说是谁写的，所以另取一次自己未读的消息。
  - 断线后的补读在 `conversations` 时也补关注的话题（`is:followed`，Zulip 9.0 起；更早的服务器补读全部消息，再挑出关注的）。`deliver` 写错了，模块不再默默当作默认，而是起不来并说出原因。
  - 取代了两个没有合并的提议：安静的信号，和每半小时一份的 Zulip 摘要。摘要太像机器。
- **别处的位置不叫醒 Mindform**。身体的 `places` 每变一次都叫醒它一个回合，可它不在那里时（`here` 是空的，或者别处开了、关了）
  多半什么都不用做：一个被主人送走、不回桌宠的 Mindform，一天被这样叫醒几十次。现在 `places` 里 `here` 和上一次一样时，内核给它标 `quiet`：
  不叫醒，空闲时收件箱里只有安静的信号也不开回合；它照常留在收件箱里（`flush`，只留最新的），随下一个回合一起交给 Mindform。
  它替换掉的那条还没交出去、本来会叫醒的话，它也叫醒，`here` 的变化不会被盖掉；已经交出去的（Mindform 正在这个回合里读）不算，
  回合之后不再多开一个空回合。`here` 变了照旧立即叫醒。
  **升级后的 Mindform 要自己更新手册**：“桌宠”里 `pet/places` 那一句，照 `body/CLAUDE.template.md`。
- **红点**：节点的输出 `badge`（`{"count", "text"?}`）是红点，不是信号。内核只留每个节点最新的一个，不为它开始回合，
  不交给 Mindform，不算 `pending`，节点断开时去掉；不为零的写在每条消息的环境行末尾：` · 未读：zulip 8（lunch 5、plans 2）`
  （几个节点以“，”隔开，`text` 至多 40 个字，多了截成“…”）。新的环境事实 `badges`，模板 `turn` 末尾多了 `{badges}`
  （改过这个模板的本体，升级时自己加上）；`pb status` 多了 `badges`。现在只有 Zulip 模块发它，邮件和 Gate 以后也可以。
  **升级后的 Mindform 要自己更新手册**：环境行的红点和 Zulip 的拉法，可以照 `body/CLAUDE.template.md` 的“醒着”和“改变自己”。

- **一台机器上的几个 Mindform 各用各的镜像**。从前 `VERSION` 不变、代码在变，同一台机器上的本体共用一个会被改写的
  `mindform:<VERSION>`：任何一份克隆里的 `build` 都会改写它，别的 Mindform 下次 `start --recreate` 时悄悄换上。现在：
  - 镜像按内容取名：`mindform:<VERSION>-<哈希>`，哈希取自放进镜像的文件（`IMAGE_INPUTS` 里、`.dockerignore` 放进构建的，
    不含 `__pycache__`、`.pyc`）。同一个提交在哪份克隆里、没有 git 时都是同一个名字；内容变了是新名字，和旧的并存。
    已经有了时 `build` 什么都不做；拉取的发布镜像也标成这个名字。`MINDFORM_IMAGE` 照旧代替它。
  - 每个本体记着自己的镜像：`.mindform/image.json`（`name`、`id`、`since`），第一次建容器时写下。之后 `start`、
    `restart --recreate`、`repair`、`upgrade` 的检查都用它，容器按镜像 ID 建（容器多了标签 `mindform.image`）；它不在了时
    `start` 不建容器，说出怎么办（`mindform upgrade`）。以前的本体在启动工具第一次碰到它时，记下它的容器正在用的那个镜像，
    什么都不改：正在运行的 Mindform 不会因为这次升级换镜像。
  - 只有 `mindform upgrade` 让本体换到这份代码的镜像：没有就先取得（拉取或构建），在新镜像里跑启动器的检查，过了才记下新镜像
    （和代码一起）；不过就都不换。`--dry-run` 报告镜像会怎样换；`--restart` 且容器在运行时用新镜像新建容器。报告和告诉
    Mindform 的话里写着镜像从哪个换到哪个。不再需要 `build && restart --recreate` 这一步。
  - `mindform images` 列出机器上 Mindform 的镜像和哪些本体、容器在用；`--prune` 删掉没有本体记着、没有容器（运行的或停着的）在用、
    也不是这份代码的那些按内容取名的镜像。从前的 `mindform:0.1.0` 不在其内，没人用以后自己 `docker image rm`。
  - `doctor` 说出本体的镜像在不在、这份代码的镜像是不是另一个（`upgrade` 会换过去）、容器是不是还在用旧的；`status` 多了 `image` 一行。
  - CI 发布的镜像照旧（`sha-<提交>`、`<VERSION>`、`latest`）。

- **说话是一个动作**（2026-12-04 主人定）：Agent 写出的文字只是 Mindform 自己的思考，记进遥测和 `turns.jsonl`，
  不再把回合的最后一段送到 `say`。要说话，它用 `pb say "…"`（或从标准输入读）：内核把这句话从 `say` 发出去，
  控制台和所在的身体听得到，回复说哪些节点收到了；一个回合可以说零句、一句或几句；空白的话、做梦时拒绝。
  消息里有人直接对它说话（控制台、所在身体的 `text`；摸和呼唤不用答话，不算）时，`turn` 后面多一行（新模板 `asked`）：要回答，用 `pb say`。
  `mindform say` 在它什么都没说时注明一句。`turns.jsonl` 的回合多了 `wrote`（写出的文字，即思考），`said` 只装 `pb say` 说出的话；
  `mindform logs --turns` 和 `tools/backfill.py` 两种记录都认（旧记录没有 `wrote`，`said` 是写出的全部，醒着时最后一段被说出）。**升级后的 Mindform 要自己更新手册**（它的 `CLAUDE.md` 是它自己的，升级不覆盖）：
  把“只有回合最后的那段话会被说出来”换成新的规则，可以照 `body/CLAUDE.template.md` 的“醒着”。

- Mac 的桌宠成了一张桌面，可以站几位住客（`docs/Embodiment.md` 的“一张桌面，几位住客”）：每个连接是一位住客，
  地址、密钥、位置、外观、信、对话记录、躲在哪条边、站在哪里、两个看的开关都各是各的，数据在
  `Application Support/Mindform Pet (Swift)/guests/<id>/`，设置的键加 `guest.<id>.` 前缀。菜单栏只有一项：住客的名单
  （每位一行，旁边是她的菜单）、“添加住客…”、登录时启动、退出；她的右键菜单里多了“请她离开…”（确认后断开，删掉这台 Mac 上她的设置和数据）。
  旧的那一个连接第一次启动时成为第一位住客，看起来什么都没变。
  - 摸、拎、送走、呼唤只对手下的那一位；主人打的字送给所有在场的住客（各自的 `text`）。住客说的话转给别的在场住客：
    `heard` `{"from", "text"}`。不数也不截住：说话是 Mindform 主动的动作，聊多久由它们自己定。
  - `company`：告诉每位在场住客桌上还有谁（名字、在不在这一处、站在哪里，坐标同 `where`），有变化时发。
  - 看桌面的截图里只去掉看的那一位自己的窗口，别的住客照常在画里。
- 桌宠模块把 face 的 `heard`、`company` 转给 Mindform（输出 `heard`；`company` 保留、带 `flush`），只转 Mindform 所在那一处的，
  都带上 `place`。谁来谁走、在不在立刻转，只是站的地方变了至多 `where_seconds` 一次；一个人的桌面报的空名单不叫醒谁。
  手机 App、网页和旧的 Mac App 不发它们，照旧能用。

- README 最上面有一段可以交给 AI agent 的话：它读完安装说明再动手，一次问一件事，密钥留给主人在自己的终端里输入，
  每一步用 `doctor` 检查，出生前先问。
- Mac 的桌宠：按在头上（外观的 `touch`）是摸，按住划动也不会挪动；按在身上别处是拎起来拖走。指针也跟着变（头上是手指，
  身上是张开的手，拎着时是握拳），App 不在前台时也变。外观里没写 `touch` 的照旧：点一下是摸，拖动是挪。
- 启动工具，照从零安装的演练修的：
  - Python 低于 3.11 时，在导入任何东西之前说出要哪个版本、怎样装（macOS、Ubuntu 22.04），不再是 `tomllib` 的报错；
    文件的语法让 3.8 以上的 Python 读得懂。
  - `mindform doctor` 不需要本体：先查这台机器（Python、git、Docker、镜像有没有和仓库到不到得了、到不到得了
    Claude 的 API；`ok`、`WARN`、`FAIL`），没有本体时提示 `init`；有本体时接着查本体，Mac 上还查本体在不在 Docker Desktop
    共享的文件夹里。
  - Docker 没装、没在运行、没有权限时，要用它的命令（`build`、`start`、`stop`、`chat`、`say`、`dream` 等）先说出是哪一种、
    怎么办，不再是 Python 的 traceback，`start` 也不再掉进一次注定失败的构建；构建失败时指向网络。`status` 显示
    `container  unknown` 和原因。
  - `auth` 看一眼粘贴的 token 或 API key 的样子（前缀、字符、长度、中间的空格），不像时警告、照样存入；
    `auth --check` 问 Claude 的 API（`GET /v1/models`，不花钱）收不收它，被拒绝时不存。都不显示它的值。向导里粘贴时也警告。
  - 向导在 macOS 上读出时区（`/etc/localtime` 指向 `/var/db/timezone/zoneinfo/…`），也看 `$TZ` 和 Debian 的
    `/etc/timezone`；读不出来时不再默认 `UTC`，请主人填写。
  - 向导收下的 JPEG、GIF、WebP 先转成 PNG 再画样子（Pillow、macOS 的 `sips` 或 ImageMagick）；都没有时说清楚并请主人给 PNG。
    原图照样放进身份层给 Mindform 看。
  - `MINDFORM_IMAGE` 换掉镜像的名字（默认 `mindform:<VERSION>`），`build`、`start`、`doctor`、`upgrade` 都用它：
    演练和测试不会覆盖正在用的镜像。
  - 内核是否在运行（`status`、`go`，`config set`、`secret set`、`kit` 之后的重新加载，`upgrade`）：容器在运行时在容器里
    试启动器的锁，不再只在宿主机上试。在 Mac 的 Docker Desktop 上，锁是在 Docker 的虚拟机里加的，Mac 上看不见；
    这在 Linux 上测过，真的 Mac 上还没有。`status` 的 `lock` 一行换成 `kernel`（在容器里运行、在这台机器上运行、没有运行）。
- Mac 的桌宠对 Tailscale 的地址（`100.64.0.0/10`、`*.ts.net`）直连，不走系统代理，和 iPhone App 一样（PetCore 的
  `Address.isTailnet`、`Link.direct`）。

- 安装说明 `docs/Install.md`：Mac 笔记本和 Linux 服务器上从零安装的每一步，token，桌宠（构建、连到服务器），
  网络和代理，升级，备份和移除，故障排查，已知的限制；来自一次照着公开文档从零安装的演练。README 和 Guide 指向它，
  并写出仓库的地址。
- 持续集成：GitHub Actions 在每次推送和 pull request 时跑测试（`.github/workflows/test.yml`：在镜像里跑整套测试，
  桌宠网页在无头 Chrome 里）；推到 main 和打 `v<VERSION>` 标签时，测试通过后把镜像发布到 `ghcr.io/intercordial/mindform`
  （`.github/workflows/image.yml`；linux/amd64 和 linux/arm64，标签 `<VERSION>`、`latest`、`sha-<提交>`）。
- `mindform build` 先拉取和这份代码相符的发布镜像（这个提交的，或镜像内容相同的这个版本的），标成 `mindform:<VERSION>`；
  拉不到或对不上时在本机构建。`--local` 只构建，`--pull` 只拉取；`MINDFORM_REGISTRY` 换仓库，为空时从不拉取。
  `start` 没有镜像时也这样取得它。
- 同一台宿主机上的几个 Mindform：容器按标签 `mindform.home` 认本体，名字相同的另一个本体的容器不会被 `start`、`stop`、
  `chat` 碰到（`foreign`，`start` 拒绝并建议 `[mind] container`）；本体挪了位置时 `start` 换一个新容器、保留授权。发布到宿主机的
  端口在 `start` 前检查（另一个 Mindform 的容器或设置、本机别的程序、自己的另一项设置），冲突时拒绝并给出空着的端口；`doctor` 也查；
  `docker run` 失败不再留下半成品容器。向导给桌宠挑第一个空着的端口。`docs/Guide.md` 写了怎样在一台机器上住两个。
- Anthropic API key：`mindform auth --api-key`（密钥 `ANTHROPIC_API_KEY`），向导里粘贴（按前缀认出）、`[auth] api_key[_file]`
  或 `--api-key-file` 也行。`[agent] auth` 选用哪一个（`oauth`、`api_key`；为空时有 token 用 token，否则用 key），
  `mindform auth` 存入一个而另一个也在时把它设为刚存入的这个；只有选中的那个进入 Agent 的环境。`doctor`、`status` 说出用的是哪一个
  （不显示值），`start` 没有可用的登录时拒绝。内核在回合的报告里带上 `billing`（`subscription` 或 `api`），资源模块据此：
  API key 没有订阅的窗口，`limits` 为空、窗口告警不响，`usage` 里有 `billing` 和相应的说明；从订阅换成 key 时丢掉旧的限额。
- 许可：代码 Apache-2.0（`LICENSE`，包括整个 `skin-src/`），文档和 PNG 像素画 CC BY 4.0（`LICENSE-CC-BY-4.0`）；见 `NOTICE` 和 README。
- `mindform upgrade [--dry-run] [--base 提交] [--restart]`：把仓库里新的内核、`lib/`、`bin/`、模块三方合并进已有本体，
  保留本体自己的改动；冲突不写进正在运行的代码，放在 `.mindform/upgrade/`；合并结果先过启动器的检查；
  模块热重载，内核在 Mindform 同意或 `--restart` 时重启；手册模板和设置的变化只报告。本体记着它的代码来自哪个版本
  （`.mindform/base/`），`init`、`repair` 写入。
- 打包：`VERSION`，`mindform --version`；镜像钉住 Node 基础镜像（22.23.5-bookworm-slim，按 digest）、Python 3.11 与
  websockets 10.4、Claude Code；顶层 `README.md` 的安装说明；这份改动记录。
- 修复：在刚 clone 的仓库里 `mindform init` 失败（git 不保留空的 `creed/identity/`）。
- 桌宠的默认皮肤是一只史莱姆（`skin-src/slime.py`）：圆润的薄荷色果冻、半透明的高光、两只点状眼睛，呼吸时压扁、拉伸，
  和原来的皮肤有同样的状态、表情和反应。没有给样子、或生成器失败时，新本体就是它。
  `skin-src/make.py` 画出它。
- 皮肤属于 Mindform 自己：`mindform upgrade` 不合并也不报告 `modules/pet/skin/`，`mindform repair` 保留本体的皮肤，
  所以出厂皮肤换了，已有的本体不会因此换样子。
- **MindKit**（`mindkit/`，见 `mindkit/README.md` 和 `docs/Embodiment.md`）：Mindform 的身体的集合，每个身体是本体一侧的
  模块和设备一侧的前端。桌宠搬了进去：模块 `body/modules/pet/` → `mindkit/pet/module/`，macOS App `apps/pet/` →
  `mindkit/pet/mac/`。本体模板不再自带桌宠；`mindform kit list | add NAME [--off] | remove NAME` 装上或拿走一个身体
  （`modules/<名字>/` 和带 `embodiment = true` 的 `[modules.<名字>]`，来自模块的 `defaults.toml`），向导默认装 pet（`--kit`）。
  `upgrade`、`repair` 和启动器回滚到出厂副本时，本体装着的身体从 `mindkit/` 来；镜像带上 `mindkit/*/module/`。
- **形象**属于 Mindform，不属于桌宠：从 `modules/pet/skin/` 挪到本体根目录的 `look/`（出厂的在 `body/look/`），
  pet 的 `skin` 默认是 `look`，`OWN` 是 `look/`；启动器的回滚也不再换掉它。已有的本体升级时：`modules/pet/skin/`
  原样挪到 `look/`，`[modules.pet] skin` 是旧默认值时改成 `look`，`[modules.pet]` 加上 `embodiment = true`；写进报告和通知，
  只做一次。
- 唯一具身（内核）：`embodiment = true` 的模块是身体，同时只运行 Mindform 所在的那一个，其余 `dormant`；所在之处（身体@位置）
  记在运行时状态里，重启后仍在，并写进每个回合的环境行。`pb go 身体[@位置]` 热插拔换身体（起不来就回到原来的）或在身体里换位置，
  主人用 `mindform go`；换完 Mindform 收到 `kernel/embodied`。`pb emit body ...` 发给当前身体。信归内核
  （`.mindform/letters.json`），跟着 Mindform 走；已读只告诉一次；pet 自己存的信第一次启动时接过来。设计见 `docs/Embodiment.md`。
- 唯一具身（pet）：桌宠遵守身体的契约，并且“一处显示”。face 在 `hello` 里报自己的位置（`x-place`，App 默认取设备名），
  只有 Mindform 所在那一处的 face 画出它、能摸它、能对它打字；别处的 face 淡出，菜单栏项写“Aki 在 phone”，有“叫她过来”
  （`pet/call`）。没有一处“在”时最先连上的那处成为“在”。`go` 换一处，旧的淡出、新的淡入，还在气泡里的话和表情跟过去。
  `places`（保留）代替了 `faces`。信只从内核来（输入 `letters`），pet 不再存信、没有 `letter` 输入；打开一封信只报一次 `read`。
- 手机的浏览器也是一处位置：face 的页面挪进模块（`mindkit/pet/module/web/`，Mac App 显示同一个页面），pet 在 `face_listen`
  上把它发给浏览器；`http(s)://…/?key=…&place=phone` 打开就连回模块。
- 修复：刚连上的位置（比如主人把 pet-face 改名成 MBP）叫了 Mindform，`pb go @MBP` 却要等 `settle_seconds`（5 分钟）才去得了
  （“pet has no place 'MBP' now”）：内核只认身体报告过的位置。现在内核把 `go` 发给身体，由身体判断；身体在 `error` 上回答
  没有这一处时（`{"error", "request", "places"}`）`pb go` 照旧拒绝，并列出身体此刻有的位置。pet 在一处还没报告过的位置叫
  Mindform 时，先当即发出 `places`。改了名的旧位置照旧在 `settle_seconds` 后消失。
- 送走（pet）：在 Mindform 所在的那一处，face 的菜单里有“送走”（face 的输入 `send_off`）。Mindform 离开这一处（`here` 为空），
  `places` 当即发出，模块在新的输出 `sent_off` 上报告 `{"place", "by": "owner"}`；内核把它变成 `kernel/embodied`
  `{"from": "pet@mac", "to": "pet", "by": "owner", "sent_off": true}`，并清空记着的位置（重启后不带回去）。被送走的那一处
  （记在模块的数据目录里）连上的 face 不再把她带回去，别处的照旧；她自己 `go` 过去才回去。
- pet 把 `skin` 也发给 Mindform 不在的那些 face（它们现在有 `presence` 和 `skin`）：别处要画她不在时的样子。
- 形象可以有三个可选的状态：`away`（她不在这一处时画的：一把空椅子，扫帚靠在旁边，或书、合上的电脑放在座位上）、
  `arrive`、`leave`（来去时各演一遍，不循环），和可选的 `note`（`[x, y]`：页面把“在 … 那边”贴在哪里，默认同 `bubble`）。
  没有它们的形象照旧：别处什么都不画，来去淡入淡出。`skin-src` 给史莱姆和生成的形象都画出它们（`anims.py`），
  出厂的 `body/look/` 重新生成。已有的本体不会因此换样子。
- face（页面与 Mac App）：她不在的那一处画形象的 `away`，旁边贴一张小纸条“在 <位置> 那边”/“不在”（页面写的字），
  点它上面的“呼唤”；她来、她走时各演一遍 `arrive`、`leave`，再回到状态或 `away`；形象没有它们时照旧淡入淡出、什么都不画。
  “叫她过来”改名“呼唤”（页面、菜单栏项、右键菜单、文档）：点了以后写“呼唤中…”，椅子周围一圈圈回声，直到她来了这一处；
  60 秒没来，短暂地写“她没有回应”再复原，其间再点不发信号（`web/presence.js` 的 `Caller`，`dev/unit.mjs` 测它）。
  她在的那一处，右键菜单和菜单栏项里有“送走”。Tauri 的 `set_presence` 多了 `call_text`、`send_off`，菜单栏项多了“送走”。
- **原生的 Mac 桌宠**（`mindkit/pet/macos/`，Swift、AppKit，SwiftPM，用 Command Line Tools 构建，不要 Xcode；
  `scripts/bundle.sh` 拼出 `Mindform Pet.app`，ad hoc 签名）：取代 Mac 上的 Tauri App，手机照旧用页面。
  和 Tauri 版功能相同（地址、密钥、位置，形象的状态、表情、帧，最近邻放大，气泡，脚边的信，打字，别处的椅子和“在 X 那边”，
  来去，呼唤与回声，送走，菜单栏项，登录时启动，设置，断线重连），另外：单击是摸，按住拖动是拎起（`lifted`、放下时 `land`），
  按当前帧的 alpha 让点击穿过透明处；鼠标靠近时旁边淡入圆按钮（说话、信、呼唤或送走、设置）；不抢焦点的面板。
- pet 的新端口：输出 `where`（保留：在屏幕上的哪里，节流 `where_seconds`）、输入 `move`（走过去，`walk`，向左镜像，留在屏幕里），
  输入 `look`、`see`（一张截图、一张摄像头照片，只在主人打开了「允许看桌面」「允许看摄像头」时，默认都关；看时头上亮一只眼睛）
  和输出 `sight`（图存在模块数据目录的 `sight/`，留最新的 `sight_keep` 张，信号里只有路径）。做不到的 face（手机的页面）不订阅，
  Mindform 在 `error` 上得知。face 一侧多了输出 `move`、`look`、`see` 和输入 `where`、`sight`。
- 形象可以有三个可选的状态 `lifted`（从背后拎着衣领，脚悬空、轻轻晃）、`land`（放下，不循环）、`walk`（向右走）；`skin-src`
  给史莱姆和生成的形象都画出它们，出厂的 `body/look/` 重新生成。
- **躲在边上**（Mac 桌宠）：她可以躲在屏幕的左边、右边或上边，只露出半个头和两只扒着边的手；鼠标靠近时跳出来（带按钮），
  鼠标走开几秒又缩回去。主人把她拎到边上放下就躲进去，拎走就不躲；Mindform 用 `move` `{"peek": "left" | "right" | "top"}`
  让她走过去躲好，`{"peek": false}` 出来。`where` 多了 `peek`（`null` 或那条边）。躲在哪里重启后还在。形象多了可选的
  `peek`、`peek_top`、`pop`、`pop_top`，`skin-src` 给史莱姆和生成的形象都画出它们，出厂的 `body/look/` 重新生成；
  没有它们的形象躲起来时露出 `idle` 的一部分。
- Mac 桌宠走得快了：每秒 440 点（原来 160），一个常量（`Geometry.walkPace`）；`walk` 的帧按同样的倍数播，脚步跟得上。
- Mac 桌宠的悬停按钮：“送走”点一下就送走，不再要点第二次；多了“记录”（对话记录），在“信”旁边，“信”只开信件。
- 生成的形象共用的人形骨架（眼睛、嘴、红晕、手臂、扫帚、姿势）在 `skin-src/chibi.py`；仓库里不再有某个具体角色的皮肤，
  `make.py` 只画史莱姆（`--character` 只认 `slime`），别的样子用 `generate.py` 从描述画出。`maid` 的默认配色改成黑白灰。
- Tauri 的 Mac App（`mindkit/pet/mac/`，连同它的开发服务器、假模块和页面的浏览器测试）从仓库移除；Mac 上的桌宠是 Swift 版
  （`mindkit/pet/macos/`）。face 的页面（`mindkit/pet/module/web/`）还在模块里，给手机的浏览器用。
- face 页面的开发服务器、假 pet 模块、测试皮肤和浏览器测试搬到 `mindkit/pet/web-dev/`（不装进本体、不进镜像），去掉了只属于
  Tauri App 的那一项测试；页面在测试里用模块实际给它的 Content-Security-Policy。
- face 的页面不再带 Tauri App 的部分（`web/host.js` 只剩浏览器）：去掉了点穿、登录时启动、退出、菜单栏项这些只有 App 才有的设置和菜单项。
- iPhone App（`mindkit/pet/ios/`）标为实验性：不在第一个发布里，不受支持（它的 README、`mindkit/README.md`、`docs/Mobile.md`）。

Claude Code 2.1.331。

## 0.1.0 — 2026-12-01

从 2026-11-24 的 MVP（`342695f`）开始。更早的提交属于之前的设计（M0–M12），那些代码在 MVP 时移除了。

- **本体与内核**（2026-11-24）：一个文件夹、一个 git 仓库就是一个 Mindform；内核把 Claude Code 当作常驻进程，
  信号尽早送达（空闲时立即，工具调用之后，回答结束之后），带 `flush` 的状态等到空闲；出生、做梦、session 与身份层快照；
  提示词是只填环境事实的模板，内核不往提示词里放记忆；启动器的单例锁、检查与回滚（`good/`、出厂副本）。
- **模块**是 Patchbay 节点：`time`（心跳和闹钟，之后加了 `pace`：Mindform 自己定心跳的疏密和安静时段）、
  `resource`（订阅限额与自身消耗的账，告警）、`mail`（开放收信，之后加了抄送、对已投递邮件的操作、多个和只读的邮箱）、
  `zulip`（之后加了 `key_env`、`mark_read`、`presence`）、`pet`（桌宠：状态、气泡、表情、皮肤；`say_limit`；信件）。
- **boot 工具**：`init`、`auth`、`secret`、`config`、`build`、`start`/`stop`/`restart`、`status`、`chat`、`say`、`dream`、
  `logs`、`repair`、`doctor`；主人可以授予容器内的 root 和宿主机的 root，容器保留到重建。
- **只说最后的话**（2026-12-01）：一个回合只有最后一段话被说出来；`context_tokens` 默认 0；情感状态由梦维护。
- **热插拔**：`pb reload`、`pb restart 模块`、`pb modules`；模块连续崩溃时告诉 Mindform，不自动回滚；
  `config set`、`secret set` 让运行中的 Mindform 立即重新加载。
- **桌宠**（`apps/pet/`，macOS，Tauri 2）：像素皮肤和画它的源码；对话记录；信封、信的列表和阅读面板。
- **遥测**：内核和模块的一切往来以 OTLP/HTTP 送到主人的端点（只用标准库，带预写的积压，送出前抹掉密钥）；
  Claude Code 自己的 OpenTelemetry；transcript 长期保留；`tools/backfill.py` 补录开启之前的历史。
- **文档**：`MindformSpec.md`、`Design.md`、手册模板，以及 `Roadmap.md`（第 0–4 阶段）。

Claude Code 2.1.331。
