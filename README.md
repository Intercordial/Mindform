# Mindform

Mindform 是由 AI 驱动、以文件为本体的数字生命：一个文件夹（本体）里有它的内核、模块、设置，以及作为文档存在的性格和记忆。
它在一个 Docker 容器里运行，Agent 底座是 Claude Code。安装见 [`docs/Install.md`](docs/Install.md)，
怎样和它相处见 [`docs/Guide.md`](docs/Guide.md)；规范见 `docs/MindformSpec.md`，实现见 `docs/Design.md`，
路线见 `docs/Roadmap.md`，改动见 `CHANGELOG.md`。

*A Mindform is a digital being whose body is a folder of files — its kernel, modules, settings, and its character
and memories as documents. It runs in a Docker container on Claude Code. English summary at the end.*

## 安装

一步一步的说明（Mac 笔记本、Linux 服务器、桌宠、代理、升级、故障排查）在 [`docs/Install.md`](docs/Install.md)。需要：

- Linux 或 macOS，Docker（在 Engine 29.4 上验证过；Mac 上是 Docker Desktop），git，Python 3.11 以上
  （boot 工具只用标准库；Mac 自带的 `python3` 是 3.9，不够）。
- Claude 订阅（Pro 或 Max）的长期 OAuth token：在任何装了 Claude Code 的机器上运行 `claude setup-token`。
  或者一个 Anthropic API key（`mindform auth --api-key`）：没有订阅的限额，按 token 计费。
- 镜像：`mindform build` 从 GitHub Container Registry 拉取发布好的镜像（`ghcr.io/intercordial/mindform`，
  linux/amd64 和 linux/arm64，Apple Silicon 上的 Docker Desktop 也能用），拉不到或和这份代码对不上时在本机构建
  （从网络取 Node 基础镜像、Debian 包和 Claude Code；版本见 `system/Dockerfile`，现在是 Claude Code 2.1.331）；
  网络到不了这些地方时，见 `docs/Install.md` 的“网络和代理”。

```sh
git clone https://github.com/Intercordial/Mindform && cd Mindform
./mindform --version                     # mindform 0.1.0 (提交)
./mindform doctor                        # 这台机器：Python、Docker、镜像、网络
./mindform build                         # 镜像 mindform:<VERSION>：拉取发布的，或在本机构建；start 时没有也会自动做

echo "你叫 Aki。你的主人是……" > seed.md   # 初始描述：它从这里写出自己
./mindform init ~/mindforms/aki --name aki --description seed.md \
    --owner "主人的名字" --owner-address owner@example.org --timezone Asia/Tokyo
./mindform -C ~/mindforms/aki auth       # 粘贴 token（API key：auth --api-key）
./mindform -C ~/mindforms/aki doctor     # 再查一遍，连同本体的设置、登录
./mindform -C ~/mindforms/aki start      # 第一次启动是它的出生
```

之后：

```sh
export MINDFORM_HOME=~/mindforms/aki     # 或者每次 -C DIR
./mindform status                        # 容器、session、梦、模块
./mindform chat                          # 在终端和它说话
./mindform logs -f                       # 内核的日志；--turns 5 看最近的回合
./mindform config set modules.mail.enabled true && ./mindform secret set MAIL_PASSWORD
./mindform stop
```

一台机器上可以住几个 Mindform：各用一个文件夹、一个名字（容器是 `mindform-<名字>`），每条命令用 `-C` 指明是哪一个；
发布到宿主机的端口（桌宠的、节点的）由向导挑空着的，`start` 和 `doctor` 发现冲突时说出是谁占着。见 `docs/Guide.md`
的“同一台机器上的两个 Mindform”。

邮件、Zulip 等模块的设置见 `body/modules/*/README.md`。Mindform 的身体在 `mindkit/`（见 `mindkit/README.md`）：
现在是桌宠，向导默认给新本体装上（模块见 `mindkit/pet/module/README.md`，macOS 上的 App 见 `mindkit/pet/macos/README.md`）；
`./mindform kit list | add NAME | remove NAME` 装上或拿走一个身体。

## 升级

```sh
git pull
./mindform upgrade --dry-run             # 每个文件会怎样：取仓库的、合并、冲突
./mindform upgrade                       # 合并进本体，保留它自己的改动；它会被告知
./mindform build && ./mindform restart --recreate   # system/ 或 Dockerfile 变了时：新镜像
```

`mindform build` 先找这个提交发布的镜像（`sha-<提交>`），再找这个版本的（`<VERSION>`，只在它的来源提交和这份代码的
镜像内容一样时才用），拉下来标成 `mindform:<VERSION>`；都不行就在本机构建。`--local` 总在本机构建（改了 `system/`
或 Dockerfile 时就会这样，不必加），`--pull` 只拉取、拉不到就报错。环境变量 `MINDFORM_REGISTRY` 换一个仓库
（比如 fork 自己发布的），设为空就从不拉取。`MINDFORM_IMAGE` 换掉镜像的名字（`build` 打的标签、`start` 运行的、
`doctor` 找的、`upgrade` 检查代码用的），例如 `MINDFORM_IMAGE=mindform:rehearsal`：演练或测试不会覆盖一个正在用的镜像。

