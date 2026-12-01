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
import net.minecraft.world.item.Item;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.GameRules;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.state.properties.BlockStateProperties;
import net.minecraft.world.phys.AABB;

final class PearEfficiencyGameTest {
    private static final Gson JSON = new Gson();
    private static final org.slf4j.Logger LOGGER = com.mojang.logging.LogUtils.getLogger();
    private static final int STARTUP = 64;

    private record Plant(int[] base, int[] crown, int[] tip, int[] fruit) {}
    private record Specimen(List<ArbiterGameTest.BlockSpec> blocks, List<Plant> plants,
                            int[] outlet, List<int[]> hoppers) {}
    private record Trial(String id, String layout, int[] origin) {}
    private record Suite(String name, String mode, String fruitBlock, String fruitItem,
                         int randomTickSpeed, int inputTicks, int drainTicks, int hitEvery,
                         int stockEvery, int[] player, Map<String, Specimen> specimens, List<Trial> trials) {}

    private static final class GrowthProbe {
        final BlockPos base;
        final BlockPos crown;
        final BlockPos tip;
        final BlockPos fruit;
        boolean previousTip;
        boolean previousFruit;

        GrowthProbe(BlockPos origin, Plant plant) {
            base = at(origin, plant.base());
            crown = at(origin, plant.crown());
            tip = at(origin, plant.tip());
            fruit = at(origin, plant.fruit());
        }
    }

    private static final class Arena {
        final String id;
        final List<GrowthProbe> plants;
        final List<BlockPos> hoppers;
        final BlockPos outlet;
        final AABB bounds;
        int grown;
        int cut;
        int formed;
        int cleared;
        int minMotherBlocks;
        int highestAge = -1;
        int sampledTicks;

        Arena(ServerLevel world, GameTestHelper test, Trial trial, Specimen spec) {
            id = trial.id();
            BlockPos origin = test.absolutePos(new BlockPos(trial.origin()[0], trial.origin()[1], trial.origin()[2]));
            ArbiterGameTest.place(world, origin, spec.blocks());
            plants = spec.plants().stream().map(plant -> new GrowthProbe(origin, plant)).toList();
            minMotherBlocks = plants.size() * 2;
            hoppers = spec.hoppers().stream().map(pos -> at(origin, pos)).toList();
            outlet = at(origin, spec.outlet());
            int maxX = spec.blocks().stream().mapToInt(specBlock -> specBlock.pos()[0]).max().orElseThrow();
            bounds = new AABB(origin.getX() - 4, world.getMinBuildHeight(), origin.getZ() - 4,
                origin.getX() + maxX + 5, origin.getY() + 10, origin.getZ() + 9);
        }

        void sampleGrowth(ServerLevel world, Block pearPlant, boolean forcedHit) {
            int motherBlocks = 0;
            for (GrowthProbe probe : plants) {
                var crown = world.getBlockState(probe.crown);
                if (forcedHit) {
                    crown.randomTick(world, probe.crown, world.getRandom());
                }
                motherBlocks += (world.getBlockState(probe.base).is(Blocks.CACTUS) ? 1 : 0)
                    + (crown.is(Blocks.CACTUS) ? 1 : 0);
                boolean tip = world.getBlockState(probe.tip).is(Blocks.CACTUS);
                var fruit = world.getBlockState(probe.fruit);
                boolean pear = fruit.is(pearPlant);
                if (tip && !probe.previousTip) {
                    grown++;
                } else if (!tip && probe.previousTip) {
                    cut++;
                }
                if (pear) {
                    highestAge = Math.max(highestAge, fruit.getValue(BlockStateProperties.AGE_3));
                    if (!probe.previousFruit) {
                        formed++;
                    }
                } else if (probe.previousFruit) {
                    cleared++;
                }
                probe.previousTip = tip;
                probe.previousFruit = pear;
            }
            minMotherBlocks = Math.min(minMotherBlocks, motherBlocks);
            sampledTicks++;
        }

