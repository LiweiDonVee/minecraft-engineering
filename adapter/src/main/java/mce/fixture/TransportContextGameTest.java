package mce.fixture;

import com.google.gson.Gson;
import com.google.gson.JsonObject;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.stream.Collectors;
import net.fabricmc.loader.api.FabricLoader;
import net.minecraft.SharedConstants;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.ResourceKey;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.tags.FluidTags;
import net.minecraft.world.Container;
import net.minecraft.world.SimpleContainer;
import net.minecraft.world.entity.item.ItemEntity;
import net.minecraft.world.inventory.AbstractContainerMenu;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.state.properties.BlockStateProperties;
import net.minecraft.world.phys.AABB;
import net.minecraft.world.phys.Vec3;

final class TransportContextGameTest {
    private static final Gson JSON = new Gson();
    private static final int FLOW_SETTLE_TICKS = 80;
    private static final int CHUNK_WARMUP_LIMIT = 2_000;

    private record Lane(String id, List<ArbiterGameTest.BlockSpec> blocks, int[] output,
                        int[] inventory, int[] input, int[] driver, int[] power,
                        int[] source, double[] spawn) {}
    private record Filter(String item, int[] counts) {}
    private record Suite(String name, List<String> dimensions, int items, int ticks, int pushTick,
                         List<Lane> lanes, List<Filter> filterThresholds) {}
    private record Arena(ServerLevel world, BlockPos origin, Lane lane, String id,
                         List<BlockPos> blocks, AABB bounds) {}

    static void replay(GameTestHelper test, JsonObject doc, Path tracePath, String fixtureHash) {
        Suite suite = JSON.fromJson(doc, Suite.class);
        List<Object> trace = new ArrayList<>();
        trace.add(Map.of("type", "header", "design", suite.name(), "fixtureSha256", fixtureHash,
            "game", SharedConstants.getCurrentVersion().getName(), "java", System.getProperty("java.runtime.version"),
            "mods", FabricLoader.getInstance().getAllMods().stream().collect(Collectors.toMap(
                mod -> mod.getMetadata().getId(), mod -> mod.getMetadata().getVersion().getFriendlyString()))));
        List<Arena> arenas = new ArrayList<>();
        for (String dimension : suite.dimensions()) {
            var key = ResourceKey.create(Registries.DIMENSION, new ResourceLocation(dimension));
            ServerLevel level = Objects.requireNonNull(test.getLevel().getServer().getLevel(key),
                "GameTest has no " + dimension);
            for (int lane = 0; lane < suite.lanes().size(); lane++) {
                BlockPos origin = new BlockPos(128, 192, 32 + 20 * lane);
                arenas.add(place(level, origin, suite.lanes().get(lane), trace));
            }
        }
        for (Filter filter : suite.filterThresholds()) {
            Item item = BuiltInRegistries.ITEM.getOptional(new ResourceLocation(filter.item())).orElseThrow();
            List<Integer> signals = new ArrayList<>();
            for (int count : filter.counts()) {
                var contents = new SimpleContainer(new ItemStack(item, count), new ItemStack(Items.PAPER),
                    new ItemStack(Items.PAPER), new ItemStack(Items.PAPER), new ItemStack(Items.PAPER));
                signals.add(AbstractContainerMenu.getRedstoneSignalFromContainer(contents));
            }
            trace.add(Map.of("type", "filter", "item", filter.item(), "counts", filter.counts(),
                "maximum_stack_size", item.getMaxStackSize(), "signal", signals));
        }
        long[] measurementStart = new long[1];
        test.startSequence().thenWaitUntil(() -> {
            if (test.getTick() >= CHUNK_WARMUP_LIMIT) {
                throw new IllegalStateException("Transport chunks did not enter entity ticking before the warm-up budget");
            }
            for (Arena arena : arenas) {
                test.assertTrue(arena.blocks().stream().allMatch(arena.world()::isPositionEntityTicking),
                    "Waiting for entity ticking in " + arena.id());
            }
        }).thenExecute(() -> {
            trace.add(Map.of("type", "warmup", "gameTestTick", test.getTick(), "allLanesEntityTicking", true));
            for (Arena arena : arenas) {
                if (arena.lane().source() != null) {
                    container(arena.world(), at(arena.origin(), arena.lane().driver()))
                        .setItem(0, new ItemStack(Items.WATER_BUCKET));
                    power(arena);
                }
            }
        }).thenExecuteAfter(FLOW_SETTLE_TICKS, () -> measurementStart[0] = test.getTick())
        .thenExecuteFor(suite.ticks() + 1, () -> {
            int tick = Math.toIntExact(test.getTick() - measurementStart[0]);
            for (Arena arena : arenas) {
                observe(arena, suite, trace, tick);
            }
        }).thenExecute(() -> {
            try {
                Files.write(tracePath, trace.stream().map(JSON::toJson).toList());
            } catch (IOException error) {
                throw new UncheckedIOException(error);
            }
        }).thenSucceed();
    }

