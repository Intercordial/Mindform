# 安装 Mindform

从零开始，把一个 Mindform 装在你的 Mac（笔记本）或一台 Linux 服务器上，并让桌宠出现在 Mac 的桌面上。
装好以后怎样和它相处，见 [Guide.md](Guide.md)。英文的简短版本在最后。

## 先知道三件事

- **启动工具 `mindform`** 是仓库根目录下的一个 Python 脚本，在你的机器上运行（不在容器里）。
  它建立本体、构建镜像、启动容器、改设置、升级。
- **本体**是一个文件夹（例如 `~/minds/aki`）：它的代码、设置、记忆都在里面，是一个 git 仓库。
  它在一个 Docker 容器（`mindform-<名字>`）里运行，本体挂在容器的 `/mind`。容器可以重建，本体才是它。
- **桌宠**是 Mac 上的一个 App，你在 Mac 上自己构建。它通过一个 WebSocket 地址连到本体所在的机器：
  本体在这台 Mac 上时连 `ws://127.0.0.1:8716/`，在服务器上时见下面的“桌宠”。

## 准备

| | Mac（笔记本） | Linux 服务器 |
|---|---|---|
| 系统 | macOS 14 以上（桌宠需要），Apple 芯片或 Intel | 能跑 Docker 的发行版；在 Ubuntu 24.04 上运行过 |
| Docker | Docker Desktop，开着 | Docker Engine（在 29.4 上验证过），你的用户在 `docker` 组里 |
| git | Command Line Tools 自带（`xcode-select --install`） | 2.28 以上（`git init -b`） |
| Python | **3.11 以上**。Mac 自带的 `python3` 是 3.9，不够：`brew install python` | **3.11 以上**。Debian 12、Ubuntu 24.04 自带；Ubuntu 22.04 是 3.10，要另装 `python3.11` |
| 网络 | 拉取镜像时要能到 ghcr.io（拉不到时在本机构建，要能到 Docker Hub、Debian 的源、npm）；运行时要能到 Claude 的 API | 同左 |
| 订阅 | Claude Pro 或 Max（或者一个 Anthropic API key，见下） | 同左 |

检查：取得仓库（下面第 1 步的 `git clone`）以后，在仓库里运行

```sh
./mindform doctor       # 还没有本体时，它检查这台机器：Python、git、Docker、镜像、网络
```

每一项是 `ok`、`WARN`（可以继续，但要知道）或 `FAIL`（先解决）。它会说：

- Python 不够新时：要 3.11 以上，以及怎样装（不再是一个 `tomllib` 的报错）。装好以后用新的那个 Python 显式运行它，
  例如 `python3.12 ./mindform …`（下文的 `./mindform` 都可以这样替换）。
- Docker 没装、没在运行、或你没有权限用它时：是哪一种，怎么办。
- 镜像还没有（`WARN`，`build` 或第一次 `start` 会取得它），以及 ghcr.io 到不到得了：到不了时 `build` 在本机构建。
- 这台机器到不到得了 Claude 的 API（`WARN`：容器里的代理设置可能不同，见“网络和代理”）。

Linux 上把自己加进 `docker` 组：`sudo usermod -aG docker $USER`，然后重新登录。不要用 root 操作 Mindform
（见 Guide 的“踩过的坑”）。Ubuntu 上用 Docker 官方的 apt 源安装，不要用 snap 版：snap 版的 Docker 只能挂载
家目录里的文件夹。

## Claude Code 的 token

Mindform 用 Claude Code 思考，用你订阅的额度。它需要一个长期的 OAuth token：

- 在任何装了 Claude Code 的机器上（比如你的 Mac）运行 `claude setup-token`，在浏览器里登录你的 Claude 账号，
  它会打印一个长期 token。
- 没有装 Claude Code 的话，构建镜像以后用镜像里的：

  ```sh
  docker run --rm -it --entrypoint claude mindform:$(cat VERSION) setup-token
  ```

