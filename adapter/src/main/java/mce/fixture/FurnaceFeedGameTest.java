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
import net.fabricmc.loader.api.FabricLoader;
import net.minecraft.SharedConstants;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.Container;
import net.minecraft.world.entity.item.ItemEntity;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.entity.HopperBlockEntity;
import net.minecraft.world.level.block.state.properties.BlockStateProperties;
import net.minecraft.world.phys.AABB;

final class FurnaceFeedGameTest {
    private static final Gson JSON = new Gson();
    private static final double BOTTOM_Y = 1.125;
    private static final double PATH_Z = 0.5;
    private static final int PICKUP_Z = 3;
    private static final int HOPPER_INTERVAL = HopperBlockEntity.MOVE_ITEM_SPEED;

    private record Goal(int window_gt, Map<String, Integer> fuel_per_row) {}
    private record Inlet(int launch_period_gt) {}
    private record Fixture(int offered_pieces, Inlet inlet, Map<String, String> receiver_facing) {}
    private record Request(Goal goal, Fixture fixture) {}
    private record Probe(String id, String routing, String entryBlock, int feeders, boolean drainAfterLast,
                         Map<String, String> receiverFacing) {}
    private record Suite(String name, String phase, Request request, List<Probe> probes) {}
    private record Feeder(BlockPos source, BlockPos hopper, BlockPos catchment, int load, int startTick) {}
    private record Port(int[] hopper, String facing, int[] outlet, String outletBlock,
                        int[] furnace, String furnaceBlock) {}
    private record Scan(int[] min, int[] max) {}
    private record PatchApplication(String function, int[] target, Scan bounds) {}

    private static final class Rig {
        final ServerLevel world;
        final Probe probe;
        final BlockPos origin;
        final List<BlockPos> cells;
        final List<Feeder> feeders;
        final Request request;
        final AABB bounds;
        int crossed;
        double[] itemXBounds;
        boolean drainOpen;

        Rig(ServerLevel world, BlockPos origin, Probe probe, Request request) {
            this.world = world;
            this.probe = probe;
            this.origin = origin;
            this.request = request;
            List<ArbiterGameTest.BlockSpec> specs = new ArrayList<>(List.of(
                block(-1, 0, PICKUP_Z, "minecraft:furnace", Map.of("facing", "north")),
                block(2, 0, PICKUP_Z, "minecraft:furnace", Map.of("facing", "north")),
                block(0, 0, PICKUP_Z, "minecraft:hopper", Map.of("facing", receiverFacing("west"))),
                block(1, 0, PICKUP_Z, "minecraft:hopper", Map.of("facing", receiverFacing("east"))),
                block(0, 0, 0, "minecraft:stone", Map.of()),
                block(0, 1, 0, probe.entryBlock(), Map.of())));
            List<Feeder> feeds = new ArrayList<>();
            for (int i = 0; i < probe.feeders(); i++) {
                int z = 2 * i;
                specs.add(block(5, 1, z, "minecraft:barrel", Map.of()));
                specs.add(block(5, 0, z, "minecraft:hopper", Map.of("facing", "east")));
                specs.add(block(6, 0, z, "minecraft:barrel", Map.of()));
                int load = (request.fixture().offered_pieces() + probe.feeders() - 1 - i) / probe.feeders();
                feeds.add(new Feeder(origin.offset(5, 1, z), origin.offset(5, 0, z), origin.offset(6, 0, z),
                    load, i * HOPPER_INTERVAL / probe.feeders()));
            }
            feeders = List.copyOf(feeds);
            cells = specs.stream().map(spec -> origin.offset(spec.pos()[0], spec.pos()[1], spec.pos()[2])).toList();
            ArbiterGameTest.place(world, origin, specs);
            bounds = new AABB(origin.offset(-3, -2, -2), origin.offset(10, 6, 7));
            if ("west".equals(probe.routing()) || "east".equals(probe.routing()) || "gated".equals(probe.routing())) {
                openOnly(!"east".equals(probe.routing()));
            }
        }

        private String receiverFacing(String side) {
            var placed = request.fixture().receiver_facing();
            String original = placed == null ? side : placed.getOrDefault(side, side);
            var patch = probe.receiverFacing();
            return patch == null ? original : patch.getOrDefault(side, original);
        }

        private BlockPos hopper(int x) {
            return origin.offset(x, 0, PICKUP_Z);
        }

