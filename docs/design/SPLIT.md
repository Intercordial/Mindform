# 拆分设计：从一个仓库到 Intercordial 组织

用户 2026-10-28 的决定：新组织叫 Intercordial（心际穿越），仓库已转到 `Intercordial/Mindform`（私有）；先做第一步，
在这个仓库里把边界变硬。依据是 2026-10-28 的调研（本文第 0 节）。第二步（真正搬成独立仓库）按第 8 节的触发条件再做。

## 0. 调研结论（2026-10-28）

- 四分法（模块系统、心智体实现、息壤、息壤的实例）就是 SPEC-SEED 里的依赖链：模块系统是根基
  （`Module.md`），息壤是一个外部模块类型和实例（`Module.md`、`Xirang.md` §8）。
- 拆之前的代码：约 40 条 import 反方向越界，归结为第 3 节的几处；116 个非合并提交中 39% 同时改了两个以上部分，
  模块系统的 30 个提交里 26 个也改了心智体代码，息壤最独立（12 个提交）。所以先在一个仓库里硬化边界，
  等接口稳定或出现外部使用者再搬仓库。

## 1. 包和依赖方向

| 包 | 目录 | 发行名 / 导入名 | 内容 | 可以依赖 |
|---|---|---|---|---|
| kit（模块系统） | `packages/kit` | `mindform-kit` / `mindform.*` | 反应式核心、时钟、感知、模块与签名、组合、目录、模块包（加载、签名分发、进程外宿主）、JSON schema 检查、密钥能力（`keys`）、规范 JSON 与域分离签名（`canon`）、日志脱敏（`redact`） | — |
| mind（心智体参考实现） | `packages/mind` | `mindform-mind` / `mindform.*` | 组织器、harness、编码、心智体与内核、定义（R2）、LLM 后端、预算、日志、配置、本体、身份与消息、心智体自带的模块（time、user、self、design、identity、social、computer、board、library、claude_code）、`assembly`（这些模块的目录和 `build_mind`） | kit |
| xirang（息壤） | `packages/xirang` | `xirang` / `xirang.*` | 登记处、地块服务器与客户端、协议、脚本宿主、词表（含 `std/` 标准词表）、资源包、播种、乐谱（`music`）、注意力（`attention`）、心智体一侧的模块 `xirang.env.XirangEnv` | kit |
| house（演示应用） | `apps/house` | `mindform-house` / `mindform.*` | `mindform up` 的 house、Gateway、XR、主人在场、语音合成、命令行、模块工具（报告、检查、网站、守卫）、演示模块（voice、glance、watch、presence）与 house 的目录（`house_catalog`） | kit、mind、xirang |
| 世界实例 | `world/` | 数据 | 主人的地块模板（`plots/house.json` 是 (0,0) 天野的家，`plots/meadow.json`） | 由 house 读取 |

- mind 和 xirang 互不依赖。两者唯一的交汇点是 house：它把 `XirangEnv` 放进心智体的目录。
- `mindform` 是 PEP 420 命名空间包（没有 `__init__.py`），kit、mind、house 各自往里放模块，导入路径不变；
  `mindform/env/` 本来就没有 `__init__.py`。息壤改用顶层名 `xirang`，因为它会是独立项目。
- 网页（`web/`）、桌宠（`pet/`）、人设（`prefab/`）、图书馆（`library/`）、沙箱（`sandbox/`）、验收脚本
  （`scripts/`）留在根目录，属于演示（`web/` 的拆分见第 7 节）。

## 2. 边界怎么保证

- `tests/test_boundaries.py`（根目录，随 `uv run pytest` 跑）：用 `ast` 读每个包的全部源码和测试，包括函数里的
  延迟导入和 `TYPE_CHECKING` 块，检查（1）只导入第 1 节允许的包；（2）源码的第三方导入都在该包 `pyproject.toml`
  的依赖里；（3）各包声明的工作区依赖正好是允许的；（4）同一个模块名不出现在两个包里，两个包共有的目录都没有
  `__init__.py`（命名空间包的前提）。不加新依赖（不用 import-linter）。只看 import：按名字运行的子进程
  （`modpkg.CHECKER`）它看不见。
- 每个包可以单独测试：`uv run --isolated --package <包> pytest <包>/tests`，只装这个包和它的依赖。
  `scripts/accept_split1.py` 对四个包各跑一次。

## 3. 越界点和处理

