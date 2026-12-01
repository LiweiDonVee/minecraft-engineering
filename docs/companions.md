# 生电辅助模组

在 Java 1.20.1 的独立 Fabric 实例里，从同一份已验收的设计取得 Litematica 投影、自由相机站位和 Carpet 出货测点。投影不旋转时，三者共用主世界绝对坐标。

## 安装和巡检

1. 选一份 `.mrpack` 导入为新实例。`mce-companions-freecam-1.20.1.mrpack` 用独立 Freecam「灵魂出窍」，`mce-companions-1.20.1.mrpack` 用 Tweakeroo 和 TweakerMore。两份都包含 37 件平滑石订单的获选投影。服务端单独运行时，只需 Carpet 和 Fabric Loader。 [发布下载](https://github.com/LiweiDonVee/minecraft-engineering/releases/tag/v0.2.0) · [Modrinth 格式说明](https://support.modrinth.com/en/articles/8802351-modrinth-modpack-format-mrpack)
2. 打开实例中的 `mce/巡检指南.md`。在 Litematica 中加载 `mce-selected.litematic`，按清单填写放置原点，保留原朝向。发布版原点为 `(96, 80, 96)`。 [Litematica](https://modrinth.com/mod/litematica/version/1ZTpW1lr)
3. 先让角色走近装置以加载区块。Freecam 版用 `F4`（默认键位）开启，按指南中的坐标飞行。Tweakeroo 版在 Tweaks 页开启 `tweakFreeCamera`，输入清单中的命令，例如 `/fctp 97.0 89.0 91.5`。保留小数点，以便精确落在指定坐标。两版都用 MiniHUD 的坐标行确认位置。 [Freecam](https://modrinth.com/mod/freecam/version/dKy60O1Y) · [Tweakeroo](https://modrinth.com/mod/tweakeroo/version/mb6K7CK1) · [TweakerMore 命令源码](https://github.com/Fallen-Breath/tweakermore/blob/v3.33.2/versions/1.16.5/src/main/java/me/fallenbreath/tweakermore/impl/features/freecamTeleportCommand/FreecamTeleportCommand.java#L83-L118) · [MiniHUD](https://modrinth.com/mod/minihud/version/s4CUdPPN)

| 组件 | 固定版本 | 安装侧 |
| --- | --- | --- |
| Minecraft Java / Java | 1.20.1 / JDK 17 | 两侧 |
| Fabric Loader | 0.16.10 | 两侧 |
| Fabric API | 0.92.2+1.20.1 | 客户端 |
| MaLiLib | 0.16.3 | 客户端 |
| Litematica | 0.15.4 | 客户端 |
| Carpet | 1.4.112+v230608 | 两侧 |
| Tweakeroo | 0.17.1 | Tweakeroo 版客户端 |
| TweakerMore | 3.33.2 | Tweakeroo 版客户端 |
| Freecam | 1.2.1+1.20 | Freecam 版客户端 |
| MiniHUD | 0.27.1 | 客户端 |

版本表含 MaLiLib 使用的 Fabric 资源加载模块。压缩包保存下载地址和哈希，启动器从各模组发布页取得 JAR。现有实例可用 `companions audit` 核对这组固定版本及文件字节，其他模组会列在报告里。 [版本锁](../rule-packs/vanilla-java-1.20.1/companions.json)

## 在 Carpet 实测净出货

将与投影同一批导出的 `mce-carpet-monitor.zip` 装进独立的测试世界 `datapacks/`。按清单的原点和朝向建好装置，让相关区块保持加载，暂停取走产物。服务端管理员执行下面命令。等聊天或服务器日志出现 `MCE_MONITOR_DONE`，用控制台执行 `save-all flush`。每个世界一次测一台装置，下一次测量会替换上一次快照。 [Carpet 命令](https://github.com/gnembon/fabric-carpet/wiki/Commands)

```mcfunction
execute in minecraft:overworld run function mce_monitor:start
```

Carpet 推进指定刻数，数据包把两次原生库存读回和游戏时间写入命令存储。同一双箱的两个半箱分别采样并求和。`total_delta` 是指定物品净增量。服务端控制台可使用 `data get storage mce_monitor:sample result` 查看原始结果。

```sh
python mce.py companions measure inspection.json <世界目录>/data/command_storage_mce_monitor.dat
```

## 导出自己的地点

```sh
python mce.py companions bundle evidence/production-iteration --origin 96 80 96 --ticks 4200 --out runs/companion-kit
python mce.py companions bundle evidence/production-iteration --origin 96 80 96 --ticks 4200 --camera freecam --out runs/freecam-kit
python mce.py companions audit <实例目录>/mods
python mce.py companions audit <Freecam实例目录>/mods --camera freecam
python mce.py companions audit <服务端目录>/mods --side server
```

也可输入通过原版验证的平滑石回放目录，或 `evidence/iron-farm`。刷铁场按配套建造说明安排生物和环境。重新选原点后，使用该次导出的投影、测量包和 `inspection.json`。 [刷铁场建造说明](iron-farm.md#按投影建造)

## 实测复核

```sh
python mce.py companions measure evidence/companions/inspection.json evidence/companions/command_storage_mce_monitor.dat
```

本次验收使用隔离的原版 1.20.1 客户端和独立 Carpet 服务器。原始命令存储、服务器回执、客户端回执和完整复跑参数见证据目录。 [本次验收](../evidence/companions/README.md)
