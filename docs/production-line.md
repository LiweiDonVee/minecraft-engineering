# 平滑石产线

```mermaid
flowchart LR
    R[圆石箱] --> A[一级炉组]
    FA[一级煤箱] --> A
    A --> H[每通道单独的中转漏斗]
    H --> B[二级炉组]
    FB[二级煤箱] --> B
    B --> O[平滑石出货箱]
    S[检修拉杆] --> H
```

原版 Java 1.20.1 两道配方各为 200 游戏刻，每份输入产出一份。两通道版每个共用箱由一对箱体组成，两只取料漏斗访问同一双箱，玩家可一次投入整批圆石。燃料在一级、二级煤箱投放。健康试跑只有起始投料操作。故障试跑此外只操作已布线的检修拉杆。中间物品的分流、烧炼、缓存、恢复与合流都由实际游戏刻推进。配方和时间常量位于 [规则文件](../rule-packs/vanilla-java-1.20.1/smooth-stone.json) 。[Mojang 1.20.1 服务端元数据](https://piston-meta.mojang.com/v1/packages/b5489b3b37d583dd6d6e6c4b8db4e02784b01efb/1.20.1.json)

## 下单与复跑

订单使用 `quantity`、`deadline_gt`、`max_furnaces` 三个整数。批量范围 1–64 件，时限范围 1–26,000 游戏刻，炉数预算 0–4 只。按 20 TPS，20 游戏刻相当于 1 秒。计时从外部投料起，到指定数量实际进入成品箱为止。

```json
{"quantity": 12, "deadline_gt": 1700, "max_furnaces": 4}
```

```sh
python mce.py solve smooth-stone-line --order examples/production/economy.json
python mce.py solve smooth-stone-line --order examples/production/impossible.json
python mce.py replay smooth-stone-line --order examples/production/holdout.json --out runs/custom
python mce.py compare evidence/production-tight
```

规划优先选能在模型里按时交货的少炉布局。`FEASIBLE_MODEL` 是可送去游戏测试的候选。`UNSAT` 表示所有预算内布局的乐观下界都超过时限，或预算容不下完整通道。`UNKNOWN` 表示下界允许交货，但近似模型找不到按时交货的布局。时间下界允许同刻交接，粗略交付模型另计每级漏斗转运，游戏报告给出实测与模型差值。

## 按投影搭建

四炉结构宽 2 格、纵深 4 格、高 7 格，用 4 只熔炉、10 只漏斗、8 个箱子块、2 块石头、2 根拉杆。两炉版材料减半。投影右侧和左侧是独立通道，所有同层双箱保持原朝向并合并。

对准投影最低角，本表坐标为 `(x, y, z)`。四炉版 `x` 为 0 或 1，两炉版用 `x=0`。两个煤箱旁的一级与二级名称对应图中工序，可在搭建时贴牌区分。

| 用户接口 | 投影坐标 | 操作 |
| --- | --- | --- |
| 圆石入口 | `(x,6,2)` | 放入同一批圆石 |
| 一级煤箱 | `(x,5,3)` | 放煤供一级炉 |
| 二级煤箱 | `(x,3,3)` | 放煤供二级炉 |
| 出货箱 | `(x,0,2)` | 取出平滑石 |
| 检修拉杆 | `(x,3,0)` | 开启锁中转，关闭恢复 |

`build.json` 用规划坐标，转成投影坐标时减 `relative_minimum`。材料、各端口、拉杆、漏斗和逻辑连接都在文件里。先关拉杆，再分别装料。样例 12 件四炉订单在每个煤箱放 6 个煤，其中包含故障窗口和续燃余量。让游戏持续模拟完整结构。

## 实机证据

| 订单 | 炉数 | 交货时限 | 正常首件 / 末件 | 锁中转后末件 | 故障时限内实收 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [12 件，紧时限](../evidence/production-tight/report.json) | 4 | 1,700 | 427 / 1,427 | 1,988 | 10 / 12 |
| [12 件，宽时限](../evidence/production-economy/report.json) | 2 | 3,000 | 427 / 2,627 | 3,188 | 11 / 12 |
| [37 件，MCP 下单](../evidence/production-holdout/report.json) | 4 | 4,100 | 427 / 4,027 | 4,388 | 35 / 37 |

表中时间均为游戏刻，三批均完整回收。紧时限下把预算降为两只炉时，单通道最乐观仍需 2,598 刻。这个订单无可选布局和游戏投影。[有界无解记录](../evidence/production-impossible/layout-result.json)

Fabric GameTest 每刻读取两级炉、运输漏斗、原料/燃料/出货箱与中转锁状态。证据保留每次变化及每 100 刻的检查点。每个样本核对圆石、石头、平滑石之和等于初始批量，并验证出货时限。故障期间，被锁通道可交付已经进入二级的在制品，随后上游石头会积压。诊断遍历每条通道的实际锁状态和库存，给出漏斗坐标、首次积压的刻和停留件数。12 件和 37 件的四炉试验分别命中不同通道。

`fixture.json` 是本次试验定义，`layout-result.json` 含配置和布局候选，`game.jsonl` 记录原版读回，`gametest.xml` 记录测试结果。`report.json` 绑定游戏环境、夹具、原始轨迹和投影哈希。平台按游戏刻评估已测批次，不以这些数字估算服务器墙钟吞吐、跨区块卸载或不同配方。

## MCP 使用

在供客户端使用的 Python 环境安装依赖并启动服务。

```sh
python -m pip install -r requirements-mcp.txt
python mcp_stdio.py
```

将 `mcp_stdio.py` 的绝对路径作为 MCP 客户端的 stdio 启动参数。`production_solve` 接受订单里的三个整数。用 `job_get` 等到完成，再把求解任务 ID 作为 `solve_job_id` 传给 `production_validate`。另用 `job_get` 等待实机验收。通过后结果给出 `production_build` 下的清单和投影资源 URI。也可读取 `mce://jobs/{job_id}/report`。

实际客户端自检会提交独立的 37 件订单、启动游戏并核验下载投影和报告中的哈希。首次需下载依赖，已有缓存可加 `--offline`。

```sh
python examples/production/check_mcp.py
```