        private BlockPos furnace(int x) {
            return origin.offset(x == 0 ? -1 : 2, 0, PICKUP_Z);
        }

        private int[] local(BlockPos position) {
            BlockPos relative = position.subtract(origin);
            return new int[] {relative.getX(), relative.getY(), relative.getZ()};
        }

        private String blockId(BlockPos position) {
            return BuiltInRegistries.BLOCK.getKey(world.getBlockState(position).getBlock()).toString();
        }

        Port readPort(int x) {
            var receiver = hopper(x);
            var facing = world.getBlockState(receiver).getValue(BlockStateProperties.FACING_HOPPER);
            var outlet = receiver.relative(facing);
            var target = furnace(x);
            return new Port(local(receiver), facing.getName(), local(outlet), blockId(outlet),
                local(target), blockId(target));
        }

        private BlockPos lock(int x) {
            return origin.offset(x, 0, PICKUP_Z + 1);
        }

        private void setLock(int x, boolean locked) {
            var desired = locked ? Blocks.REDSTONE_BLOCK : Blocks.AIR;
            if (!world.getBlockState(lock(x)).is(desired)) {
                world.setBlockAndUpdate(lock(x), desired.defaultBlockState());
            }
        }

        private void openOnly(boolean west) {
            setLock(0, !west);
            setLock(1, west);
        }

        void startDirect() {
            int west = request.goal().fuel_per_row().get("west");
            int east = request.goal().fuel_per_row().get("east");
            container(world, hopper(0)).setItem(0, new ItemStack(Items.COAL, west));
            container(world, hopper(1)).setItem(0, new ItemStack(Items.COAL, east));
            crossed = west + east;
        }

        void update(int tick) {
            if ("direct".equals(probe.routing())) {
                if (tick == 0) {
                    startDirect();
                }
                return;
            }
            if (feeders.isEmpty()) {
                int period = request.fixture().inlet().launch_period_gt();
                if (crossed < request.fixture().offered_pieces() && tick % period == 0) {
                    if ("inlet".equals(probe.routing())) {
                        crossed++;
                    } else {
                        release();
                    }
                }
                return;
            }
            for (Feeder feeder : feeders) {
                if (feeder.startTick() == tick) {
                    container(world, feeder.source()).setItem(0, new ItemStack(Items.COAL, feeder.load()));
                }
            }
            if ("inlet".equals(probe.routing())) {
                crossed = feeders.stream().mapToInt(feed -> coal(world, feed.catchment())).sum();
                return;
            }
            for (Feeder feeder : feeders) {
                Container catchment = container(world, feeder.catchment());
                while (catchment.getItem(0).is(Items.COAL)) {
                    catchment.removeItem(0, 1);
                    release();
                }
            }
        }

        private void release() {
            if ("gated".equals(probe.routing())) {
                int west = request.goal().fuel_per_row().get("west");
                int all = west + request.goal().fuel_per_row().get("east");
                int before = (crossed * west + all - 1) / all;
                int after = ((crossed + 1) * west + all - 1) / all;
                openOnly(after > before);
            }
            ItemEntity item = HopperAlignmentGameTest.moveItem(world, origin, new ItemStack(Items.COAL),
                1.0, BOTTOM_Y, PATH_Z, PICKUP_Z);
            if (itemXBounds == null) {
                AABB box = item.getBoundingBox();
                itemXBounds = new double[] {box.minX - origin.getX(), box.maxX - origin.getX()};
            }
            crossed++;
        }