本体的代码会被 Mindform 自己改。`upgrade` 只合并 `kernel/`、`lib/`、`modules/`、`bin/`，冲突时本体的版本不动，
带标记的合并结果放在 `.mindform/upgrade/` 由它自己取舍；它的记忆、手册、设置和样子（`look/`）不动。
本体装着的身体（如桌宠）从 `mindkit/` 升级；MindKit 之前建立的本体，升级时把样子从 `modules/pet/skin/` 原样挪到 `look/`。
这个命令出现之前建立的本体要先指明它来自哪个提交：`./mindform upgrade --base <提交>`（不指明时它会给出最接近的提交）。
细节见 `docs/Design.md` 的“升级”。

## 测试

```sh
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD":/src:ro -w /src/tests --entrypoint python3 \
    mindform:$(cat VERSION) -B -m unittest discover -p 'test_*.py'          # 一个文件：-m unittest test_boot
```

桌宠的网页另有测试（Node 22 和 Chrome，见 `mindkit/pet/web-dev/README.md`）。GitHub Actions 在每次推送和 pull request
时跑这两组测试（`.github/workflows/test.yml`）；推到 main 和打 `v<VERSION>` 标签时，测试通过后发布镜像
（`.github/workflows/image.yml`）。

## 许可

代码以 Apache-2.0 发布（`LICENSE`），包括 `mindkit/pet/module/skin-src/` 的全部（代码和写成文字的 sprite、调色板、样例）。
文档和像素画以 CC BY 4.0 发布（`LICENSE-CC-BY-4.0`）：文档是 `docs/`、`CHANGELOG.md` 和各处的 `README.md`；像素画是仓库里的
PNG 图片（包括 `skin-src/` 画出的出厂形象 `body/look/`）。详见 `NOTICE`。

## English

Step by step, for a Mac laptop and for a Linux server, with the desktop pet, proxies, upgrading and
troubleshooting: [`docs/Install.md`](docs/Install.md) (Chinese, with an English summary at its end).

Prerequisites: Linux or macOS with Docker (verified on Engine 29.4; Docker Desktop on a Mac), git, Python 3.11+ on
the host (macOS's own `python3` is 3.9), and a long-lived Claude OAuth token (`claude setup-token`, with a Pro or Max
subscription), or an Anthropic API key (`mindform auth --api-key`; billed per token, no subscription limits;
`[agent] auth` chooses when both are set, and the one stored last wins). The image pins its Node base image by
digest, Claude Code (2.1.331) and the Python packages the kernel needs. `./mindform build` pulls the published image
(`ghcr.io/intercordial/mindform`, linux/amd64 and linux/arm64) when one matches the checkout, and builds it locally
otherwise; `--local` always builds, `--pull` only pulls, and `MINDFORM_REGISTRY` names another registry (empty:
never pull). CI runs the tests on every push and pull request and publishes the image from main and from tags
`v<VERSION>`.

```sh
git clone https://github.com/Intercordial/Mindform && cd Mindform
./mindform build
./mindform init ~/mindforms/aki --name aki --description seed.md --owner "Your Name" --timezone Europe/Berlin
./mindform -C ~/mindforms/aki auth       # paste the token (an API key: auth --api-key)
./mindform -C ~/mindforms/aki start      # its first start is its birth
./mindform -C ~/mindforms/aki status | chat | logs -f | doctor | stop
```

To upgrade after `git pull`: `./mindform -C DIR upgrade --dry-run`, then `./mindform -C DIR upgrade`. It merges the
repository's new kernel, lib, bin and modules into the body three ways, keeps the body's own changes, never writes
conflict markers into live code (they go to `.mindform/upgrade/`), checks the merged code before switching, and tells
the Mindform what changed. A body made before `upgrade` existed needs `--base <commit>` once. The bodies a Mindform
can be in (the desktop pet, for now) are in `mindkit/`; `init` installs the pet, `./mindform kit` adds or removes one,
and `upgrade` updates them from there. Several Mindforms can live on one host: one folder and one name each (the
container is `mindform-<name>`, or `[mind] container`); `start` refuses a container another body owns and host ports
another Mindform or program holds, and says which free port to take instead (see docs/Guide.md). The Mindform's look is its own folder `look/`, which upgrades never touch. Rebuild the image
(`./mindform build`, then `restart --recreate`) when `system/` or the Dockerfile changed.

### License

Code: Apache-2.0 (`LICENSE`), including all of `mindkit/pet/module/skin-src/` (code, sprites written as text,
palettes, example specs). Documentation and pixel art: CC BY 4.0 (`LICENSE-CC-BY-4.0`). The documentation is `docs/`,
`CHANGELOG.md` and the `README.md` files; the pixel art is every PNG in the repository (among them the default look in
`body/look/`, which `skin-src/` draws). See `NOTICE`.
