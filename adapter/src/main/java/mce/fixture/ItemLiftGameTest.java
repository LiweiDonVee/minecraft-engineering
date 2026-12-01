package mce.fixture;

import com.google.gson.Gson;
import com.google.gson.JsonObject;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import net.fabricmc.loader.api.FabricLoader;
import net.minecraft.SharedConstants;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.Container;
import net.minecraft.world.entity.item.ItemEntity;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.level.GameRules;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.state.properties.BlockStateProperties;
import net.minecraft.world.phys.AABB;
import net.minecraft.world.phys.Vec3;

final class ItemLiftGameTest {
    private static final Gson JSON = new Gson();
    private static final int FIRST_OBSERVATION = 80;
    private static final List<String> CONTAINERS = List.of("minecraft:chest", "minecraft:barrel",
        "minecraft:dropper", "minecraft:dispenser", "minecraft:hopper", "minecraft:furnace");

    private record Specimen(String id, List<ArbiterGameTest.BlockSpec> blocks, List<int[]> inlet,
                            List<int[]> outlet, List<int[]> startupLast) {}
    private record Suite(String name, String item, int items, int ticks, int[] phaseOffsets,
                         List<Specimen> specimens) {}

    static void replay(GameTestHelper test, JsonObject document, Path tracePath, String fixtureHash) {
        Suite suite = JSON.fromJson(document, Suite.class);
        ServerLevel world = test.getLevel();
        Item item = BuiltInRegistries.ITEM.getOptional(new ResourceLocation(suite.item())).orElseThrow();
        List<Object> trace = new ArrayList<>();
        trace.add(Map.of("type", "header", "design", suite.name(), "fixtureSha256", fixtureHash,
            "game", SharedConstants.getCurrentVersion().getName(), "java", System.getProperty("java.runtime.version"),
            "mods", FabricLoader.getInstance().getAllMods().stream().collect(java.util.stream.Collectors.toMap(
                mod -> mod.getMetadata().getId(), mod -> mod.getMetadata().getVersion().getFriendlyString())),
            "world", Map.of("dimension", world.dimension().location().toString(),
                "seed", world.getSeed(), "randomTickSpeed", world.getGameRules().getInt(GameRules.RULE_RANDOMTICKING)),
            "phase", "GameTest callback; input inserted once before sample zero"));

        int arena = 0;
        for (Specimen specimen : suite.specimens()) {
            for (int phase : suite.phaseOffsets()) {
                BlockPos origin = test.absolutePos(new BlockPos(2 + 32 * (arena % 4), 10, 2 + 32 * (arena / 4)));
                schedule(test, suite, specimen, phase, origin, item, trace);
                arena++;
            }
        }
        int finish = FIRST_OBSERVATION + Arrays.stream(suite.phaseOffsets()).max().orElseThrow() + suite.ticks() + 1;
        test.runAtTickTime(finish, () -> {
            try {
                Files.write(tracePath, trace.stream().map(JSON::toJson).toList());
            } catch (IOException error) {
                throw new UncheckedIOException(error);
            }
            test.succeed();
        });
    }