| 越界 | 处理 |
|---|---|
| `module.py` 用 `genome.Tunable` | `Tunable` 搬进 `module.py`，抛 `TunableError`（`ValueError`）；`Genome` 检查可调项时把它转成 `GenomeError`，和以前一样 |
| `env/base.py` 用 `llm.base.Tier` | `Tier`、`TIER_ORDER` 搬进 `env/base.py`，`llm.base` 从那里导入 |
| `xirang/canon.py` 用 `identity`；`modpkg.py` 用 `xirang.canon` | 密钥原语和 `Signer`/`SignerHandle`/`mind_initiated` 搬进 kit 的 `keys.py`；`canon.py` 搬进 kit。签名的域前缀仍是 `xirang/<purpose>/v1`（线上格式不变，模块包已有的签名照样有效）。`Signer` 的缺省策略在 kit 里是全部 `ask`，心智体的调用方表 `identity.DEFAULT_POLICY` 由装配时合并 |
| `journal` 的脱敏被 `identity`、`env/remote` 用 | `register_secret` / `redact` 搬进 kit 的 `redact.py`；`journal` 照用 |
| 协议用 `speech.TONES`，地块服务器用 `attention` | `TONES` 归 `xirang.protocol`（语音合成从那里取）；`attention.py`、`music.py` 搬进息壤 |
| `vocab`、`seed` 用 `paths.REPO_ROOT` 找 `world/` | 标准词表搬进包里（`xirang/std/`）；地块模板目录由 house 传入 |
| `env/xirang.py` 用 organizer 的引号工具、`identity` | `QUOTE_OPEN`/`QUOTE_CLOSE`/`one_line`/`quoted` 搬进 `perception.py`；签名相关的从 `keys` 取；对身份模块的类型要求在息壤一侧用 Protocol 写 |
| `catalog.Services` 认识 `XirangDeps` | `Services` 改为按名字取的常量表（`services.get("xirang")`），模块系统不再认识具体的服务 |
| `catalog` 的类型注解引用 `config`/`ontology`/`definition` | 改成 kit 里的 Protocol 或 `Any` |
| `packages` 缺省用 `paths.modules_dir()` | 由调用方传入目录 |
| `modpkg` 安装后调 `modcheck` | 检查函数由调用方（命令行）传入 |
| `assembly` 认识息壤、语音、视觉、在场 | 这五个函子搬到 house 的 `house_catalog`；`assembly.BUILTINS` 只剩心智体自带的；需要它们的地方（house、命令行、报告、检查、验收）用 `house_catalog.catalog()` |
| `paths.REPO_ROOT` 按文件位置算 | 改为 `MINDFORM_ROOT`，缺省按 mind 包在仓库里的位置算 |

## 4. 规范

- 每个包有自己的 `spec/`：kit 是 `module.md`、`environment.md`、`perception.md`（和 `draft/streams.md`），
  息壤是 `xirang.md`（和 `draft/xirang.md`），house 是 `world.md`、`voice_vision.md`、`presence.md`，其余归 mind。
- 每个包的每条规范都要有它自己测试包里的一致性测试；暂时只有下游测得到的列在该包的
  `spec/covered-downstream.txt`，它只能变短（`tests/test_spec_coverage.py` 记着 2026-10-28 的清单）。根目录的
  `spec/README.md` 是索引，根目录的测试检查编号在全部规范里不重复、测试只引用存在的编号。
- 规范条文和编号不变，只是搬家。

## 5. 测试

- 测试按它需要的最上层的包放进各包的测试包（`kit_tests`、`mind_tests`、`xirang_tests`、`house_tests`，名字不同，
  一起跑不冲突）。息壤的部署夹具在 `xirang_tests/fixtures.py`，心智体的身体在 `house_tests/bodies.py`；house 的
  测试可以借用上游的测试工具，反过来不行。它们不随包发布：搬仓库时再决定是否做成 `xirang.testing`。同时需要心智体
  和息壤的测试放在 house。
- 根目录 `tests/` 只留跨包的检查（边界、规范索引）。

## 6. 不在这一步做

- 不改包的导入名（kit 和 mind 仍是 `mindform.*`），不发布到 PyPI，不搬仓库。
- 不加 LICENSE：许可证要用户决定（天野相关部分受 the characters' license 约束，只能非商业）。
- 网页不拆：`web/` 仍是一个 Vite 项目。将来地块渲染器归息壤（游客只要一把钥匙和一个客户端），XR、角色、桌宠
  和主人的窗口归演示。

## 7. 验收（`scripts/accept_split1.py`）

1. 边界检查通过；
2. 四个包各自单独测试通过；
3. 全部测试通过，ruff 干净；
4. 既有验收（m0–m8、m11、r1、r2、xr）在假后端下通过；
5. 网页类型检查和构建通过（它直接读 `world/plots/*.json`）。

## 8. 第二步的触发条件

2026-10-28 用户决定：先不做独立项目，第二步暂缓；四个包留在一个仓库里。以下条件只作将来参考。

- 息壤：M9 开始时，或有人要不带心智体运行地块服务器时。`git filter-repo --path packages/xirang` 带历史搬出。
- kit：连续几周没有和心智体代码一起改，或要发布时。
- 世界实例：有了真正的 genesis（M10）时。

2026-11-04 用户决定：agent 协议独立成 Intercordial 组织里的一个仓库。准备工作见 `docs/design/SPLIT-PROTOCOL.md`；
它切走的是 kit 的协议一半，kit 的其余部分（密钥、签名、脱敏、模块包）仍留在本仓库。
