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
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.MoverType;
import net.minecraft.world.entity.item.ItemEntity;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.EmptyBlockGetter;
import net.minecraft.world.level.block.entity.Hopper;
import net.minecraft.world.level.block.state.properties.BlockStateProperties;
import net.minecraft.world.phys.AABB;
import net.minecraft.world.phys.Vec3;
import net.minecraft.world.phys.shapes.CollisionContext;

final class HopperAlignmentGameTest {
    private static final Gson JSON = new Gson();

    private record Probe(String block, String receiver, boolean under_surface) {}
    private record Suite(String name, List<Probe> probes, int observationTicks, double itemWidth,
                         double boundaryX, double bottomYAboveHoppers, double pathZ) {}
    private record Rig(Probe probe, BlockPos origin, BlockPos left, BlockPos right, int hopperZ) {}

    static void replay(GameTestHelper test, JsonObject doc, Path tracePath, String fixtureHash) {
        var suite = JSON.fromJson(doc, Suite.class);
        ServerLevel world = test.getLevel();
        List<Object> trace = new ArrayList<>();
        trace.add(Map.of("type", "header", "fixtureSha256", fixtureHash, "design", suite.name(),
            "game", SharedConstants.getCurrentVersion().getName(), "java", System.getProperty("java.runtime.version"),
            "dimension", world.dimension().location().toString(),
            "mods", FabricLoader.getInstance().getAllMods().stream().collect(Collectors.toMap(
                mod -> mod.getMetadata().getId(), mod -> mod.getMetadata().getVersion().getFriendlyString()))));
        trace.add(catalog(suite.bottomYAboveHoppers(), suite.pathZ()));
        List<Rig> rigs = new ArrayList<>();
        for (int index = 0; index < suite.probes().size(); index++) {
            BlockPos origin = new BlockPos(96 + 16 * (index % 4), 192, 64 + 16 * (index / 4));
            rigs.add(place(world, origin, suite.probes().get(index)));
        }
        test.startSequence().thenWaitUntil(() -> {
            if (test.getTick() > 2_000) {
                throw new IllegalStateException("Hopper alignment fixture did not enter entity ticking");
            }
            for (Rig rig : rigs) {
                test.assertTrue(world.isPositionEntityTicking(rig.origin()), "Waiting for " + rig.origin());
            }
        }).thenExecuteAfter(12, () -> {
            for (Rig rig : rigs) {
                release(test, world, suite, rig, trace);
            }
        }).thenExecuteAfter(suite.observationTicks() + 1, () -> {
            try {
                Files.write(tracePath, trace.stream().map(JSON::toJson).toList());
            } catch (IOException error) {
                throw new UncheckedIOException(error);
            }
        }).thenSucceed();
    }

    static Map<String, Object> catalog(double bottomY, double pathZ) {
        double minY = bottomY - 1;
        double maxY = minY + EntityType.ITEM.getHeight();
        double halfWidth = EntityType.ITEM.getWidth() / 2.0;
        double minZ = pathZ - halfWidth;
        double maxZ = pathZ + halfWidth;
        Map<String, Double> faces = new LinkedHashMap<>();
        for (var block : BuiltInRegistries.BLOCK) {
            var shape = block.defaultBlockState().getCollisionShape(
                EmptyBlockGetter.INSTANCE, BlockPos.ZERO, CollisionContext.empty());
            shape.toAabbs().stream().filter(box -> box.minY < maxY && box.maxY > minY
                && box.minZ < maxZ && box.maxZ > minZ).mapToDouble(box -> box.maxX).max()
                .ifPresent(face -> faces.put(BuiltInRegistries.BLOCK.getKey(block).toString(), face));
        }
        AABB above = Hopper.ABOVE.bounds();
        return Map.of("type", "catalog", "examined", BuiltInRegistries.BLOCK.size(),
            "itemWidth", EntityType.ITEM.getWidth(), "contactFaces", faces,
            "hopperAbove", new double[] {above.minX, above.minY, above.minZ, above.maxX, above.maxY, above.maxZ});
    }

