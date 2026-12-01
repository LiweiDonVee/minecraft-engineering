package mce.fixture;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonObject;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.stream.Collectors;
import net.fabricmc.loader.api.FabricLoader;
import net.minecraft.SharedConstants;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.Registries;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.nbt.CompoundTag;
import net.minecraft.nbt.DoubleTag;
import net.minecraft.nbt.IntTag;
import net.minecraft.nbt.ListTag;
import net.minecraft.nbt.NbtIo;
import net.minecraft.nbt.Tag;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.Container;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.ai.memory.MemoryModuleType;
import net.minecraft.world.entity.animal.IronGolem;
import net.minecraft.world.entity.item.ItemEntity;
import net.minecraft.world.entity.monster.Zombie;
import net.minecraft.world.entity.npc.Villager;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.GameRules;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.state.properties.BlockStateProperties;
import net.minecraft.world.level.levelgen.structure.templatesystem.StructurePlaceSettings;
import net.minecraft.world.level.levelgen.structure.templatesystem.StructureTemplate;
import net.minecraft.world.phys.AABB;

final class IronFarmGameTest {
    private static final Gson JSON = new GsonBuilder().serializeNulls().create();
    private static final org.slf4j.Logger LOGGER = com.mojang.logging.LogUtils.getLogger();

    private record Actor(String kind, double[] pos) {}
    private record Specimen(List<ArbiterGameTest.BlockSpec> blocks, List<Actor> actors, String template,
                            List<int[]> outlets, int[] clock, int[] shutter, int[] size, int[] resumePressurePlate) {}
    private record Trial(String id, String layout, int[] origin) {}
    private record Suite(String name, int ticks, int stockEvery, long startDay,
                         List<Trial> trials, Map<String, Specimen> specimens) {}

    private static final class Arena {
        final ServerLevel world;
        final Trial trial;
        final BlockPos origin;
        final Specimen spec;
        final AABB region;
        final List<BlockPos> outlets;
        final Set<UUID> knownGolems = new HashSet<>();
        final Map<UUID, Long> lastSleep = new HashMap<>();
        List<Villager> villagers = List.of();

        Arena(ServerLevel world, Trial trial, Specimen spec, Path assets) {
            this.world = world;
            this.trial = trial;
            this.spec = spec;
            origin = new BlockPos(trial.origin()[0], trial.origin()[1], trial.origin()[2]);
            outlets = spec.outlets().stream().map(p -> at(origin, p)).toList();
            region = new AABB(origin.getX() - 18, origin.getY() - 64, origin.getZ() - 18,
                origin.getX() + spec.size()[0] + 18, origin.getY() + spec.size()[1] + 18, origin.getZ() + spec.size()[2] + 18);
            if (spec.template() != null) {
                loadTemplate(assets.resolve(spec.template()));
            } else {
                ArbiterGameTest.place(world, origin, spec.blocks());
                for (Actor actor : spec.actors()) {
                    double[] position = actor.pos();
                    var entity = switch (actor.kind()) {
                        case "villager" -> EntityType.VILLAGER.create(world);
                        case "zombie" -> EntityType.ZOMBIE.create(world);
                        default -> throw new IllegalArgumentException("Unknown actor " + actor.kind());
                    };
                    entity.moveTo(origin.getX() + position[0], origin.getY() + position[1], origin.getZ() + position[2], 0, 0);
                    entity.setPersistenceRequired();
                    if (!world.addFreshEntity(entity)) {
                        throw new IllegalStateException("Actor creation failed in " + trial.id());
                    }
                }
            }
        }

