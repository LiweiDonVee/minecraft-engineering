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
import java.util.stream.Collectors;
import java.util.stream.IntStream;
import net.fabricmc.loader.api.FabricLoader;
import net.minecraft.SharedConstants;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.Container;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.level.block.ChestBlock;
import net.minecraft.world.level.block.LeverBlock;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.level.block.state.properties.BlockStateProperties;
import net.minecraft.world.level.block.state.properties.Property;

final class ProductionGameTest {
    private static final Gson JSON = new Gson();

    private record BuildBlock(String id, int[] pos, String block, Map<String, String> states) {}
    private record Channel(String middle, int[] leverPos) {}
    private record Fault(int lane, int start_gt, int end_gt) {}
    private record Fixture(String name, int ticks, int quantity, int fuelPerPort, List<String> items,
                           List<BuildBlock> blocks, Map<String, int[]> containers, List<Channel> channels,
                           Map<String, List<String>> ports, Fault fault, List<Site> sites) {}
    private record Site(String mode, int[] origin) {}
    private record Snapshot(Map<String, List<Integer>> stock, List<Boolean> transferEnabled) {}

    private static final class Line {
        private final Fixture fixture;
        private final ServerLevel world;
        private final String mode;
        private final BlockPos origin;
        private final List<Item> items;
        private Snapshot previous;

        private Line(Fixture fixture, ServerLevel world, String mode, BlockPos origin) {
            this.fixture = fixture;
            this.world = world;
            this.mode = mode;
            this.origin = origin;
            this.items = fixture.items().stream().map(id -> BuiltInRegistries.ITEM.getOptional(new ResourceLocation(id))
                .orElseThrow(() -> new IllegalArgumentException("Unknown item " + id))).toList();
            var blocks = fixture.blocks().stream().map(b -> new ArbiterGameTest.BlockSpec(b.pos(), b.block(), b.states())).toList();
            ArbiterGameTest.place(world, origin, blocks);
        }

        private Container chest(String port) {
            var position = at(fixture.containers().get(fixture.ports().get(port).get(0)));
            var state = world.getBlockState(position);
            if (!(state.getBlock() instanceof ChestBlock block)) {
                throw new IllegalStateException("Missing chest at " + port);
            }
            var container = ChestBlock.getContainer(block, state, world, position, false);
            if (container == null || container.getContainerSize() != 27 * fixture.ports().get(port).size()) {
                throw new IllegalStateException("Chest inaccessible or not joined at " + port);
            }
            return container;
        }

        private void load(List<Object> trace) {
            Map<String, Object> placed = new LinkedHashMap<>();
            for (BuildBlock block : fixture.blocks()) {
                var state = world.getBlockState(at(block.pos()));
                var properties = new LinkedHashMap<String, String>();
                for (var property : state.getProperties()) {
                    properties.put(property.getName(), serializeProperty(state, property));
                }
                placed.put(block.id(), Map.of("block", BuiltInRegistries.BLOCK.getKey(state.getBlock()).toString(),
                    "properties", properties));
            }
            for (String port : fixture.ports().keySet()) {
                if (!chest(port).isEmpty()) {
                    throw new IllegalStateException("Initial chest was not empty: " + port);
                }
            }
            trace.add(Map.of("type", "placements", "mode", mode, "blocks", placed, "portsAccessible", true,
                "origin", List.of(origin.getX(), origin.getY(), origin.getZ())));
            chest("source").setItem(0, new ItemStack(items.get(0), fixture.quantity()));
            for (String port : List.of("fuelA", "fuelB")) {
                chest(port).setItem(0, new ItemStack(items.get(3), fixture.fuelPerPort()));
            }
        }

        private void observe(int tick, List<Object> trace) {
            var fault = fixture.fault();
            if (mode.startsWith("blocked") && (tick == fault.start_gt() || tick == fault.end_gt())) {
                var leverPos = at(fixture.channels().get(fault.lane()).leverPos());
                var state = world.getBlockState(leverPos);
                if (!(state.getBlock() instanceof LeverBlock lever)) {
                    throw new IllegalStateException("Fault input is not a lever at " + leverPos);
                }
                lever.pull(state, world, leverPos);
            }
            var stock = new LinkedHashMap<String, List<Integer>>();
            fixture.containers().forEach((id, position) -> stock.put(id, stock(at(position))));
            var enabled = fixture.channels().stream().map(channel -> world.getBlockState(at(fixture.containers().get(channel.middle())))
                .getValue(BlockStateProperties.ENABLED)).toList();
            var snapshot = new Snapshot(stock, enabled);
            if (!snapshot.equals(previous) || tick % 100 == 0 || tick == fixture.ticks()) {
                trace.add(Map.of("type", "sample", "mode", mode, "tick", tick, "worldTick", world.getGameTime(),
                    "stock", snapshot.stock(), "transferEnabled", snapshot.transferEnabled()));
            }
            previous = snapshot;
        }

        private List<Integer> stock(BlockPos position) {
            if (!(world.getBlockEntity(position) instanceof Container container)) {
                throw new IllegalStateException("Missing stock probe container at " + position);
            }
            int[] counts = new int[items.size() + 1];
            for (int slot = 0; slot < container.getContainerSize(); slot++) {
                var stack = container.getItem(slot);
                if (!stack.isEmpty()) {
                    int index = items.indexOf(stack.getItem());
                    counts[index < 0 ? items.size() : index] += stack.getCount();
                }
            }
            return IntStream.of(counts).boxed().toList();
        }

        private BlockPos at(int[] position) {
            return origin.offset(position[0], position[1], position[2]);
        }
    }

    static void replay(GameTestHelper test, JsonObject document, Path output, String fixtureHash) {
        var fixture = JSON.fromJson(document, Fixture.class);
        var world = test.getLevel();
        var sites = fixture.sites() == null
            ? List.of(new Site("normal", new int[] {98, 96, 98}), new Site("blocked", new int[] {162, 96, 98}))
            : fixture.sites();
        var lines = sites.stream().map(site -> {
            int[] position = site.origin();
            return new Line(fixture, world, site.mode(), new BlockPos(position[0], position[1], position[2]));
        }).toList();
        List<Object> trace = new ArrayList<>();
        trace.add(Map.of("type", "header", "design", fixture.name(), "game", SharedConstants.getCurrentVersion().getName(),
            "fixtureSha256", fixtureHash, "phase", "every game tick after any external input change; store changes and 100-tick checkpoints",
            "mods", FabricLoader.getInstance().getAllMods().stream().collect(Collectors.toMap(
                mod -> mod.getMetadata().getId(), mod -> mod.getMetadata().getVersion().getFriendlyString()))));
        long[] start = new long[1];
        test.startSequence().thenExecuteAfter(40, () -> {
            start[0] = test.getTick();
            lines.forEach(line -> line.load(trace));
        }).thenExecuteFor(fixture.ticks() + 1, () -> {
            int elapsed = Math.toIntExact(test.getTick() - start[0]);
            lines.forEach(line -> line.observe(elapsed, trace));
        }).thenExecute(() -> {
            try {
                Files.write(output, trace.stream().map(JSON::toJson).toList());
            } catch (IOException error) {
                throw new UncheckedIOException(error);
            }
        }).thenSucceed();
    }

    private static <T extends Comparable<T>> String serializeProperty(BlockState state, Property<T> property) {
        return property.getName(state.getValue(property));
    }

    private ProductionGameTest() {}
}
