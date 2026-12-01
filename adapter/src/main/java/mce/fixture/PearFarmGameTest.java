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

final class PearFarmGameTest {
    private static final Gson JSON = new Gson();
    private static final int FIRST_TICK = 64;

    private record Specimen(String id, List<ArbiterGameTest.BlockSpec> blocks, List<int[]> mother,
                            int[] tip, int[] fruit, int[] outlet, List<int[]> hoppers) {}
    private record Suite(String name, String fruitBlock, String fruitItem, List<Specimen> specimens,
                         int controlledCycles, int growthHits, int controlledInterval, int naturalTicks,
                         int naturalSpeed, int settleTicks) {}
    private record Arena(String id, List<BlockPos> mother, BlockPos tip, BlockPos fruit,
                         BlockPos outlet, List<BlockPos> hoppers, AABB bounds) {}

    static void replay(GameTestHelper test, JsonObject document, Path tracePath, String fixtureHash) {
        Suite suite = JSON.fromJson(document, Suite.class);
        ServerLevel world = test.getLevel();
        var loader = FabricLoader.getInstance();
        Item pear = BuiltInRegistries.ITEM.getOptional(new ResourceLocation(suite.fruitItem())).orElseThrow();
        Block fruitPlant = BuiltInRegistries.BLOCK.getOptional(new ResourceLocation(suite.fruitBlock())).orElseThrow();
        var randomTicks = world.getGameRules().getRule(GameRules.RULE_RANDOMTICKING);
        int originalSpeed = randomTicks.get();
        randomTicks.set(0, world.getServer());
        world.getGameRules().getRule(GameRules.RULE_DOMOBSPAWNING).set(false, world.getServer());
        List<Object> trace = new ArrayList<>();
        trace.add(Map.of("type", "header", "design", suite.name(), "fixtureSha256", fixtureHash,
            "game", SharedConstants.getCurrentVersion().getName(), "java", System.getProperty("java.runtime.version"),
            "mods", loader.getAllMods().stream().collect(Collectors.toMap(
                mod -> mod.getMetadata().getId(), mod -> mod.getMetadata().getVersion().getFriendlyString())),
            "world", Map.of("dimension", world.dimension().location().toString(), "seed", world.getSeed(),
                "originalRandomTickSpeed", originalSpeed, "controlledRandomTickSpeed", 0,
                "naturalRandomTickSpeed", suite.naturalSpeed(), "mobSpawning", false)));

        List<Arena> controlled = placeArenas(test, suite, "controlled", 2, trace);
        List<Arena> natural = placeArenas(test, suite, "natural", 34, trace);
        int inputTicks = suite.controlledCycles() * suite.growthHits() * suite.controlledInterval();
        int endControlled = inputTicks + suite.settleTicks();
        for (int tick = 0; tick <= endControlled; tick++) {
            final int sample = tick;
            test.runAtTickTime(FIRST_TICK + sample, () -> {
                boolean hit = sample > 0 && sample <= inputTicks && sample % suite.controlledInterval() == 0;
                for (Arena arena : controlled) {
                    if (hit) {
                        BlockPos crown = arena.tip().below();
                        world.getBlockState(crown).randomTick(world, crown, world.getRandom());
                    }
                    trace.add(observe(world, arena, fruitPlant, pear, sample, hit));
                }
            });
        }
        int beginNatural = FIRST_TICK + endControlled + 8;
        BlockPos viewingFloor = test.absolutePos(new BlockPos(38, 9, 49));
        world.setBlockAndUpdate(viewingFloor, Blocks.STONE.defaultBlockState());
        test.runAtTickTime(beginNatural - 4, () -> {
            var player = test.makeMockServerPlayerInLevel();
            player.moveTo(viewingFloor.getX() + 0.5, viewingFloor.getY() + 1.0, viewingFloor.getZ() + 0.5, 0, 0);
            world.getChunkSource().move(player);
            trace.add(Map.of("type", "natural_driver", "kind", "stationary mock player",
                "spectator", player.isSpectator(), "pos", coords(viewingFloor.above())));
        });
        int endNatural = suite.naturalTicks() + suite.settleTicks();
        for (int tick = 0; tick <= endNatural; tick++) {
            final int sample = tick;
            test.runAtTickTime(beginNatural + sample, () -> {
                if (sample == 0 || sample == suite.naturalTicks()) {
                    randomTicks.set(sample == 0 ? suite.naturalSpeed() : 0, world.getServer());
                }
                for (Arena arena : natural) {
                    trace.add(observe(world, arena, fruitPlant, pear, sample, false));
                }
            });
        }
        test.runAtTickTime(beginNatural + endNatural + 1, () -> {
            try {
                Files.write(tracePath, trace.stream().map(JSON::toJson).toList());
            } catch (IOException error) {
                throw new UncheckedIOException(error);
            }
            test.succeed();
        });
    }

