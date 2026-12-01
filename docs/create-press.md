# Create 压制工位

本案例使用独立的 Java 1.20.1、Forge 47.4.0、Create 6.0.6 Profile。单台压机接合时模型给出 256 SU 负载和 256 SU 容量。接入第二台压机后，负载为 512 SU，压机理论转速保持 32 RPM，有效转速降到 0。每次游戏探针通过 Create 的手摇柄入口提供受控动力，在置物台投放一锭铁，读取原版应力、转速和压制产物。

使用 JDK 17，将官方 Forge 1.20.1-47.4.0 安装到独立目录，再把作者发布的 Create JAR 放入该目录的 `mods`。MCE 回放会校验发行物并另建测试世界。 [Forge 1.20.1 发行页](https://files.minecraftforge.net/net/minecraftforge/forge/index_1.20.1.html) · [Create 6.0.6 发行页](https://modrinth.com/mod/create/version/JjPQsQVw)

```sh
java -jar forge-1.20.1-47.4.0-installer.jar --installServer ./forge-server
python mce.py replay create-press --forge-server ./forge-server
python mce.py replay create-press-overload --forge-server ./forge-server
```

省略 `--forge-server` 可执行源码规则模型，此时游戏状态为 `NOT_RUN`。MCP 操作者可用 `MCE_CREATE_FORGE_SERVER` 指定安装目录，再调用 `design_validate`。平台版本、哈希和适用范围见 [Create Profile](../rule-packs/create-6.0.6/profile.json)。