        private void loadTemplate(Path path) {
            try {
                CompoundTag data = NbtIo.readCompressed(path.toFile());
                boolean preserveClockItem = data.contains("Regions");
                if (preserveClockItem) {
                    data = unpackLitematic(data);
                }
                var nbtActors = data.getList("entities", Tag.TAG_COMPOUND);
                List<CompoundTag> mountedActors = new ArrayList<>();
                for (int index = nbtActors.size() - 1; index >= 0; index--) {
                    var entry = nbtActors.getCompound(index);
                    var entity = entry.getCompound("nbt");
                    String id = entity.getString("id");
                    if (id.equals("minecraft:iron_golem") || id.equals("minecraft:item") && !preserveClockItem) {
                        nbtActors.remove(index);
                    } else {
                        freshIdentity(entity);
                        if (entity.contains("Passengers")) {
                            // StructureTemplate's EntityType.create does not restore nested riders.
                            mountedActors.add(entry);
                            nbtActors.remove(index);
                        }
                    }
                }
                var blocks = data.getList("blocks", Tag.TAG_COMPOUND);
                var palette = data.getList("palette", Tag.TAG_COMPOUND);
                for (int index = 0; index < blocks.size(); index++) {
                    var block = blocks.getCompound(index);
                    String kind = palette.getCompound(block.getInt("state")).getString("Name");
                    if (Set.of("minecraft:hopper", "minecraft:chest", "minecraft:barrel").contains(kind)) {
                        block.getCompound("nbt").remove("Items");
                    }
                }
                StructureTemplate template = new StructureTemplate();
                template.load(world.registryAccess().lookupOrThrow(Registries.BLOCK), data);
                for (int x = origin.getX() >> 4; x <= (origin.getX() + template.getSize().getX()) >> 4; x++) {
                    for (int z = origin.getZ() >> 4; z <= (origin.getZ() + template.getSize().getZ()) >> 4; z++) {
                        world.setChunkForced(x, z, true);
                    }
                }
                if (!template.placeInWorld(world, origin, origin, new StructurePlaceSettings(), world.getRandom(), 3)) {
                    throw new IllegalStateException("Template load failed: " + trial.id());
                }
                for (CompoundTag entry : mountedActors) {
                    ListTag local = entry.getList("pos", Tag.TAG_DOUBLE);
                    double x = origin.getX() + local.getDouble(0);
                    double y = origin.getY() + local.getDouble(1);
                    double z = origin.getZ() + local.getDouble(2);
                    var mount = EntityType.loadEntityRecursive(entry.getCompound("nbt"), world, entity -> {
                        entity.moveTo(x, y, z, entity.getYRot(), entity.getXRot());
                        return entity;
                    });
                    if (mount == null || mount.getPassengers().isEmpty()) {
                        throw new IllegalStateException("Published vehicle and passenger were not restored in " + trial.id());
                    }
                    world.addFreshEntityWithPassengers(mount);
                }
                if (spec.resumePressurePlate() != null) {
                    var position = at(origin, spec.resumePressurePlate());
                    var state = world.getBlockState(position);
                    if (!state.is(Blocks.OAK_PRESSURE_PLATE) || !state.getValue(BlockStateProperties.POWERED)) {
                        throw new IllegalStateException("Archived item clock plate was not restored in " + trial.id());
                    }
                    // A schematic carries the pressed state, but no pending plate recheck.
                    // Resume the native recheck while the archived item is still on the plate.
                    world.scheduleTick(position, state.getBlock(), 20);
                }
            } catch (IOException error) {
                throw new UncheckedIOException(error);
            }
        }

        void initialize() {
            villagers = world.getEntitiesOfClass(Villager.class, region).stream()
                .sorted(Comparator.<Villager>comparingDouble(Villager::getX).thenComparingDouble(Villager::getY)).toList();
        }

        void motion(int tick, List<Object> trace) {
            for (int index = 0; index < villagers.size(); index++) {
                Villager villager = villagers.get(index);
                long slept = villager.getBrain().getMemory(MemoryModuleType.LAST_SLEPT).orElse(-1L);
                if (slept >= 0 && lastSleep.getOrDefault(villager.getUUID(), -1L) != slept) {
                    lastSleep.put(villager.getUUID(), slept);
                    trace.add(Map.of("type", "sleep", "trial", trial.id(), "tick", tick, "villager", index,
                        "lastSlept", slept, "sleeping", villager.isSleeping(), "day", world.getDayTime()));
                }
            }
            for (IronGolem golem : world.getEntitiesOfClass(IronGolem.class, region)) {
                if (knownGolems.add(golem.getUUID())) {
                    trace.add(Map.of("type", "birth", "trial", trial.id(), "tick", tick,
                        "pos", List.of(golem.getX() - origin.getX(), golem.getY() - origin.getY(), golem.getZ() - origin.getZ())));
                }
            }
        }

