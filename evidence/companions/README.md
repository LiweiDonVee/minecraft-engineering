# Java 1.20.1 辅助模组实测

服务器和两种客户端回放共用 `inspection.json` 中的 `(96, 80, 96)` 原点、同一 26 方块获选投影和规则锁。产线来自 37 件订单的迭代验收。 [获选设计与逐刻证据](../production-iteration) · [固定版本及下载哈希](../../rule-packs/vanilla-java-1.20.1/companions.json)

- 独立 Carpet 服务器从第 2 刻推进到第 4,202 刻。两个半箱从 `0 / 0` 变为 `0 / 37`，收齐本次投料。二进制文件是游戏保存的命令存储，JSON 可用 CLI 复算。 [服务端回执](carpet-observed.json) · [原始命令存储](command_storage_mce_monitor.dat)
- 两种 Windows 客户端都从发布包读入 Litematica 投影并注册放置原点。Tweakeroo 版经原生 `/fctp` 命令到达六个站位。Freecam 版在测试探针中通过原生 `FreeCamera.applyPosition` 恢复六个位置，玩家使用包内坐标手动飞行。两次读回都确认角色坐标保持原值，MiniHUD 在正常渲染中给出最后一个站位的坐标行。 [Tweakeroo 回执](client-observed.json) · [Freecam 回执](freecam-observed.json)

客户端测试直接使用 `.mrpack` 中的文件及固定 JAR，覆盖了模组启动和游戏内接口。启动器的导入界面、远程服务器的联机权限和不同版本的组合未实测。

## 复跑

准备 JDK 17、Python 3.10+、原版 Java 1.20.1 服务端 JAR 和整合包中的固定模组。Fabric 的服务器启动 JAR 选 1.20.1 和 0.16.10。Windows 客户端回放还要一套已安装的原版 1.20.1 游戏文件和 LWJGL 的 Windows x64 DLL。客户端以只读方式使用这些文件，并在新的工作目录里运行本地单人测试。 [Fabric 服务端下载](https://fabricmc.net/use/server/) · [Mojang 版本清单](https://piston-meta.mojang.com/mc/game/version_manifest_v2.json)

在仓库根目录运行以下命令。`SCRATCH` 表示一个有足够空间的测试目录，其下输出目录应是新目录。`MODS` 可指向包含两版全部固定 JAR 的下载目录，复跑会分别安装对应的模组组合。

```sh
python mce.py companions bundle evidence/production-iteration --origin 96 80 96 --ticks 4200 --out SCRATCH/kit
python examples/companions/check_carpet.py --bundle SCRATCH/kit --launcher FABRIC_SERVER_LAUNCH_JAR --server-jar VANILLA_SERVER_JAR --carpet MODS/fabric-carpet-1.20-1.4.112+v230608.jar --out SCRATCH/carpet
python examples/companions/check_client.py --installation MINECRAFT_INSTALLATION --mods MODS --pack SCRATCH/kit/mce-companions-1.20.1.mrpack --server-run SCRATCH/carpet --out SCRATCH/client
python mce.py companions bundle evidence/production-iteration --origin 96 80 96 --ticks 4200 --camera freecam --out SCRATCH/freecam-kit
python examples/companions/check_client.py --installation MINECRAFT_INSTALLATION --mods MODS --pack SCRATCH/freecam-kit/mce-companions-freecam-1.20.1.mrpack --camera freecam --server-run SCRATCH/carpet --out SCRATCH/freecam-client
python mce.py companions measure evidence/companions/inspection.json evidence/companions/command_storage_mce_monitor.dat
```

如果 DLL 存在自定义位置，给客户端回放追加 `--natives DLL_DIRECTORY`。回放脚本默认使用 `PATH` 中的 JDK 17。当前证据只复核上述平滑石样例，CLI 还可为独立验收过的刷铁场生成巡检包。
