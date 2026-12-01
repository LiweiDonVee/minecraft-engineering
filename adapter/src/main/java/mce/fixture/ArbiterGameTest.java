package mce.fixture;

import com.google.gson.Gson;
import com.google.gson.JsonObject;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import net.fabricmc.fabric.api.gametest.v1.FabricGameTest;
import net.fabricmc.loader.api.FabricLoader;
import net.minecraft.SharedConstants;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.Container;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.ChunkPos;
import net.minecraft.world.level.GameRules;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.level.block.state.properties.Property;

public final class ArbiterGameTest implements FabricGameTest {
    private static final Gson JSON = new Gson();
    private static final int INITIALIZE_TICK = 64;
    private static final int FIRST_OBSERVATION = 72;

    record BlockSpec(int[] pos, String block, Map<String, String> states) {}
    private record Probe(int[] pos, String property) {}
    private record Stimulus(int tick, Map<String, Boolean> values) {}
    private record Fixture(String name, int ticks, List<BlockSpec> blocks,
                           Map<String, int[]> inputs, Map<String, Probe> probes,
                           Map<String, int[]> containers, List<Stimulus> stimuli) {}

    @GameTest(template = FabricGameTest.EMPTY_STRUCTURE, timeoutTicks = 98_000)
    public void replay(GameTestHelper test) throws IOException, NoSuchAlgorithmException {
        Path fixturePath = Path.of(System.getenv("MCE_FIXTURE"));
        Path tracePath = Path.of(System.getenv("MCE_TRACE"));
        byte[] fixtureBytes = Files.readAllBytes(fixturePath);
        JsonObject document = JSON.fromJson(new String(fixtureBytes, StandardCharsets.UTF_8), JsonObject.class);
        String fixtureHash = HexFormat.of().formatHex(
            MessageDigest.getInstance("SHA-256").digest(fixtureBytes));
        if (document.has("kind") && "item_lift".equals(document.get("kind").getAsString())) {
            ItemLiftGameTest.replay(test, document, tracePath, fixtureHash);
            return;
        }
        if (document.has("kind") && "ecologics_pear".equals(document.get("kind").getAsString())) {
            PearFarmGameTest.replay(test, document, tracePath, fixtureHash);
            return;
        }
        if (document.has("kind") && "ecologics_pear_efficiency".equals(document.get("kind").getAsString())) {
            PearEfficiencyGameTest.replay(test, document, tracePath, fixtureHash);
            return;
        }
        if (document.has("kind") && "transport_dimensions".equals(document.get("kind").getAsString())) {
            TransportContextGameTest.replay(test, document, tracePath, fixtureHash);
            return;
        }
        if (document.has("kind") && "hopper_alignment".equals(document.get("kind").getAsString())) {
            HopperAlignmentGameTest.replay(test, document, tracePath, fixtureHash);
            return;
        }
        if (document.has("kind") && "furnace_feed".equals(document.get("kind").getAsString())) {
            FurnaceFeedGameTest.replay(test, document, tracePath, fixtureHash);
            return;
        }
        if (document.has("kind") && "iron_farm".equals(document.get("kind").getAsString())) {
            IronFarmGameTest.replay(test, document, tracePath, fixtureHash);
            return;
        }
        if (document.has("kind") && "production_line".equals(document.get("kind").getAsString())) {
            ProductionGameTest.replay(test, document, tracePath, fixtureHash);
            return;
        }
        if (document.has("kind") && "sorter_overflow".equals(document.get("kind").getAsString())) {
            FilterGameTest.replay(test, document, tracePath, fixtureHash);
            return;
        }
        Fixture fixture = JSON.fromJson(document, Fixture.class);
        ServerLevel world = test.getLevel();
        BlockPos origin = test.absolutePos(new BlockPos(2, 6, 2));

        place(world, origin, fixture.blocks());
        Map<Integer, Map<String, Boolean>> writes = new LinkedHashMap<>();
        fixture.stimuli().forEach(stimulus -> writes.put(stimulus.tick(), stimulus.values()));
        List<Object> trace = new ArrayList<>();
        trace.add(Map.of(
            "type", "header",
            "design", fixture.name(),
            "game", SharedConstants.getCurrentVersion().getName(),
            "java", System.getProperty("java.runtime.version"),
            "mods", FabricLoader.getInstance().getAllMods().stream()
                .collect(java.util.stream.Collectors.toMap(
                    mod -> mod.getMetadata().getId(),
                    mod -> mod.getMetadata().getVersion().getFriendlyString())),
            "phase", "GameTest callback before stimulus writes",
            "origin", new int[] {origin.getX(), origin.getY(), origin.getZ()},
            "firstGameTestTick", FIRST_OBSERVATION,
            "fixtureSha256", fixtureHash,
            "world", Map.of("dimension", world.dimension().location().toString(),
                "seed", world.getSeed(), "randomTickSpeed", world.getGameRules().getInt(GameRules.RULE_RANDOMTICKING))
        ));

        test.runAtTickTime(INITIALIZE_TICK, () -> {
            Map<String, String> idle = readProbes(world, origin, fixture.probes());
            Map<String, Integer> empty = countTokens(world, origin, fixture.containers());
            trace.add(Map.of("type", "initialization", "probes", idle, "tokens", empty));
            if (empty.values().stream().anyMatch(count -> count != 0)) {
                save(tracePath, trace);
                test.fail("Initial containers must be present with no residual paper: " + empty);
                return;
            }
            if (!"false".equals(idle.get("unlock_a")) || !"false".equals(idle.get("unlock_b"))) {
                save(tracePath, trace);
                test.fail("Collectors must both be locked before token insertion");
            }
            BlockPos bank = at(origin, fixture.containers().get("bank_left"));
            if (!(world.getBlockEntity(bank) instanceof Container chest)) {
                save(tracePath, trace);
                test.fail("Initial token bank missing at " + bank.toShortString());
                return;
            }
            chest.setItem(0, new ItemStack(Items.PAPER));
            chest.setChanged();
        });

        for (int tick = 0; tick <= fixture.ticks(); tick++) {
            final int sample = tick;
            test.runAtTickTime(FIRST_OBSERVATION + tick, () -> {
                trace.add(observe(world, origin, fixture, sample));
                for (var write : writes.getOrDefault(sample, Map.of()).entrySet()) {
                    BlockPos position = at(origin, fixture.inputs().get(write.getKey()));
                    Block block = write.getValue() ? Blocks.REDSTONE_BLOCK : Blocks.AIR;
                    world.setBlockAndUpdate(position, block.defaultBlockState());
                }
            });
        }
        test.runAtTickTime(FIRST_OBSERVATION + fixture.ticks() + 1, () -> {
            save(tracePath, trace);
            test.succeed();
        });
    }