        Map<String, Object> sample(int tick) {
            boolean direct = "direct".equals(probe.routing());
            int offered = direct ? request.goal().fuel_per_row().values().stream().mapToInt(Integer::intValue).sum()
                : request.fixture().offered_pieces();
            int source = direct ? 0 : offered - crossed;
            int catchment = 0;
            if (!direct && !feeders.isEmpty()) {
                source = 0;
                for (Feeder feed : feeders) {
                    source += tick < feed.startTick() ? feed.load() : coal(world, feed.source());
                    source += coal(world, feed.hopper());
                    catchment += coal(world, feed.catchment());
                }
            } else if ("inlet".equals(probe.routing())) {
                catchment = crossed;
            }
            int loose = world.getEntitiesOfClass(ItemEntity.class, bounds, item -> item.getItem().is(Items.COAL))
                .stream().mapToInt(item -> item.getItem().getCount()).sum();
            if (probe.drainAfterLast() && !drainOpen && crossed == offered && loose == 0) {
                setLock(0, false);
                setLock(1, false);
                drainOpen = true;
            }
            int westBuffered = coal(world, hopper(0));
            int eastBuffered = coal(world, hopper(1));
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("type", "sample");
            row.put("id", probe.id());
            row.put("tick", tick);
            row.put("worldTick", world.getGameTime());
            row.put("offered", offered);
            row.put("crossed", crossed);
            row.put("sourceRemaining", source);
            row.put("inTransit", loose + westBuffered + eastBuffered + catchment);
            row.put("pickupBuffered", Map.of("west", westBuffered, "east", eastBuffered));
            row.put("loose", loose);
            row.put("drainOpen", drainOpen);
            row.put("fuel", Map.of("west", fuel(world, furnace(0)), "east", fuel(world, furnace(1))));
            row.put("enabled", Map.of("west", world.getBlockState(hopper(0)).getValue(BlockStateProperties.ENABLED),
                "east", world.getBlockState(hopper(1)).getValue(BlockStateProperties.ENABLED)));
            row.put("feeders", feeders.size());
            if (itemXBounds != null) {
                row.put("itemXBounds", itemXBounds);
            }
            return row;
        }
    }

    static void replay(GameTestHelper test, JsonObject document, Path tracePath, String fixtureHash) {
        var suite = JSON.fromJson(document, Suite.class);
        var application = JSON.fromJson(document.get("application"), PatchApplication.class);
        var world = test.getLevel();
        List<Object> trace = new ArrayList<>();
        trace.add(Map.of("type", "header", "phase", suite.phase(), "design", suite.name(), "fixtureSha256", fixtureHash,
            "game", SharedConstants.getCurrentVersion().getName(), "dimension", world.dimension().location().toString(),
            "java", System.getProperty("java.runtime.version"), "hopperTransferGt", HOPPER_INTERVAL,
            "mods", FabricLoader.getInstance().getAllMods().stream().collect(Collectors.toMap(
                mod -> mod.getMetadata().getId(), mod -> mod.getMetadata().getVersion().getFriendlyString()))));
        if ("diagnosis".equals(suite.phase())) {
            var shapes = new LinkedHashMap<>(HopperAlignmentGameTest.catalog(BOTTOM_Y, PATH_Z));
            shapes.put("receiverX", Map.of("west", 0, "east", 1));
            trace.add(shapes);
        }
        List<Rig> rigs = new ArrayList<>();
        for (int i = 0; i < suite.probes().size(); i++) {
            var origin = new BlockPos(98 + 16 * (i % 4), 192, 98 + 16 * (i / 4));
            rigs.add(new Rig(world, origin, suite.probes().get(i), suite.request()));
        }
        long[] start = new long[1];
        int duration = suite.request().goal().window_gt();
        test.startSequence().thenWaitUntil(() -> {
            if (test.getTick() > 2_000) {
                throw new IllegalStateException("Fuel probe chunks did not enter entity ticking.");
            }
            for (Rig rig : rigs) {
                test.assertTrue(rig.cells.stream().allMatch(world::isPositionEntityTicking), "Waiting for " + rig.probe.id());
            }
        }).thenExecuteAfter(12, () -> {
            trace.add(Map.of("type", "ready", "allRigsTicking", true, "gameTestTick", test.getTick()));
            if (application != null) {
                trace.add(applyPatch(rigs.get(0), application));
            }
            for (Rig rig : rigs) {
                trace.add(Map.of("type", "receiver_ports", "id", rig.probe.id(),
                    "ports", Map.of("west", rig.readPort(0), "east", rig.readPort(1))));
            }
            start[0] = test.getTick();
        }).thenExecuteFor(duration + 1, () -> {
            int tick = Math.toIntExact(test.getTick() - start[0]);
            for (Rig rig : rigs) {
                rig.update(tick);
                trace.add(rig.sample(tick));
            }
        }).thenExecute(() -> {
            try {
                Files.write(tracePath, trace.stream().map(JSON::toJson).toList());
            } catch (IOException error) {
                throw new UncheckedIOException(error);
            }
        }).thenSucceed();
    }

