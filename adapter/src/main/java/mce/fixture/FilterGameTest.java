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
import java.util.TreeMap;
import java.util.stream.Collectors;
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
import net.minecraft.world.level.block.entity.ComparatorBlockEntity;
import net.minecraft.world.level.block.state.properties.BlockStateProperties;

final class FilterGameTest {
    private static final Gson JSON = new Gson();

    private record Rig(String id, String target, int wire, int preload, int targetCapacity, List<String> fillers,
                       List<ArbiterGameTest.BlockSpec> blocks) {}
    private record Events(int foreign, int one, int fill) {}
    private record Suite(String name, List<Rig> rigs, Events events, int ticks, String foreign, String marker) {}

    private record Cell(ServerLevel level, BlockPos origin, Rig rig, Item target, Item foreign, Item marker) {
        void load(List<Object> trace) {
            Map<String, Integer> stackCaps = new TreeMap<>();
            for (int lane = 0; lane < 2; lane++) {
                Container filter = at(0, 2, lane);
                var stack = new ItemStack(target, rig.preload());
                filter.setItem(0, stack);
                stackCaps.put(rig.target(), stack.getMaxStackSize());
                for (int i = 0; i < rig.fillers().size(); i++) {
                    String id = rig.fillers().get(i);
                    var filler = new ItemStack(item(id));
                    filter.setItem(i + 1, filler);
                    stackCaps.put(id, filler.getMaxStackSize());
                }
                filter.setChanged();
                at(rig.wire() + 2, 0, lane).setItem(0, new ItemStack(marker));
            }
            trace.add(Map.of("type", "setup", "id", rig.id(), "stackCaps", stackCaps,
                "origin", List.of(origin.getX(), origin.getY(), origin.getZ())));
        }

        void observe(int tick, Events events, List<Object> trace) {
            Container inlet = at(0, 3, 0);
            if (tick == events.foreign()) {
                inlet.setItem(0, new ItemStack(foreign));
            } else if (tick == events.one()) {
                inlet.setItem(1, new ItemStack(target));
            } else if (tick == events.fill()) {
                if (!inlet.getItem(1).isEmpty()) {
                    throw new IllegalStateException("The one-item trial did not empty the inlet " + rig.id());
                }
                // One extra item proves that the target slot stopped accepting because it was full.
                inlet.setItem(1, new ItemStack(target, rig.targetCapacity() - rig.preload()));
            }
            var targets = new ArrayList<Integer>();
            var fills = new ArrayList<List<List<Object>>>();
            var comparators = new ArrayList<Integer>();
            var endpoints = new ArrayList<Integer>();
            var held = new ArrayList<Integer>();
            var received = new ArrayList<Integer>();
            for (int lane = 0; lane < 2; lane++) {
                Container filter = at(0, 2, lane);
                targets.add(count(filter, target));
                var fillerSlots = new ArrayList<List<Object>>();
                for (int slot = 1; slot < filter.getContainerSize(); slot++) {
                    var stack = filter.getItem(slot);
                    fillerSlots.add(List.of(BuiltInRegistries.ITEM.getKey(stack.getItem()).toString(), stack.getCount()));
                }
                fills.add(fillerSlots);
                var comparator = level.getBlockEntity(origin.offset(1, 2, lane));
                if (!(comparator instanceof ComparatorBlockEntity sensor)) {
                    throw new IllegalStateException("Missing comparator in " + rig.id());
                }
                comparators.add(sensor.getOutputSignal());
                endpoints.add(level.getBlockState(origin.offset(rig.wire() + 1, 2, lane)).getValue(BlockStateProperties.POWER));
                held.add(count(at(rig.wire() + 2, 0, lane), marker));
                received.add(count(at(rig.wire() + 2, -1, lane), marker));
            }
            var row = new LinkedHashMap<String, Object>();
            row.put("type", "sample");
            row.put("id", rig.id());
            row.put("tick", tick);
            row.put("worldTick", level.getGameTime());
            row.put("target", targets);
            row.put("fills", fills);
            row.put("inletTarget", count(inlet, target));
            row.put("inletForeign", count(inlet, foreign));
            row.put("comparator", comparators);
            row.put("endpoint", endpoints);
            row.put("witnessHeld", held);
            row.put("witnessOut", received);
            trace.add(row);
        }

        private Container at(int x, int y, int z) {
            var position = origin.offset(x, y, z);
            if (!(level.getBlockEntity(position) instanceof Container container)) {
                throw new IllegalStateException("Missing container in " + rig.id() + " at " + position);
            }
            return container;
        }
    }

    static void replay(GameTestHelper test, JsonObject document, Path output, String fixtureHash) {
        var suite = JSON.fromJson(document, Suite.class);
        var world = test.getLevel();
        var cells = new ArrayList<Cell>();
        int originX = 98;
        for (Rig rig : suite.rigs()) {
            var origin = new BlockPos(originX, 96, 98);
            ArbiterGameTest.place(world, origin, rig.blocks());
            cells.add(new Cell(world, origin, rig, item(rig.target()), item(suite.foreign()), item(suite.marker())));
            originX += 32;
        }
        List<Object> trace = new ArrayList<>();
        trace.add(Map.of("type", "header", "design", suite.name(), "fixtureSha256", fixtureHash,
            "game", SharedConstants.getCurrentVersion().getName(), "phase", "sample after any inlet stimulus",
            "mods", FabricLoader.getInstance().getAllMods().stream().collect(Collectors.toMap(
                mod -> mod.getMetadata().getId(), mod -> mod.getMetadata().getVersion().getFriendlyString()))));
        long[] start = new long[1];
        test.startSequence().thenExecuteAfter(40, () -> {
            start[0] = test.getTick();
            cells.forEach(cell -> cell.load(trace));
        }).thenExecuteFor(suite.ticks() + 1, () -> {
            int tick = Math.toIntExact(test.getTick() - start[0]);
            cells.forEach(cell -> cell.observe(tick, suite.events(), trace));
        }).thenExecute(() -> {
            try {
                Files.write(output, trace.stream().map(JSON::toJson).toList());
            } catch (IOException error) {
                throw new UncheckedIOException(error);
            }
        }).thenSucceed();
    }

    private static Item item(String id) {
        return BuiltInRegistries.ITEM.getOptional(new ResourceLocation(id))
            .orElseThrow(() -> new IllegalArgumentException("Unknown item " + id));
    }

    private static int count(Container container, Item item) {
        int total = 0;
        for (int slot = 0; slot < container.getContainerSize(); slot++) {
            var stack = container.getItem(slot);
            if (stack.is(item)) {
                total += stack.getCount();
            }
        }
        return total;
    }

    private FilterGameTest() {}
}