    static void place(ServerLevel world, BlockPos origin, List<BlockSpec> blocks) {
        blocks.stream().map(spec -> new ChunkPos(at(origin, spec.pos()))).distinct()
            .forEach(chunk -> world.setChunkForced(chunk.x, chunk.z, true));
        for (BlockSpec spec : blocks) {
            BlockPos position = at(origin, spec.pos());
            world.getChunkAt(position);
            Block block = BuiltInRegistries.BLOCK.getOptional(new ResourceLocation(spec.block()))
                .orElseThrow(() -> new IllegalArgumentException("Unknown block " + spec.block()));
            BlockState state = block.defaultBlockState();
            for (var property : spec.states().entrySet()) {
                state = withProperty(state, property.getKey(), property.getValue());
            }
            world.setBlockAndUpdate(position, state);
        }
    }

    private static Map<String, Object> observe(ServerLevel world, BlockPos origin, Fixture fixture, int tick) {
        Map<String, Boolean> inputs = new LinkedHashMap<>();
        fixture.inputs().forEach((name, position) ->
            inputs.put(name, world.getBlockState(at(origin, position)).is(Blocks.REDSTONE_BLOCK)));
        return Map.of("type", "sample", "tick", tick, "worldTick", world.getGameTime(),
            "inputs", inputs, "tokens", countTokens(world, origin, fixture.containers()),
            "probes", readProbes(world, origin, fixture.probes()));
    }

    private static Map<String, Integer> countTokens(ServerLevel world, BlockPos origin,
                                                     Map<String, int[]> positions) {
        Map<String, Integer> tokens = new LinkedHashMap<>();
        for (var entry : positions.entrySet()) {
            int count = 0;
            if (world.getBlockEntity(at(origin, entry.getValue())) instanceof Container container) {
                for (int slot = 0; slot < container.getContainerSize(); slot++) {
                    ItemStack stack = container.getItem(slot);
                    if (stack.is(Items.PAPER)) {
                        count += stack.getCount();
                    }
                }
            } else {
                count = -1;
            }
            tokens.put(entry.getKey(), count);
        }
        return tokens;
    }

    private static Map<String, String> readProbes(ServerLevel world, BlockPos origin, Map<String, Probe> probes) {
        Map<String, String> values = new LinkedHashMap<>();
        probes.forEach((name, probe) -> {
            BlockState state = world.getBlockState(at(origin, probe.pos()));
            Property<?> property = state.getBlock().getStateDefinition().getProperty(probe.property());
            values.put(name, property == null ? "missing:" + BuiltInRegistries.BLOCK.getKey(state.getBlock())
                : state.getValue(property).toString());
        });
        return values;
    }

    private static <T extends Comparable<T>> BlockState withPropertyValue(
            BlockState state, Property<T> property, String value) {
        return state.setValue(property, property.getValue(value).orElseThrow());
    }

    private static BlockState withProperty(BlockState state, String name, String value) {
        Property<?> property = state.getBlock().getStateDefinition().getProperty(name);
        if (property == null) {
            throw new IllegalArgumentException("Unknown property " + name + " in " + state);
        }
        return withPropertyValue(state, property, value);
    }

    private static BlockPos at(BlockPos origin, int[] position) {
        return origin.offset(position[0], position[1], position[2]);
    }

    private static void save(Path path, List<Object> trace) {
        try {
            Files.write(path, trace.stream().map(JSON::toJson).toList());
        } catch (IOException error) {
            throw new java.io.UncheckedIOException(error);
        }
    }
}
