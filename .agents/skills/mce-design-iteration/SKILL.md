---
name: mce-design-iteration
description: 在 Minecraft Engineering 已有初版或实测基线后，提出结构改造、按同工况比较、保留无退步替代方案并续跑。适用需求是反复迭代架构、找瓶颈后的改版、帕累托比较或评估改版是否该替换当前设计。
---

# 迭代已有设计

1. 在提案前锁定同一需求、版本、批量、起始库存、故障工况和保护指标。分开写必须通过的验收和希望改善的量。原布局也要有同口径的读回。如果新增工况，给原版和候选一起重跑。
2. 从物料或信号轨迹找关键路径，再提名改变结构的编辑。例子包括改变汇流方向、移除多余的中转、换支撑或重布控制。给每个候选写它为何可能变好，以及最容易被它牺牲的另一项。首次比较尽量只动一个机制。
3. 同时走正常和压力工况，成品按实际入库记。保护指标逐项、逐对照位置核对。更优的候选才替换当前版。等效结构留作选择。有收益也有退步的结构保留作取舍和后续分支。读数缺失时补证据，保留当前版。
4. 避免只从最优的一条路派生。先扩展当前版和非支配分支，卡住后可以从通过验收但较差的结构再走一步。继续沿用已验证的原始证据。只对有新结构、工况或缺失证据的候选开新试跑。

平滑石线可运行 `python mce.py iterate smooth-stone-line --order examples/production/holdout.json --out runs/architecture --rounds 1`。用 `--resume runs/architecture --rounds 1` 接着搜。`python mce.py compare runs/architecture` 从原始回放复核决定。改变订单要另开对比，重测原版。指标和例子见 [迭代设计](../../../docs/design-iteration.md)。

获选设计要到游戏里建造或巡检时，用 `python mce.py companions bundle runs/architecture --origin X Y Z --out runs/inspection` 生成同一原点的投影、自由相机站位和出货测点。尽量沿用迭代时的起始库存和出货条件，测量期间记录区块加载。 [模组巡检与测产](../../../docs/companions.md)
