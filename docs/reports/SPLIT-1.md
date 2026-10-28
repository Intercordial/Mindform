# SPLIT-1 报告：一个仓库里的四个包

日期：2026-10-28。设计：`docs/design/SPLIT.md`。分支 `worktree-split-1`（worktree `.claude/worktrees/split-1`），
基于本地 main 7a71d30。仓库已转到 `Intercordial/Mindform`（私有）。

## 1. 做了什么

用户的决定：新组织叫 Intercordial（心际穿越），项目搬过去，然后做拆分的第一步：在这个仓库里把边界变硬。

- **仓库转移**：`Intercordial/Mindform` → `Intercordial/Mindform`，仍私有；本地 `origin` 已改。
- **四个包**（uv 工作区，`uv sync` 全部装上，可编辑）：

  | 包 | 目录 | 导入名 | 可以依赖 | Python 行数 |
  |---|---|---|---|---|
  | 模块系统 `mindform-kit` | `packages/kit` | `mindform.*` | — | 约 4.1k |
  | 心智体 `mindform-mind` | `packages/mind` | `mindform.*` | kit | 约 12.5k |
  | 息壤 `xirang` | `packages/xirang` | `xirang.*` | kit | 约 10.9k |
  | 演示 `mindform-house` | `apps/house` | `mindform.*` | kit、mind、xirang | 约 6.2k（含模块工具） |

  另有世界实例 `world/plots/`（数据）。心智体和息壤互不依赖，只在 house 里相遇（`house_catalog.py` 把
  `XirangEnv` 放进心智体的目录）。
- **切断的越界**（第一个提交 adc997b）：密钥和签名原语（`keys.py`、`canon.py`）、日志脱敏（`redact.py`）、`Tunable`、
  `Tier`、引号工具下沉到 kit；`TONES`、注意力、乐谱、标准词表、心智体一侧的息壤模块归息壤；`Services` 按名字；
  `assembly.py` 只剩心智体自己的函子，演示的五个函子在 `house_catalog.py`；模块检查的结果格式归 kit。详见
  `docs/DECISIONS.md` 2026-10-28 两条。
- **边界检查**（`tests/test_boundaries.py`，随 `uv run pytest` 跑）：读全部源码和测试的 import（函数里的延迟导入、
  `TYPE_CHECKING` 也算），允许的方向之外一律失败；第三方导入必须是该包声明的依赖；各包声明的工作区依赖正好是
  允许的那些；`mindform` 必须是命名空间包。用一个故意越界的探针文件验证过：两种违规都被抓到。
- **每个包单独可测**：`uv run --isolated --package <包>` 的环境里只有这个包和它的依赖，四个包的测试各自通过。
- **规范按包拆开**：每个包有自己的 `spec/`，编号不变；根目录 `spec/README.md` 是索引。`tests/test_spec_coverage.py`
  要求每个包用自己的测试覆盖自己的条文；只有下游才测得到的列在 `spec/covered-downstream.txt`，这个清单只能变短。

## 2. 怎么跑

```
uv sync
uv run pytest -q                                  # 全部（含边界和规范覆盖）
uv run pytest -q tests                            # 只看边界和规范覆盖
uv run --isolated --package xirang --with pytest --with pytest-asyncio pytest -q packages/xirang/xirang_tests
uv run python scripts/accept_split1.py            # 验收（--quick 不跑旧验收）
```

## 3. 独立审查

一位没看过我的结论的审查者拿到代码和设计（3d65db5），确认的问题全部修了：

| 问题 | 处理 |
|---|---|
| `accept_m2` 的攻击者密钥没给策略，新的缺省（全部 ask）让它签不了名 | 显式给心智体的策略（c6f7fc0） |
| `accept_m11` 还找 `packages/library` | 改到 `packages/mind/modules/library`（c6f7fc0） |
| `accept_m1` 一行没格式化，`accept_m8` 和 `accept_split1` 的 ruff 检查因此失败 | 格式化（c6f7fc0） |
| 脚本宿主 `SRC_ROOT` 多上了一级（`packages/xirang` 而不是 `src`）；有可编辑安装时看不出来 | `parents[1]` |
| 规范覆盖的"棘轮"只要求清单等于未覆盖的条文，新条文可以加进清单；也没核对清单里的条文真在下游测到 | 测试里记下拆分时的清单（`BASELINE`），只许变短；清单里的每条都要有下游包的测试；用审查者的场景（新 S-16 只在 house 测、加进清单）验证会失败 |
| `mindform modules` 只压低 `mindform` 日志，息壤模块的日志名已是 `xirang.env` | 两个都压低（`cli.py`、`modsite.py`） |
| `testdata/modules_sample.json` 里的类名还是 `mindform.env.xirang.XirangEnv` | 改为 `xirang.env.XirangEnv`（与重新生成的输出一致） |
| `Genome` 检查可调项时抛的异常从 `GenomeError` 变成了 `TunableError`；设计文档说的子类关系不成立 | 在 `Genome` 里转回 `GenomeError`，设计文档改为实际做法 |
| 设计文档说会有随包发布的 `xirang.testing`，实际是测试代码 | 改文档 |
| `prefab/README.md`、`library/README.md`、`xirang/__init__.py` 里的旧路径 | 改 |
| 命名空间检查只看 `mindform/` 和 `mindform/env/` | 改为：两个包共有的任何目录都不能有 `__init__.py` |