    private static Arena place(ServerLevel world, BlockPos origin, Lane lane, List<Object> trace) {
        ArbiterGameTest.place(world, origin, lane.blocks());
        String dimension = world.dimension().location().toString();
        String id = dimension + "/" + lane.id();
        trace.add(Map.of("type", "lane", "id", id, "dimension", dimension, "lane", lane.id(),
            "ultraWarm", world.dimensionType().ultraWarm(),
            "origin", new int[] {origin.getX(), origin.getY(), origin.getZ()}));
        List<BlockPos> blockPositions = lane.blocks().stream().map(block -> at(origin, block.pos())).toList();
        AABB bounds = new AABB(origin.offset(-3, -8, -3), origin.offset(14, 8, 4));
        return new Arena(world, origin, lane, id, blockPositions, bounds);
    }

    private static void observe(Arena arena, Suite suite, List<Object> trace, int tick) {
        Lane lane = arena.lane();
        ServerLevel world = arena.world();
        BlockPos origin = arena.origin();
        if (tick == 0) {
            ItemStack batch = new ItemStack(Items.COBBLESTONE, suite.items());
            if (lane.input() != null) {
                container(world, at(origin, lane.input())).setItem(0, batch);
            } else {
                double[] spawn = lane.spawn();
                ItemEntity item = new ItemEntity(world, origin.getX() + spawn[0], origin.getY() + spawn[1],
                    origin.getZ() + spawn[2], batch);
                item.setDeltaMovement(Vec3.ZERO);
                if (!world.addFreshEntity(item)) {
                    throw new IllegalStateException("Could not place the cargo for " + arena.id());
                }
            }
        }
        List<ItemEntity> loose = world.getEntitiesOfClass(ItemEntity.class, arena.bounds(),
            entity -> entity.getItem().is(Items.COBBLESTONE));
        Map<String, Object> row = new LinkedHashMap<>();
        row.put("type", "sample");
        row.put("id", arena.id());
        row.put("tick", tick);
        row.put("worldTick", world.getGameTime());
        row.put("delivered", count(container(world, at(origin, lane.output())), Items.COBBLESTONE));
        row.put("stock", count(container(world, at(origin, lane.inventory())), Items.COBBLESTONE));
        row.put("ground", loose.stream().mapToInt(entity -> entity.getItem().getCount()).sum());
        if (!loose.isEmpty()) {
            row.put("itemX", loose.get(0).getX() - origin.getX());
        }
        row.put("water", lane.source() != null && world.getFluidState(at(origin, lane.source())).is(FluidTags.WATER));
        row.put("emptyBucket", lane.source() != null
            && count(container(world, at(origin, lane.driver())), Items.BUCKET) == 1);
        row.put("extended", "ice_push".equals(lane.id()) && world.getBlockState(at(origin, lane.driver()))
            .getValue(BlockStateProperties.EXTENDED));
        trace.add(row);
        if ("ice_push".equals(lane.id()) && tick == suite.pushTick()) {
            power(arena);
        }
    }

    private static void power(Arena arena) {
        arena.world().setBlockAndUpdate(at(arena.origin(), arena.lane().power()), Blocks.REDSTONE_BLOCK.defaultBlockState());
    }

    private static int count(Container container, Item item) {
        int total = 0;
        for (int index = 0; index < container.getContainerSize(); index++) {
            ItemStack stack = container.getItem(index);
            if (stack.is(item)) {
                total += stack.getCount();
            }
        }
        return total;
    }

    private static Container container(ServerLevel world, BlockPos pos) {
        if (!(world.getBlockEntity(pos) instanceof Container container)) {
            throw new IllegalStateException("Missing container at " + pos);
        }
        return container;
    }

    private static BlockPos at(BlockPos origin, int[] pos) {
        return origin.offset(pos[0], pos[1], pos[2]);
    }
}