token 在建立本体时粘贴进向导，或者以后用 `./mindform -C 本体 auth` 粘贴（不显示）。它存在本体的
`.mindform/secrets.env` 里（只有你的用户能读），不进 git。换 token：`auth`，然后 `restart`。

粘贴时工具看一眼它的样子（`sk-ant-oat01-…`，一百个字符左右，中间没有空格）：不像时警告，但照样存入。
`./mindform -C 本体 auth --check` 再问一次 Claude 的 API 收不收它（列出模型的请求，不花钱、不占额度）：被拒绝时不存；
问不到（断网、代理）时照样存入并说明。不加 `--check` 时，填错的 token 要到启动后才看得出来（`mindform status` 显示 `TROUBLE … (auth)`）。
这种 token 读不到订阅的用量页面，Mindform 只能从自己的回合里知道自己用了多少。

没有订阅，或者不想让它和你共用额度时，也可以用一个 Anthropic 的 API key（`sk-ant-api…`，在 Anthropic 的控制台里建）：
向导里直接粘贴它（工具按前缀认出来），或者以后 `./mindform -C 本体 auth --api-key`。它没有订阅的限额，每个 token 都付钱；
Mindform 知道这一点，记账时的 `cost_usd` 就是真的花费。两个都设了时，最后存入的那个是它用的（`[agent] auth`），
`mindform status` 的 `login` 一行和 `mindform doctor` 说它用的是哪一个。

## 改用 Codex

Mindform 也可以用 OpenAI 的 Codex 思考（`[agent] substrate = "codex"`），跑在 ChatGPT 订阅或 OpenAI 的 API key 上。镜像里带着
Codex（版本见 `system/Dockerfile`）。向导不问这个：建本体时登录那一步直接回车跳过，建好以后（先 `./mindform build`）：

```sh
./mindform -C 本体 auth --chatgpt          # ChatGPT 订阅：它给一个网址和一个码，在任何机器的浏览器里输入
./mindform -C 本体 auth --openai-api-key   # 或者：粘贴 OpenAI 的 API key（不显示），每个 token 都付钱
```

两个命令都会把 `[agent] substrate` 设成 `codex`；`mindform doctor` 和 `mindform status` 的 `login` 一行说它用的是哪一个。
订阅的登录存在本体的 `.mindform/codex/auth.json` 里（只有你的用户能读，不进 git），Codex 自己续期；失效了再登录一次。
已经在运行的 Mindform 改用 Codex：同样的命令，然后 `./mindform -C 本体 restart`（镜像是加入 Codex 之前的，先 `upgrade`）。
换回 Claude Code：`./mindform -C 本体 auth`。

和 Claude Code 相比，现在还没有的：帮手（子代理）不进记录，本体的 skills（`.claude/skills/`）Codex 不读，Codex 自己的遥测不导出，
费用不报（`cost_usd` 总是 0，只有 token）。细节见 `docs/Design.md` 的“Codex 底层”。运行时要能到 OpenAI 的 API
（`api.openai.com`；订阅还要 `chatgpt.com`），代理的设置同“网络和代理”。

## 在 Mac 上

### 1. 取得仓库，构建镜像

```sh
git clone https://github.com/Intercordial/Mindform ~/mindform
cd ~/mindform
./mindform --version                   # mindform 0.1.0 (提交)
./mindform build                       # 镜像 mindform:<VERSION>-<哈希>，约 800 MB：拉取发布好的，拉不到时在本机构建（几分钟）
```

镜像的名字跟着放进镜像的东西走（`system/` 里的几个文件、`body/` 的代码、`mindkit/*/module/`、`VERSION`）：同样的
文件，在哪份克隆里都是同一个名字；已经有了，`build` 就什么都不做。`build` 先从 `ghcr.io/intercordial/mindform`
拉取和这份代码相符的镜像（Apple 芯片和 Intel 都有），拉不到或对不上时在本机构建；`--local` 总在本机构建，
`--pull` 只拉取。在中国大陆的网络上，拉取和构建常常卡住（ghcr.io、基础镜像、`apt-get`、`npm install`）：
先看下面的“网络和代理”。