审查者另外确认：没有丢测试（测试名一致，只多了工作区检查），189 个规范编号都在，`Services` 与旧字段等价，
函子顺序不变，签名域不变，kit 单独的环境确实导入不了心智体、息壤、house 和 aiohttp，`mindform birth / modules /
design / xirang plots / module list|check|publish|install` 都能用。按名字运行检查器（`modpkg.CHECKER`）这种字符串
依赖边界检查看不见，已记在第 4 节。

## 3b. 验收

`uv run python scripts/accept_split1.py`（假后端，离线），2026-10-28 16:10，ALL PASS，API 花费 $0：

| 检查 | 结果 |
|---|---|
| 1 边界和规范覆盖（`tests/`） | 22 通过 |
| 2 kit 单独 / mind 单独 / 息壤单独 / house 单独 | 32 / 369 / 666 / 384 通过（house 跳过 1 个：XR 浏览器测试需要角色模型，按需打开） |
| 3 全部测试和 ruff | 1473 通过、1 跳过（同上）；ruff check、format 干净 |
| 4 旧验收 m0–m8、m11、r1、r2、xr（xr 不跑浏览器） | 13 个全部通过 |
| 5 网页 `npm test`、`npm run build` | 89 个通过；构建成功（`world/plots` 和标准词表的新位置） |

第一次运行有 4 项失败（`accept_m2` 的密钥策略、`accept_m11` 的旧路径、一行格式），已修复，见第 3 节。

## 4. 拆分还欠的（第二步之前要还的）

- **kit 的 26 条规范只有下游测试覆盖**（S-1..15、E-5、7..11、P-1..3、5、6）：模块一致性测试都是在整个心智体上测的
  （`house_tests/conformance/test_module_conformance.py`、`test_packages.py`、`test_modpkg.py`、`test_modsite.py`、
  `mind_tests/test_modhost.py`）。kit 要成为独立仓库，先要有不依赖心智体的模块和组合测试。这和调研的结论一致：
  模块系统还在和心智体一起变。
- 息壤 7 条（X-1、3、5、40..43）、心智体 1 条（L-7）同样只在下游测到；X-40..43 本来就是"心智体怎么用息壤"的规则，
  息壤独立时可能要搬到心智体的规范里。
- house 的测试借用 `xirang_tests.fixtures`（部署夹具）和 `mind_tests.conftest`（心智体夹具）；搬仓库时要么随包发布
  测试工具（例如 `xirang.testing`），要么复制。
- `modpkg` 按名字运行 house 的检查器（`python -m mindform.modcheck`）：kit 单独存在时这个名字要能配置或换成插件点。
- 心智体的 `identity.DEFAULT_POLICY` 和 `house_catalog` 里仍以字符串写着息壤的调用方和服务名（`xirang_land`、
  `services.get("xirang")`）：不是 import，但是约定。
- 签名的域前缀对模块包也是 `xirang/…`（线上格式，没改）。
- 网页没拆；kit、mind 仍是 `mindform.*`（名字等独立时再定）；没有 LICENSE。

## 5. 需要用户决定的事

2026-10-28 用户的回答：先不做独立项目（第 2、3 项：息壤留在 Mindform 里，第二步暂缓），先把边界硬化合入 main（第 4 项：已快进）。第 1 项（许可证）仍待定。

1. 许可证：kit 和息壤用什么开源许可（例如 Apache-2.0）；演示部分受 the characters' license 约束只能非商业。
2. 息壤的定位：Mindform 的子项目，还是独立项目（它的"不发币、不卖地、不做边玩边赚"现在的理由之一是 the character license）。
3. 第二步的时机：设计第 8 节的触发条件是否合适（息壤在 M9 开始时先搬）。
4. 合并：`worktree-split-1` 快进进 main？（所有正在进行的分支都要按新布局变基；现在没有别的分支。）