        Map<String, Object> stock(ServerLevel world, Item pear, int elapsed) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("trial", id);
            row.put("tick", elapsed);
            row.put("worldTick", world.getGameTime());
            row.put("crownAges", plants.stream().map(probe -> {
                var crown = world.getBlockState(probe.crown);
                return crown.is(Blocks.CACTUS) ? crown.getValue(BlockStateProperties.AGE_15) : -1;
            }).toList());
            row.put("pearOut", count(world, outlet, pear));
            row.put("cactusOut", count(world, outlet, Items.CACTUS));
            row.put("inHoppers", hoppers.stream().mapToInt(pos -> count(world, pos, pear)).sum());
            row.put("loose", world.getEntitiesOfClass(ItemEntity.class, bounds, entity -> entity.getItem().is(pear))
                .stream().mapToInt(item -> item.getItem().getCount()).sum());
            row.put("grown", grown);
            row.put("cut", cut);
            row.put("formed", formed);
            row.put("fruitCleared", cleared);
            row.put("minMotherBlocks", minMotherBlocks);
            row.put("highestAge", highestAge);
            row.put("sampledTicks", sampledTicks);
            return row;
        }
    }

    static void replay(GameTestHelper test, JsonObject doc, Path tracePath, String fixtureHash) {
        Suite suite = JSON.fromJson(doc, Suite.class);
        ServerLevel world = test.getLevel();
        var ticking = world.getGameRules().getRule(GameRules.RULE_RANDOMTICKING);
        int originalSpeed = ticking.get();
        ticking.set(0, world.getServer());
        world.getGameRules().getRule(GameRules.RULE_DOMOBSPAWNING).set(false, world.getServer());
        Item pear = BuiltInRegistries.ITEM.getOptional(new ResourceLocation(suite.fruitItem())).orElseThrow();
        Block pearPlant = BuiltInRegistries.BLOCK.getOptional(new ResourceLocation(suite.fruitBlock())).orElseThrow();
        List<Arena> arenas = suite.trials().stream()
            .map(trial -> new Arena(world, test, trial, suite.specimens().get(trial.layout()))).toList();
        boolean controlled = suite.hitEvery() > 0;
        int duration = suite.inputTicks() + suite.drainTicks();
        List<Object> trace = new ArrayList<>();
        Map<String, Object> header = new LinkedHashMap<>();
        header.put("design", suite.name());
        header.put("fixtureSha256", fixtureHash);
        header.put("game", SharedConstants.getCurrentVersion().getName());
        header.put("java", System.getProperty("java.runtime.version"));
        header.put("mods", FabricLoader.getInstance().getAllMods().stream().collect(Collectors.toMap(
            mod -> mod.getMetadata().getId(), mod -> mod.getMetadata().getVersion().getFriendlyString())));
        header.put("world", world.dimension().location().toString());
        header.put("seed", world.getSeed());
        header.put("mode", suite.mode());
        header.put("worldDefaultRandomTickSpeed", originalSpeed);
        header.put("stationaryMockPlayer", false);
        trace.add(header);

        if (!controlled) {
            BlockPos standing = test.absolutePos(new BlockPos(suite.player()[0], suite.player()[1], suite.player()[2]));
            world.setBlockAndUpdate(standing.below(), Blocks.GLASS.defaultBlockState());
            test.runAtTickTime(STARTUP - 8, () -> {
                var mock = test.makeMockServerPlayerInLevel();
                mock.moveTo(standing.getX() + 0.5, standing.getY(), standing.getZ() + 0.5, 0, 0);
                world.getChunkSource().move(mock);
                header.put("stationaryMockPlayer", !mock.isSpectator());
            });
        }
        long originTick = test.getTick();
        test.startSequence().thenExecuteAfter(STARTUP, () -> {
            ticking.set(suite.randomTickSpeed(), world.getServer());
            header.put("randomTickSpeed", ticking.get());
        }).thenExecuteFor(duration + 1, () -> {
            int tick = Math.toIntExact(test.getTick() - originTick - STARTUP);
            boolean hit = controlled && tick > 0 && tick <= suite.inputTicks() && tick % suite.hitEvery() == 0;
            boolean stock = (tick < suite.inputTicks() && tick % suite.stockEvery() == 0)
                || tick == suite.inputTicks() || tick == duration;
            if (tick <= suite.inputTicks() && ticking.get() != suite.randomTickSpeed()) {
                throw new IllegalStateException("randomTickSpeed changed during benchmark");
            }
            for (Arena arena : arenas) {
                arena.sampleGrowth(world, pearPlant, hit);
                if (stock) {
                    trace.add(arena.stock(world, pear, tick));
                }
            }
            if (!controlled && tick % suite.stockEvery() == 0 && tick <= suite.inputTicks()) {
                LOGGER.info("MCE pear farm benchmark advanced {} of {} game ticks", tick, suite.inputTicks());
            }
            if (tick == suite.inputTicks()) {
                ticking.set(0, world.getServer());
            }
        }).thenExecute(() -> {
            try {
                Files.write(tracePath, trace.stream().map(JSON::toJson).toList());
            } catch (IOException error) {
                throw new UncheckedIOException(error);
            }
        }).thenSucceed();
    }

    private static int count(ServerLevel world, BlockPos pos, Item item) {
        if (!(world.getBlockEntity(pos) instanceof Container container)) {
            throw new IllegalStateException("Missing container at " + pos);
        }
        int total = 0;
        for (int slot = 0; slot < container.getContainerSize(); slot++) {
            var stack = container.getItem(slot);
            if (stack.is(item)) {
                total += stack.getCount();
            }
        }
        return total;
    }

    private static BlockPos at(BlockPos origin, int[] pos) {
        return origin.offset(pos[0], pos[1], pos[2]);
    }
}
