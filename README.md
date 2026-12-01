# Minecraft Engineering

为 Minecraft Java 1.20.1 自动化做规划、实机验证和故障诊断。给出批量、交货时限和炉数预算，程序选择布局，启动独立的测试世界，按游戏读回验收，并导出玩家可照建的投影。CLI 与 MCP 共用同一套规则、规划和验证代码。

## 从平滑石生产线开始

原料从共用圆石箱进入一条或两条通道。每条通道依次把圆石烧成石头、再烧成平滑石。两级各有共用煤箱，成品进入同一个出货箱。每条中转有自己的检修拉杆。

12 件订单设 1,700 刻时限时，程序选择四只炉，实收在第 **1,427** 刻交齐。时限放宽到 3,000 刻时，选择两只炉，第 **2,627** 刻交齐。若时限仍为 1,700 刻且最多只有两只炉，程序给出有界无解及对应的时间下界。故障试跑锁住一条中转，诊断从漏斗实际锁定状态和上游库存得出。解锁后原批次交齐。

- [建造、测量与 MCP 指南](docs/production-line.md)
- [四炉投影](evidence/production-tight/smooth-stone.litematic) · [两炉投影](evidence/production-economy/smooth-stone.litematic)
- [四炉原始证据](evidence/production-tight) · [两炉原始证据](evidence/production-economy) · [37 件独立订单](evidence/production-holdout)

同一订单还可用 `iterate` 对出口汇流和检修结构连续改版。三轮实机对照把 37 件产线的占地从 8 格减到 6 格，并保留首件、末件、检修恢复和出货容量。 [迭代流程与续跑命令](docs/design-iteration.md)

## 在游戏里巡检和测产

`companions bundle` 从实机验收过的方案打包 Litematica 投影、自由相机站位和 Carpet 出货测点。Java 1.20.1 提供独立 Freecam 和 Tweakeroo 两种客户端实例，均可用 MiniHUD 对照同一组坐标。 [安装和实测指南](docs/companions.md)

## 运行

Python 3.10 或更新版本可运行规划与证据复算，均使用标准库。

```sh
python mce.py solve smooth-stone-line
python mce.py solve smooth-stone-line --order examples/production/economy.json
python mce.py compare evidence/production-tight
python -m unittest discover -s tests -v
```

实机回放使用 JDK 17。首次回放由 Gradle Wrapper 获取固定版本的 Minecraft 和 Fabric 依赖。已有依赖缓存时可加 `--offline`。回放只在新的测试世界运行。

```sh
python mce.py replay smooth-stone-line --out runs/first-order
```

有 MCP 客户端时，用当前 Python 环境启动 `mcp_stdio.py` 作为 stdio 服务。服务依赖见 `requirements-mcp.txt`。文件、使用参数和异步任务流程见[指南](docs/production-line.md)。

## 其他案例和适用范围

| 领域 | 入口 | 证据或依赖 |
| --- | --- | --- |
| 两路红石仲裁 | `manual`、`holdout` | `evidence/manual`、`evidence/holdout` 为原版逐刻差分，可复算无解证书 |
| 三村民刷铁 | `iron-farm-screen`、`iron-farm` | [原图来源与实测说明](docs/iron-farm.md)，全套回放需原作者对照文件 |
| Create 压制工位 | `create-press`、`create-press-overload` | 模型可离线运行，[实机安装与回放](docs/create-press.md) |
| 漏斗、物品运输和炉供料 | `hopper-alignment`、`transport-dimensions`、`furnace-feed-c` | 机制级实验、同版回放和有证据的局部补丁 |
| 并排分拣防串扰 | `sorter-overflow` | 联合求解占位库存、预装和布线长度，[设计推理与实测](docs/mechanism-discovery.md) |

当前版本支持这组固定版本和明确边界的案例。平滑石规划器搜索一到两条串联双炉通道。修改后的目标需要重新求解和回放。

Early engineering release for Minecraft Java 1.20.1. Plan with the CLI or MCP, replay in a disposable game world, and export the verified Litematica build.

项目代码和原创资料采用 [Apache-2.0](LICENSE)。第三方组件及来源见 [NOTICE](NOTICE)。