想以后直接打 `mindform`：

```sh
mkdir -p ~/.local/bin && ln -s ~/mindform/mindform ~/.local/bin/mindform
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc      # Mac 的 zsh 默认不带 ~/.local/bin
```

（`python3` 不是 3.11 以上时，链接不够，用 `alias mindform="python3.12 $HOME/mindform/mindform"`。）
下文写 `mindform` 的地方，没有做这一步就写 `./mindform`。

### 2. 建立本体

```sh
mindform init ~/minds/aki
```

向导问五件事（token、它是谁、你、在哪里说话、遥测），每一项的含义见 [Guide.md](Guide.md) 的“建立”。在 Mac 上：

- **时区**：向导从这台 Mac 的设置里读出时区作为默认值（例如 `Asia/Shanghai`），读不出来时请你填写。
- **桌宠**：回答 `Y`，地址用默认的 `127.0.0.1:8716`（桌宠和 Docker 在同一台 Mac 上）。
- Zulip、邮件都可以先不要，以后再加（`config set`，见 Guide）。
- 你给了“它长什么样”的描述时，向导当场在本机画出它的样子（不联网，几秒钟）。给一张图时，PNG 直接用；JPEG、GIF、WebP
  先转成 PNG（Mac 上用系统自带的 `sips`；别处用 Pillow 或 ImageMagick，都没有时向导请你先转成 PNG）。

最后它打印下一步要做的事。目录必须是新的或空的。

### 3. 启动

```sh
export MINDFORM_HOME=~/minds/aki       # 或者每条命令都写 -C ~/minds/aki
mindform doctor                        # 每一项都应当是 ok
mindform start                         # 第一次启动是它的出生，要几分钟，期间不回话
mindform status                        # birth → idle
mindform chat                          # 在终端里和它说话（Ctrl-D 离开）
```

### 4. Mac 上要知道的

- 容器以 `--restart unless-stopped` 运行：Docker Desktop 一启动，它就回来。想开机后它自己醒，在 Docker Desktop
  的 Settings › General 打开“登录时启动 Docker Desktop”。
- Mac 合盖睡眠时它也停下，醒来接着过；这段时间的心跳不补。想让它整夜醒着，就插电、开着盖。
- 本体放在家目录下（`~/minds/…`）。Docker Desktop 默认共享 `/Users`；放在别处时要在 Settings › Resources ›
  File sharing 里加上。
- `mindform restart --host` 给的是“宿主机的 root”：在 Docker Desktop 上，那是 Docker 的 Linux 虚拟机，不是你的 Mac。

## 在 Linux 服务器上

步骤和 Mac 一样，用一个普通用户（在 `docker` 组里）做：

```sh
git clone https://github.com/Intercordial/Mindform ~/mindform && cd ~/mindform
./mindform build
./mindform init ~/minds/aki            # 桌宠：先用默认的 127.0.0.1:8716，见下面的“桌宠”
export MINDFORM_HOME=~/minds/aki
./mindform doctor && ./mindform start
```

- 没有终端（脚本、自动部署）时，用答案文件：`./mindform init ~/minds/aki --answers aki.toml`，格式见 Guide。
  token 用 `[auth] token_file = "…"` 给出，用完删掉那个文件。
- 服务器重启以后：Docker 服务开机自启（`sudo systemctl enable docker`）时，容器会自己回来。
- 不要把端口发布在公网地址上（`0.0.0.0:…`）：Docker 发布的端口绕过 `ufw` 之类的防火墙规则，
  桌宠的连接是不加密的 `ws://`，key 在地址里。
- 服务器的时区不影响它：它按向导里你的时区过日子。

## 桌宠（Mac）

### 构建和安装