        Map<String, Object> stock(int tick) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("type", "stock");
            row.put("trial", trial.id());
            row.put("tick", tick);
            row.put("day", world.getDayTime());
            row.put("worldTick", world.getGameTime());
            row.put("villagers", villagers.stream().filter(Villager::isAlive).count());
            row.put("zombies", world.getEntitiesOfClass(Zombie.class, region, Zombie::isAlive).size());
            row.put("looking", villagers.stream().map(v -> world.getEntitiesOfClass(Zombie.class, region).stream().anyMatch(v::hasLineOfSight)).toList());
            row.put("iron", outlets.stream().mapToInt(p -> count(world, p)).sum());
            row.put("liveGolems", world.getEntitiesOfClass(IronGolem.class, region, IronGolem::isAlive).size());
            row.put("golemPositions", world.getEntitiesOfClass(IronGolem.class, region, IronGolem::isAlive).stream()
                .map(g -> List.of(g.getX() - origin.getX(), g.getY() - origin.getY(), g.getZ() - origin.getZ())).toList());
            var loose = world.getEntitiesOfClass(ItemEntity.class, region, e -> e.getItem().is(Items.IRON_INGOT));
            row.put("looseIron", loose.stream().mapToInt(entity -> entity.getItem().getCount()).sum());
            row.put("looseIronPositions", loose.stream().map(item -> List.of(item.getX() - origin.getX(),
                item.getY() - origin.getY(), item.getZ() - origin.getZ(), item.getItem().getCount())).toList());
            if (spec.clock() != null) {
                row.put("signal", world.getBlockState(at(origin, spec.clock())).getValue(BlockStateProperties.POWER));
                row.put("covered", world.getBlockState(at(origin, spec.shutter())).getValue(BlockStateProperties.OPEN));
            }
            if (spec.resumePressurePlate() != null) {
                var plate = world.getBlockState(at(origin, spec.resumePressurePlate()));
                row.put("clockPlatePowered", plate.getValue(BlockStateProperties.POWERED));
            }
            return row;
        }
    }

    static void replay(GameTestHelper test, JsonObject document, Path trace, String fixtureHash) {
        Suite suite = JSON.fromJson(document, Suite.class);
        ServerLevel world = test.getLevel();
        world.getGameRules().getRule(GameRules.RULE_DAYLIGHT).set(true, world.getServer());
        world.setDayTime(suite.startDay() - 180);
        var arenas = suite.trials().stream().map(t -> new Arena(world, t, suite.specimens().get(t.layout()), trace.getParent())).toList();
        List<Object> rows = new ArrayList<>();
        long[] start = new long[1];
        test.startSequence().thenExecuteAfter(180, () -> {
            start[0] = test.getTick();
            for (Arena arena : arenas) {
                arena.initialize();
            }
            rows.add(Map.of("type", "header", "design", suite.name(), "game", SharedConstants.getCurrentVersion().getName(),
                "fixtureSha256", fixtureHash, "mods", FabricLoader.getInstance().getAllMods().stream().collect(Collectors.toMap(
                    mod -> mod.getMetadata().getId(), mod -> mod.getMetadata().getVersion().getFriendlyString())),
                "worldSeed", world.getSeed(), "naturalMobSpawning", world.getGameRules().getBoolean(GameRules.RULE_DOMOBSPAWNING),
                "weatherCycle", world.getGameRules().getBoolean(GameRules.RULE_WEATHER_CYCLE), "daylightCycle", true));
        }).thenExecuteFor(suite.ticks() + 1, () -> {
            int elapsed = Math.toIntExact(test.getTick() - start[0]);
            for (Arena arena : arenas) {
                if (elapsed % 8 == 0) {
                    arena.motion(elapsed, rows);
                }
                if (elapsed % suite.stockEvery() == 0 || elapsed == suite.ticks()) {
                    rows.add(arena.stock(elapsed));
                }
            }
            if (elapsed % 7200 == 0) {
                LOGGER.info("MCE iron farm benchmark {} / {} game ticks", elapsed, suite.ticks());
            }
        }).thenExecute(() -> {
            try {
                Files.write(trace, rows.stream().map(JSON::toJson).toList());
            } catch (IOException error) {
                throw new UncheckedIOException(error);
            }
        }).thenSucceed();
    }

    private static BlockPos at(BlockPos origin, int[] p) {
        return origin.offset(p[0], p[1], p[2]);
    }

    private static void freshIdentity(CompoundTag actor) {
        actor.remove("UUID");
        if (actor.getString("id").equals("minecraft:villager")) {
            for (String key : List.of("Brain", "SleepingX", "SleepingY", "SleepingZ", "Pose")) {
                actor.remove(key);
            }
        }
        for (Tag child : actor.getList("Passengers", Tag.TAG_COMPOUND)) {
            freshIdentity((CompoundTag) child);
        }
    }

    private static ListTag ints(int... values) {
        var result = new ListTag();
        for (int value : values) result.add(IntTag.valueOf(value));
        return result;
    }

    private static CompoundTag unpackLitematic(CompoundTag data) {
        var regions = data.getCompound("Regions");
        if (regions.size() != 1) throw new IllegalArgumentException("Expected one archived litematic region");
        var region = regions.getCompound(regions.getAllKeys().iterator().next());
        var size = region.getCompound("Size");
        int width = Math.abs(size.getInt("x")), height = Math.abs(size.getInt("y")), depth = Math.abs(size.getInt("z"));
        var palette = region.getList("BlockStatePalette", Tag.TAG_COMPOUND);
        long[] words = region.getLongArray("BlockStates");
        int bits = Math.max(2, 32 - Integer.numberOfLeadingZeros(palette.size() - 1));
        long mask = (1L << bits) - 1;
        Map<BlockPos, CompoundTag> tileEntities = new HashMap<>();
        for (Tag raw : region.getList("TileEntities", Tag.TAG_COMPOUND)) {
            var tile = (CompoundTag) raw;
            tileEntities.put(new BlockPos(tile.getInt("x"), tile.getInt("y"), tile.getInt("z")), tile);
        }
        var blocks = new ListTag();
        for (int index = 0; index < width * height * depth; index++) {
            int bit = index * bits, slot = bit / 64, shift = bit % 64;
            long value = words[slot] >>> shift;
            if (shift + bits > 64) value |= words[slot + 1] << (64 - shift);
            int state = (int) (value & mask);
            if (palette.getCompound(state).getString("Name").equals("minecraft:air")) continue;
            var pos = new BlockPos(index % width, index / (width * depth), index / width % depth);
            var block = new CompoundTag();
            block.putInt("state", state);
            block.put("pos", ints(pos.getX(), pos.getY(), pos.getZ()));
            if (tileEntities.containsKey(pos)) block.put("nbt", tileEntities.get(pos));
            blocks.add(block);
        }
        var entities = new ListTag();
        for (Tag raw : region.getList("Entities", Tag.TAG_COMPOUND)) {
            var actor = (CompoundTag) raw;
            var pos = actor.getList("Pos", Tag.TAG_DOUBLE);
            double x = pos.getDouble(0) + (size.getInt("x") < 0 ? width - 1 : 0);
            double y = pos.getDouble(1) + (size.getInt("y") < 0 ? height - 1 : 0);
            double z = pos.getDouble(2) + (size.getInt("z") < 0 ? depth - 1 : 0);
            var coordinates = new ListTag();
            for (double value : new double[] {x, y, z}) coordinates.add(DoubleTag.valueOf(value));
            var entity = new CompoundTag();
            entity.put("pos", coordinates);
            entity.put("blockPos", ints((int) Math.floor(x), (int) Math.floor(y), (int) Math.floor(z)));
            entity.put("nbt", actor);
            entities.add(entity);
        }
        var template = new CompoundTag();
        template.put("size", ints(width, height, depth));
        template.put("palette", palette);
        template.put("blocks", blocks);
        template.put("entities", entities);
        return template;
    }

    private static int count(ServerLevel world, BlockPos pos) {
        if (!(world.getBlockEntity(pos) instanceof Container container)) {
            throw new IllegalStateException("Missing iron outlet " + pos);
        }
        int total = 0;
        for (int slot = 0; slot < container.getContainerSize(); slot++) {
            var stack = container.getItem(slot);
            if (stack.is(Items.IRON_INGOT)) {
                total += stack.getCount();
            }
        }
        return total;
    }
}