    private static void schedule(GameTestHelper test, Suite suite, Specimen specimen, int phase,
                                 BlockPos origin, Item item, List<Object> trace) {
        ServerLevel world = test.getLevel();
        String trial = specimen.id() + "@" + phase;
        List<ArbiterGameTest.BlockSpec> initial = new ArrayList<>();
        List<ArbiterGameTest.BlockSpec> startup = specimen.startupLast().stream().map(pos ->
            specimen.blocks().stream().filter(block -> Arrays.equals(pos, block.pos())).findFirst().orElseThrow()
        ).toList();
        for (var block : specimen.blocks()) {
            if (!startup.contains(block)) {
                initial.add(block);
            }
        }
        ArbiterGameTest.place(world, origin, initial);
        List<String> startupCommands = startup.stream().map(ItemLiftGameTest::setBlockCommand).toList();
        test.runAtTickTime(4, () -> {
            var source = world.getServer().createCommandSourceStack().withLevel(world)
                .withPosition(Vec3.atLowerCornerOf(origin)).withSuppressedOutput();
            for (String command : startupCommands) {
                if (world.getServer().getCommands().performPrefixedCommand(source, command) != 1) {
                    throw new IllegalStateException("Startup command failed for " + trial + ": " + command);
                }
            }
            trace.add(Map.of("type", "startup", "trial", trial, "commands", startupCommands));
        });
        List<BlockPos> portsIn = specimen.inlet().stream().map(pos -> at(origin, pos)).toList();
        List<BlockPos> portsOut = specimen.outlet().stream().map(pos -> at(origin, pos)).toList();
        List<BlockPos> all = specimen.blocks().stream().filter(block -> CONTAINERS.contains(block.block()))
            .map(block -> at(origin, block.pos())).toList();
        List<BlockPos> observers = specimen.blocks().stream().filter(block -> block.block().equals("minecraft:observer"))
            .map(block -> at(origin, block.pos())).toList();
        List<BlockPos> droppers = specimen.blocks().stream().filter(block -> block.block().equals("minecraft:dropper"))
            .map(block -> at(origin, block.pos())).toList();
        AABB bounds = new AABB(origin.offset(-4, -3, -4), origin.offset(14, 18, 14));
        trace.add(Map.of("type", "trial", "trial", trial, "specimen", specimen.id(), "phaseOffset", phase,
            "origin", new int[] {origin.getX(), origin.getY(), origin.getZ()}));
        for (int tick = 0; tick <= suite.ticks(); tick++) {
            int sample = tick;
            test.runAtTickTime(FIRST_OBSERVATION + phase + tick, () -> {
                if (sample == 0) {
                    int untouched = count(world, all, item);
                    boolean portsPresent = portsIn.stream().allMatch(pos -> world.getBlockEntity(pos) instanceof Container)
                        && portsOut.stream().allMatch(pos -> world.getBlockEntity(pos) instanceof Container);
                    trace.add(Map.of("type", "initialization", "trial", trial,
                        "contents", untouched, "portsPresent", portsPresent));
                    if (untouched == 0 && portsPresent) {
                        var input = (Container) world.getBlockEntity(portsIn.get(0));
                        for (int remaining = suite.items(), slot = 0; remaining > 0; slot++) {
                            int count = Math.min(remaining, item.getMaxStackSize());
                            input.setItem(slot, new ItemStack(item, count));
                            remaining -= count;
                        }
                        input.setChanged();
                    }
                }
                int airborne = world.getEntitiesOfClass(ItemEntity.class, bounds,
                    entity -> entity.getItem().is(item)).stream()
                    .mapToInt(entity -> entity.getItem().getCount()).sum();
                StringBuilder clock = new StringBuilder();
                for (BlockPos observer : observers) {
                    var state = world.getBlockState(observer);
                    boolean powered = state.is(Blocks.OBSERVER) && state.getValue(BlockStateProperties.POWERED);
                    clock.append(powered ? '1' : '0');
                }
                trace.add(Map.of("type", "sample", "trial", trial, "tick", sample, "worldTick", world.getGameTime(),
                    "in", count(world, portsIn, item), "out", count(world, portsOut, item),
                    "contained", count(world, all, item), "airborne", airborne, "observers", clock.toString()));
                if (sample <= 24) {
                    List<String> signals = new ArrayList<>();
                    for (BlockPos dropper : droppers) {
                        var state = world.getBlockState(dropper);
                        signals.add((world.hasNeighborSignal(dropper) ? "D" : "-")
                            + (world.hasNeighborSignal(dropper.above()) ? "Q" : "-")
                            + (state.is(Blocks.DROPPER) && state.getValue(BlockStateProperties.TRIGGERED) ? "T" : "-"));
                    }
                    trace.add(Map.of("type", "drive", "trial", trial, "tick", sample, "signals", signals,
                        "items", droppers.stream().map(pos -> count(world, List.of(pos), item)).toList()));
                }
                if (sample == suite.ticks()) {
                    Map<String, Integer> residues = new LinkedHashMap<>();
                    for (BlockPos position : all) {
                        int amount = count(world, List.of(position), item);
                        if (amount != 0 && !portsOut.contains(position)) {
                            residues.put(position.subtract(origin).toShortString(), amount);
                        }
                    }
                    trace.add(Map.of("type", "final", "trial", trial, "residues", residues));
                }
            });
        }
    }

    private static String setBlockCommand(ArbiterGameTest.BlockSpec block) {
        String pos = String.format("~%d ~%d ~%d", block.pos()[0], block.pos()[1], block.pos()[2]);
        String states = block.states().entrySet().stream().sorted(Map.Entry.comparingByKey())
            .map(entry -> entry.getKey() + "=" + entry.getValue())
            .collect(java.util.stream.Collectors.joining(","));
        return "setblock " + pos + " " + block.block() + (states.isEmpty() ? "" : "[" + states + "]") + " replace";
    }

    private static BlockPos at(BlockPos origin, int[] local) {
        return origin.offset(local[0], local[1], local[2]);
    }

    private static int count(ServerLevel world, List<BlockPos> positions, Item item) {
        int number = 0;
        for (BlockPos position : positions) {
            if (!(world.getBlockEntity(position) instanceof Container inventory)) {
                return -1;
            }
            for (int slot = 0; slot < inventory.getContainerSize(); slot++) {
                ItemStack stack = inventory.getItem(slot);
                if (stack.is(item)) {
                    number += stack.getCount();
                }
            }
        }
        return number;
    }
}