    private static Rig place(ServerLevel world, BlockPos origin, Probe probe) {
        int hopperZ = probe.under_surface() ? 0 : 3;
        int locked = "left".equals(probe.receiver()) ? 1 : 0;
        List<ArbiterGameTest.BlockSpec> specs = new ArrayList<>();
        for (int x = 0; x < 2; x++) {
            specs.add(spec(x, -1, hopperZ, "minecraft:barrel", Map.of()));
            specs.add(spec(x, 0, hopperZ, "minecraft:hopper", Map.of("facing", "down")));
        }
        specs.add(spec(0, 1, 0, probe.block(), Map.of()));
        specs.add(spec(locked, 0, hopperZ + 1, "minecraft:redstone_block", Map.of()));
        ArbiterGameTest.place(world, origin, specs);
        return new Rig(probe, origin, origin.offset(0, 0, hopperZ), origin.offset(1, 0, hopperZ), hopperZ);
    }

    private static void release(GameTestHelper test, ServerLevel world, Suite suite, Rig rig, List<Object> trace) {
        BlockPos origin = rig.origin();
        ItemEntity item = moveItem(world, origin, new ItemStack(Items.PAPER), suite.boundaryX(),
            suite.bottomYAboveHoppers(), suite.pathZ(), rig.hopperZ());
        double[] xBounds = {item.getBoundingBox().minX - origin.getX(), item.getBoundingBox().maxX - origin.getX()};
        boolean leftEnabled = world.getBlockState(rig.left()).getValue(BlockStateProperties.ENABLED);
        boolean rightEnabled = world.getBlockState(rig.right()).getValue(BlockStateProperties.ENABLED);
        boolean leftHasInventory = world.getBlockEntity(rig.left().above()) instanceof Container;
        test.runAfterDelay(suite.observationTicks(), () -> {
            Map<String, Object> result = new LinkedHashMap<>();
            result.put("type", "probe");
            result.put("block", rig.probe().block());
            result.put("receiver", rig.probe().receiver());
            result.put("underSurface", rig.probe().under_surface());
            result.put("itemXBounds", xBounds);
            result.put("leftEnabled", leftEnabled);
            result.put("rightEnabled", rightEnabled);
            result.put("leftHasSourceInventory", leftHasInventory);
            result.put("leftDelivered", papers(world, rig.left().below()));
            result.put("rightDelivered", papers(world, rig.right().below()));
            result.put("loose", item.isRemoved() ? 0 : item.getItem().getCount());
            trace.add(result);
        });
    }

    static ItemEntity moveItem(ServerLevel world, BlockPos origin, ItemStack stack, double boundaryX,
                               double bottomY, double pathZ, int downstreamBlocks) {
        ItemEntity item = new ItemEntity(world, origin.getX() + boundaryX + 0.5,
            origin.getY() + bottomY, origin.getZ() + pathZ, stack);
        item.setNoGravity(true);
        item.setDeltaMovement(Vec3.ZERO);
        if (!world.addFreshEntity(item)) {
            throw new IllegalStateException("Could not place probe item at " + origin);
        }
        item.move(MoverType.SELF, new Vec3(-1, 0, 0));
        item.move(MoverType.SELF, new Vec3(0, 0, downstreamBlocks));
        return item;
    }

    private static int papers(ServerLevel world, BlockPos pos) {
        if (!(world.getBlockEntity(pos) instanceof Container container)) {
            throw new IllegalStateException("Missing probe barrel at " + pos);
        }
        int count = 0;
        for (int i = 0; i < container.getContainerSize(); i++) {
            ItemStack stack = container.getItem(i);
            if (stack.is(Items.PAPER)) {
                count += stack.getCount();
            }
        }
        return count;
    }

    private static ArbiterGameTest.BlockSpec spec(int x, int y, int z, String block, Map<String, String> properties) {
        return new ArbiterGameTest.BlockSpec(new int[] {x, y, z}, block, properties);
    }
}