    private static List<Arena> placeArenas(GameTestHelper test, Suite suite, String mode, int z,
                                           List<Object> trace) {
        List<Arena> arenas = new ArrayList<>();
        for (Specimen spec : suite.specimens()) {
            BlockPos origin = test.absolutePos(new BlockPos(2 + 24 * arenas.size(), 10, z));
            ArbiterGameTest.place(test.getLevel(), origin, spec.blocks());
            List<BlockPos> hoppers = spec.hoppers().stream().map(pos -> at(origin, pos)).toList();
            List<BlockPos> mother = spec.mother().stream().map(pos -> at(origin, pos)).toList();
            Arena arena = new Arena(mode + "/" + spec.id(), mother, at(origin, spec.tip()),
                at(origin, spec.fruit()), at(origin, spec.outlet()), hoppers,
                new AABB(origin.offset(-7, -3, -7), origin.offset(12, 10, 12)));
            arenas.add(arena);
            trace.add(Map.of("type", "trial", "trial", arena.id(), "mode", mode,
                "layout", spec.id(), "origin", coords(origin)));
        }
        return arenas;
    }

    private static Map<String, Object> observe(ServerLevel world, Arena arena, Block fruitPlant, Item pear,
                                                int tick, boolean forcedHit) {
        var fruit = world.getBlockState(arena.fruit());
        var crown = world.getBlockState(arena.tip().below());
        var drops = world.getEntitiesOfClass(ItemEntity.class, arena.bounds());
        int flying = drops.stream().filter(entity -> entity.getItem().is(pear))
            .mapToInt(item -> item.getItem().getCount()).sum();
        int looseCactus = drops.stream().filter(entity -> entity.getItem().is(Items.CACTUS))
            .mapToInt(item -> item.getItem().getCount()).sum();
        Map<String, Object> row = new LinkedHashMap<>();
        row.put("type", "sample");
        row.put("trial", arena.id());
        row.put("tick", tick);
        row.put("worldTick", world.getGameTime());
        row.put("forcedHit", forcedHit);
        row.put("mother", arena.mother().stream().filter(pos -> world.getBlockState(pos).is(Blocks.CACTUS)).count());
        row.put("crownAge", crown.is(Blocks.CACTUS) ? crown.getValue(BlockStateProperties.AGE_15) : -1);
        row.put("tip", world.getBlockState(arena.tip()).is(Blocks.CACTUS));
        row.put("fruitAge", fruit.is(fruitPlant) ? fruit.getValue(BlockStateProperties.AGE_3) : -1);
        row.put("pearFlying", flying);
        row.put("cactusLoose", looseCactus);
        row.put("pearInHoppers", arena.hoppers().stream().mapToInt(pos -> count(world, pos, pear)).sum());
        row.put("pearOut", count(world, arena.outlet(), pear));
        row.put("cactusOut", count(world, arena.outlet(), Items.CACTUS));
        return row;
    }

    private static int count(ServerLevel world, BlockPos pos, Item item) {
        if (!(world.getBlockEntity(pos) instanceof Container container)) {
            return -1;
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

    private static int[] coords(BlockPos pos) {
        return new int[] {pos.getX(), pos.getY(), pos.getZ()};
    }
}