需要 Command Line Tools 里的 Swift 6（`swift --version`；`Package.swift` 要 swift-tools-version 6.0）。
旧的 Command Line Tools 先在“软件更新”里更新。不需要 Xcode，不需要开发者账号。

```sh
cd ~/mindform/mindkit/pet/macos
scripts/bundle.sh --install            # 构建，ad hoc 签名，拷到 /Applications/Mindform Pet (Swift).app
open "/Applications/Mindform Pet (Swift).app"
```

- 它没有 Developer ID 签名，也没有公证：在哪台 Mac 上构建，就在哪台 Mac 上用。不要把构建出的 App 拷给别人。
- 每构建一次就是一个新签名：允许它看屏幕、看摄像头（默认都关）的授权，重新构建后 macOS 会再问一次；
  旧的条目留在 系统设置 › 隐私与安全性 里，可以删掉。
- 登录时启动：先装进 `/Applications` 再打开这个开关；macOS 可能要你在 系统设置 › 通用 › 登录项 里同意。
- 细节见 `mindkit/pet/macos/README.md`。

### 连上它

第一次打开时设置窗口自己弹出来。填：

- **地址**：
  - 本体在这台 Mac 上：`ws://127.0.0.1:8716/`。
  - 本体在服务器上，用 SSH 隧道（服务器上的设置不用改）：在 Mac 上开着
    `ssh -N -L 8716:127.0.0.1:8716 alice@server.example.org`，地址仍填 `ws://127.0.0.1:8716/`。隧道断了，
    桌宠就连不上；它会自己一直重连。
  - 本体在服务器上，用私有网络（例如 Tailscale）：在服务器上把端口发布到那个私有地址，再重建容器：

    ```sh
    mindform config set modules.pet.publish 100.64.0.5:8716     # 服务器在私有网络里的地址
    mindform restart --recreate        # 端口在建容器时定下；--recreate 丢掉容器里（不是本体里）改过的东西
    ```

    地址填 `ws://100.64.0.5:8716/`。
- **密钥**：在本体所在的机器上运行 `sed -n 's/^PET_KEY=//p' ~/minds/aki/.mindform/secrets.env`。
- **位置**：空着就是这台 Mac 的名字。

Mac 上开着 Clash 之类的系统代理时：`127.0.0.1` 通常本来就在代理的“绕过”列表里；私有网络 Tailscale 的地址
（`100.64.0.0/10`、`*.ts.net`）桌宠自己直连，不经过系统代理（和 iPhone App 一样）。别的地址不在“绕过”列表里时
要加进去，不然连接会被送进代理，连不上。

### 手机

手机的浏览器也可以是一处位置：打开 `http://<地址>:8716/?key=<PET_KEY>&place=phone`。手机要能到这个地址，
最好放在一个带 TLS 的反向代理后面（key 在地址里），见 `mindkit/pet/module/README.md`。

要让别人（一个团队）也来看它，不要把 `PET_KEY` 发出去：经公网发布（`publish` 只在 `127.0.0.1`，前面放 nginx 终止 TLS，
`public_url` 和 `trusted_proxies` 设好；README 的 “Behind a reverse proxy, on the public internet” 有 nginx 的例子），
然后由 Mindform 自己发邀请（要启用 Gate：`mindform identity init`，邀请由 Gate 用它的密钥签，`pb emit gate card …`）：
每个人打开链接、填个名字，得到一把自己的钥匙，是它的客人（README 的 “Guests”）。
`mindkit/pet/ios/` 的 iPhone App 是实验性的，不在第一个发布里。

## 网络和代理

`mindform build` 先从 ghcr.io 拉取发布好的镜像；在本机构建时从 Docker Hub 拉 Node 基础镜像，从 Debian 的源装包，
从 npm 装 Claude Code；运行时 Claude Code 要连 Claude 的 API。在连不上这些地方的网络上（例如中国大陆），需要代理。启动工具不传任何代理设置，
用的是 Docker 自己的机制：