    private static Map<String, Object> applyPatch(Rig rig, PatchApplication application) {
        ServerLevel world = rig.world;
        BlockPos target = rig.origin.offset(application.target()[0], application.target()[1], application.target()[2]);
        var server = world.getServer();
        var commands = server.getCommands();
        var source = server.createCommandSourceStack().withLevel(world).withSuppressedOutput();
        String command = "execute positioned " + rig.origin.getX() + " " + rig.origin.getY() + " " + rig.origin.getZ()
            + " run function " + application.function();
        boolean functionLoaded = server.getFunctions().get(new ResourceLocation(application.function())).isPresent();

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("type", "patch_application");
        result.put("anchor", new int[] {rig.origin.getX(), rig.origin.getY(), rig.origin.getZ()});
        result.put("target", new int[] {target.getX(), target.getY(), target.getZ()});
        result.put("function", application.function());
        result.put("functionLoaded", functionLoaded);
        result.put("selectedPacks", server.getPackRepository().getSelectedIds());
        result.put("command", command);
        result.put("before", snapshot(rig, application.bounds()));
        var inventory = container(world, target);
        if (!inventory.isEmpty()) {
            throw new IllegalStateException("Expected an empty original receiver for the patch test");
        }

        // A filled receiver must refuse the native setblock command and retain its inventory.
        inventory.setItem(1, new ItemStack(Items.PAPER, 3));
        result.put("markerBefore", world.getBlockEntity(target).saveWithFullMetadata().toString());
        int occupiedAttempt = commands.performPrefixedCommand(source, command);
        result.put("markerAfter", world.getBlockEntity(target).saveWithFullMetadata().toString());
        result.put("afterOccupiedAttempt", snapshot(rig, application.bounds()));

        container(world, target).setItem(1, ItemStack.EMPTY);
        result.put("emptyBefore", container(world, target).isEmpty());
        result.put("targetDataBefore", world.getBlockEntity(target).saveWithFullMetadata().toString());
        int applied = commands.performPrefixedCommand(source, command);
        result.put("after", snapshot(rig, application.bounds()));
        result.put("targetDataAfter", world.getBlockEntity(target).saveWithFullMetadata().toString());
        int repeat = commands.performPrefixedCommand(source, command);
        result.put("afterRepeat", snapshot(rig, application.bounds()));
        result.put("targetDataRepeated", world.getBlockEntity(target).saveWithFullMetadata().toString());
        result.put("commandReturns", List.of(occupiedAttempt, applied, repeat));
        return result;
    }

    private static Map<String, String> snapshot(Rig rig, Scan bounds) {
        int[] min = bounds.min(), max = bounds.max();
        Map<String, String> blocks = new LinkedHashMap<>();
        for (BlockPos position : BlockPos.betweenClosed(min[0], min[1], min[2], max[0], max[1], max[2])) {
            BlockPos at = rig.origin.offset(position);
            var state = rig.world.getBlockState(at);
            String id = BuiltInRegistries.BLOCK.getKey(state.getBlock()).toString();
            String properties = state.getValues().entrySet().stream()
                .map(entry -> entry.getKey().getName() + "=" + entry.getValue())
                .sorted().collect(Collectors.joining(","));
            String key = position.getX() + "," + position.getY() + "," + position.getZ();
            blocks.put(key, properties.isEmpty() ? id : id + "[" + properties + "]");
        }
        return blocks;
    }

    private static ArbiterGameTest.BlockSpec block(int x, int y, int z, String name, Map<String, String> states) {
        return new ArbiterGameTest.BlockSpec(new int[] {x, y, z}, name, states);
    }

    private static Container container(ServerLevel world, BlockPos pos) {
        if (!(world.getBlockEntity(pos) instanceof Container inventory)) {
            throw new IllegalStateException("Missing test inventory at " + pos);
        }
        return inventory;
    }

    private static int coal(ServerLevel world, BlockPos pos) {
        Container inventory = container(world, pos);
        int sum = 0;
        for (int i = 0; i < inventory.getContainerSize(); i++) {
            ItemStack stack = inventory.getItem(i);
            if (stack.is(Items.COAL)) {
                sum += stack.getCount();
            }
        }
        return sum;
    }

    private static int fuel(ServerLevel world, BlockPos pos) {
        ItemStack stack = container(world, pos).getItem(1);
        return stack.is(Items.COAL) ? stack.getCount() : 0;
    }
}