- **Clash 的 TUN 模式（增强模式）**：Mac 上最省事。Docker Desktop 虚拟机的流量也走它，不用另外设置。
- **Docker 客户端的代理设置**：写进 `~/.docker/config.json`，Docker 会把它作为环境变量带进构建
  （`apt-get`、`npm install`）和之后建立的容器（Claude Code 照它走）：

  ```json
  {
    "proxies": {
      "default": {
        "httpProxy": "http://host.docker.internal:7890",
        "httpsProxy": "http://host.docker.internal:7890",
        "noProxy": "localhost,127.0.0.1"
      }
    }
  }
  ```

  在 Mac 的 Docker Desktop 里，`host.docker.internal` 是你的 Mac（7890 换成你的代理端口；连不上时打开 Clash 的
  “允许局域网连接”）。在 Linux 服务器上，写一个容器能到的代理地址（不是 `127.0.0.1`，那是容器自己）。
  已经存在的容器不会换上新的环境变量：改了以后 `mindform restart --recreate`。
- **拉取镜像本身**（ghcr.io 上的发布镜像，`FROM node:…`）由 Docker 守护进程做：Docker Desktop 在 Settings › Resources › Proxies
  里设代理（默认跟随系统代理）；Linux 上要给 `dockerd` 设代理（systemd 的 drop-in）或配一个 registry mirror。

这些是 Docker 的功能，不是 Mindform 的：在这次安装演练里没有在 Mac 上实际走通，遇到问题请告诉我们。

## 升级

```sh
cd ~/mindform && git pull
mindform upgrade --dry-run             # 每个文件会怎样：取仓库的、合并、冲突；镜像换不换
mindform upgrade                       # 合并进本体，保留它自己的改动，换到这份代码的镜像；它会被告知
mindform upgrade --restart             # 同上；kernel/ 或 lib/ 变了时内核也重启，镜像换了时用新镜像建一个新容器
```

- 每个本体记着自己用的镜像（`.mindform/image.json`：名字、ID、从什么时候起）。它的容器按 ID 建，所以别处的
  `build` 不会改变它：`start`、`restart --recreate` 用的都是这个本体自己的镜像。第一次启动时它用这份代码的镜像；
  以前的本体在启动工具第一次碰到它时，记下它的容器正在用的那个，什么都不改。
- 只有 `upgrade` 让本体换到这份代码的镜像（`mindform:<VERSION>-<哈希>`）：没有就先取得（和 `build` 一样拉取或构建），
  在新镜像里跑启动器的检查，过了才记下新镜像，代码也才放进去；不过就什么都不换。`--dry-run` 说镜像会怎样换。
  不带 `--restart` 时，容器还是原来那个、用的还是原来的镜像，`mindform restart --recreate` 时才用新的
  （`doctor` 和 `status` 会提醒）。
- 本体记着的镜像不在了（被删了）时，`start --recreate` 不建容器，而是说怎么办：`mindform upgrade`。
- 同一台机器上的几个 Mindform 各用各的镜像，互不影响。`mindform images` 列出机器上 Mindform 的镜像和谁在用；
  `mindform images --prune` 删掉没有本体记着、没有容器在用的 `mindform:<VERSION>-<哈希>`（这份代码自己的不删）。
  从前的 `mindform:0.1.0` 不会被它删：没有容器用它以后，`docker image rm mindform:0.1.0`。
- 换一个名字（演练、测试）：`MINDFORM_IMAGE=mindform:rehearsal mindform build`。它代替这份代码的镜像名：
  `build` 每次都重新做它，新本体第一次启动用它，`upgrade` 换到它。本体记下以后，别的命令不必再带这个变量。
- `restart` 不带 `--recreate` 时，容器还是原来那个，用的还是原来的镜像。
- 桌宠：`mindkit/pet/macos/` 或 `mindkit/pet/core/` 变了时，在 Mac 上再 `scripts/bundle.sh --install`
  （macOS 会再问一次屏幕和摄像头的授权）。
- 合并的规则、冲突的处理见 README 的“升级”和 `docs/Design.md`。

## 备份、移除

- 本体是一个 git 仓库：它的记忆每次做梦都提交一次。`.mindform/`（运行时状态、日志、对话原文、**密钥**）和
  `workspace/` 不进 git。完整的备份是在 `mindform stop` 之后拷贝整个本体文件夹；它含着密钥，放在安全的地方。
- 移除：

  ```sh
  mindform stop
  docker rm mindform-aki                 # 容器（本体不动）
  mindform images --prune                # 没有别的 Mindform 用的镜像
  ```

  本体文件夹就是它自己：删不删由你。Mac 上的桌宠：删掉 `/Applications/Mindform Pet (Swift).app`、
  `~/Library/Application Support/Mindform Pet (Swift)/`，`defaults delete org.intercordial.mindform.pet.swift`。

## 故障排查

先跑 `mindform doctor`，再看 `mindform status` 和 `mindform logs --turns 5`。

| 你看到的 | 原因 | 怎么办 |
|---|---|---|
| `this tool needs Python 3.11 or newer` | Python 低于 3.11 | 照它说的装新的 Python，用它运行 `mindform`（见“准备”） |
| ``Docker is not installed, or `docker` is not on your PATH`` | 没装 Docker，或不在 `PATH` 里 | 装 Docker；Mac 上打开一次 Docker Desktop |
| `Docker is not running` | Docker Desktop 没开，或 Linux 上 `dockerd` 没在运行 | Mac 上打开 Docker Desktop，等它说在运行；Linux 上 `sudo systemctl start docker` |
| `you may not use Docker` | Linux 上你不在 `docker` 组里 | `sudo usermod -aG docker $USER`，重新登录 |
| `… is not the body of a Mindform (no mindform.toml); use -C DIR` | 命令找不到本体 | 加 `-C ~/minds/aki`，或 `export MINDFORM_HOME=~/minds/aki`（`doctor` 不需要本体：没有时只查这台机器） |
| `… exists and is not empty` | `init` 只往新的或空的目录里建 | 换一个目录 |
| `building mindform:… failed` | 还没有镜像，拉不到，在本机构建也失败了 | 看上面构建输出里的错误：多半是网络（见“网络和代理”）；`mindform doctor` 说 ghcr.io 到不到得了 |
| `… runs the image …, which is no longer on this host` | 本体记着的镜像被删了 | `mindform upgrade`：取得这份代码的镜像，检查过后换过去；再 `mindform start --recreate` |
| 构建卡在 `FROM node…`、`apt-get`、`npm install` | 连不上 Docker Hub、Debian 的源或 npm | 见“网络和代理” |
| `nothing for the agent to log in with` | 没有 token，也没有 API key | `mindform auth`（或 `mindform auth --api-key`） |
| `… cannot publish its ports on this host: modules.pet.publish = …: … publishes it` | 端口被别的程序或别的 Mindform 占了 | 照它给出的命令换一个空着的端口（`mindform config set modules.pet.publish 127.0.0.1:8717`），再 `mindform start --recreate`；桌宠的地址跟着改 |
| `the container mindform-aki belongs to another Mindform` | 另一个本体用着同一个名字（比如复制出来的本体） | 见 [Guide.md](Guide.md) 的“同一台机器上的两个 Mindform”：`mindform config set mind.container mindform-aki-2` |
| `status` 一直是 `birth` | 出生要几分钟 | 等；`mindform logs -f` 看它在做什么 |
| `status` 显示 `TROUBLE … (auth)` | token 错了或失效了 | `mindform auth --check`，`mindform restart` |
| `Warning: the OAuth token looks odd` | 粘贴的不像一个 token（不全、多了空格、粘成了别的） | 再粘贴一次；不确定时加 `--check` |
| `status` 显示 `TROUBLE … (network)` | 容器里连不上 Claude 的 API | 见“网络和代理”；改了代理设置要 `restart --recreate` |
| 桌宠一直连不上 | 地址、key 不对；端口没发布；隧道没开；系统代理截走了连接 | 核对地址和 key；`docker port mindform-aki` 看发布了什么；见“连上它”里关于代理的一段 |
| `unknown timezone` / 每个时区都不认 | 机器上没有时区数据 | Linux 上装 `tzdata` |

## 已知的限制

- 构建不接受额外的 `--build-arg`（比如换一个基础镜像的源）。拉取的来源可以换（`MINDFORM_REGISTRY`），设为空就只在
  本机构建；镜像的名字可以换（`MINDFORM_IMAGE`）。
- `mindform images` 找得到的本体，是机器上 Mindform 容器的本体，加上 `-C`（或当前目录）的那个。一个从没启动过的本体
  不记镜像；一个记着镜像、容器却被手动删掉的本体，`images` 找不到它：`--prune` 可能删掉它记着的镜像，之后
  `start` 会说镜像不在了，`mindform upgrade` 再换上这份代码的。
- 没有 git 时，拉取的 `<VERSION>` 镜像没法核对是不是这份代码做的（和以前一样），它照样被标成这份代码的名字。
- 在 Mac 的 Docker Desktop 上还没有跑过一个完整的 Mindform。启动工具判断内核是否在运行时，在容器里试启动器的文件锁
  （`.mindform/lock`），因为锁是在 Docker 的虚拟机里加的，Mac 这边看不见；这在 Linux 上测过，在真的 Mac 上还没有。
  如果 `mindform status` 在它运行时显示 `kernel     not running`，那么 `config set`、`secret set`、`kit` 的改动不会立刻生效，
  `mindform go` 会说它没在运行：这时用 `mindform restart`，并告诉我们。内核的控制套接字（`.mindform/kernel.sock`）
  也在共享进虚拟机的本体里，容器里用它，Mac 上没有验证过。
- Mac 的桌宠对 Tailscale 地址直连、不走系统代理，这一处改动和 iPhone App 用的是同一段已经编译过的代码，但 Mac App 本身
  还没有在改动后重新构建验证过。
- 向导在 Mac 上读时区、把 JPEG 等图转成 PNG（`sips`）的做法，在 Linux 上用假的 Mac 文件布局测过，没有在真的 Mac 上跑过。

## English

A short version of the above.

**Prerequisites.** Docker (Docker Desktop on a Mac; Docker Engine on Linux, with your user in the `docker` group),
git, **Python 3.11+** (macOS's own `python3` is 3.9: `brew install python`; Ubuntu 22.04 has 3.10), a Claude Pro or
Max subscription (or an Anthropic API key), and a network that reaches ghcr.io (or, to build the image locally,
Docker Hub, Debian's mirrors and npm) and Claude's API.

**Check first.** `./mindform doctor` works before there is a body: it checks Python (3.11+; an older one is told
which it needs and how to get it), git, Docker (missing, not running, or not yours to use: each said plainly), the
image, and whether ghcr.io and Claude's API can be reached.

**The token.** `claude setup-token` on any machine with Claude Code, or, after the build,
`docker run --rm -it --entrypoint claude mindform:$(cat VERSION) setup-token`. Paste it into the wizard or
`mindform auth`. Its shape is looked at (a warning, never a refusal); `mindform auth --check` also asks Claude's API
whether it takes it, and stores nothing when it is refused. Unchecked, a wrong one shows as `TROUBLE … (auth)` in
`mindform status`.
An Anthropic API key (`sk-ant-api…`) works instead: paste it into the wizard or `mindform auth --api-key`; it is
billed per token and has no subscription limits. When both are set, the one stored last is used (`[agent] auth`).

**Codex instead.** After `mindform init` (skip the token) and `mindform build`: `mindform auth --chatgpt` logs OpenAI's
Codex in to a ChatGPT subscription with a device code (kept in the body, `.mindform/codex/auth.json`), or
`mindform auth --openai-api-key` stores an OpenAI API key; either sets `[agent] substrate = "codex"`. Not there yet
on Codex: a record of its helpers, the body's skills, its own telemetry, and costs (tokens only).

**Install (Mac or Linux).**

```sh
git clone https://github.com/Intercordial/Mindform ~/mindform && cd ~/mindform
./mindform build                       # image mindform:<VERSION>-<hash>, about 800 MB: pulled from ghcr.io, else built
./mindform doctor                      # this machine: Python, Docker, the image, the network
./mindform init ~/minds/aki            # the wizard
export MINDFORM_HOME=~/minds/aki
./mindform doctor && ./mindform start  # the first start is its birth: a few minutes
./mindform chat
```

On a Mac, have Docker Desktop start at login, so that the container (`--restart unless-stopped`) comes back.
On a server, do not publish ports on a public address: Docker's published ports bypass `ufw`, and the pet's
connection is plain `ws://` with the key in the address.

**The desktop pet.** Needs macOS 14 and Swift 6 from the Command Line Tools; no Xcode, no developer account.
`cd mindkit/pet/macos && scripts/bundle.sh --install`, then open `/Applications/Mindform Pet (Swift).app`. It is
signed ad hoc: use it on the Mac that built it; each rebuild makes macOS ask again for the screen and the camera.
Address `ws://127.0.0.1:8716/` when the Mindform runs on this Mac; for a server, an SSH tunnel
(`ssh -N -L 8716:127.0.0.1:8716 alice@server.example.org`, same address) or a private network address published
with `config set modules.pet.publish ADDRESS:8716` and `restart --recreate`. The key:
`sed -n 's/^PET_KEY=//p' ~/minds/aki/.mindform/secrets.env`. With Clash or another system proxy, the pet reaches
Tailscale addresses (100.64.0.0/10, `*.ts.net`) directly; put any other private address in the proxy's bypass list.

**Proxies.** The boot tool passes none; use Docker's: Clash's TUN mode on a Mac, or `proxies` in
`~/.docker/config.json` (on Docker Desktop, `http://host.docker.internal:7890`), which Docker passes to builds and
to new containers (`restart --recreate` after changing it). Pulling the base image is the daemon's: Docker Desktop's
proxy settings, or `dockerd`'s on Linux. Not walked through on a Mac in this rehearsal.

**Upgrade.** `git pull`, `mindform upgrade --dry-run`, `mindform upgrade` (`--restart` to restart the kernel, and
make the container anew when the image changed); when `mindkit/pet/macos/` or `mindkit/pet/core/` changed, rebuild
the pet. The image is named for what goes into it (`mindform:<VERSION>-<hash>`), and each body records the one it
runs (`.mindform/image.json`) and keeps it, whatever is built elsewhere on the host, until `upgrade` moves it to
this checkout's, after the launcher's check passes in it. `mindform images` lists the images and who uses them;
`--prune` removes those named for their contents that nothing uses. `MINDFORM_IMAGE=mindform:other` names another
image, for a rehearsal.

**Remove.** `mindform stop`, `docker rm mindform-aki`, `mindform images --prune`. The body folder is the
Mindform itself; back it up (it holds its secrets in `.mindform/`) or delete it as you choose.

**Known limits.** The build takes no build arguments. A whole Mindform has not yet run on Docker Desktop: whether
it runs is now told by trying the launcher's lock inside the container (a lock taken in Docker's VM is not seen from
the Mac), tested on Linux only; if `status` says `kernel     not running` while it runs, use `mindform restart` after
a change, and tell us. The Mac pet's direct connection to tailnet addresses, the wizard's timezone on macOS and its
conversion of pictures with `sips` have not been tried on a real Mac.
