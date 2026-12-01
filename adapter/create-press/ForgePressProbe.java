package mce.createprobe;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.simibubi.create.content.kinetics.base.KineticBlockEntity;
import com.simibubi.create.content.kinetics.crank.HandCrankBlockEntity;
import com.simibubi.create.content.kinetics.press.MechanicalPressBlockEntity;
import com.simibubi.create.content.logistics.depot.DepotBlockEntity;
import com.simibubi.create.infrastructure.config.AllConfigs;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.stream.Collectors;
import net.minecraft.core.BlockPos;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.item.ItemStack;
import net.minecraftforge.common.MinecraftForge;
import net.minecraftforge.common.capabilities.ForgeCapabilities;
import net.minecraftforge.event.TickEvent;
import net.minecraftforge.event.server.ServerStartedEvent;
import net.minecraftforge.fml.ModList;
import net.minecraftforge.fml.common.Mod;
import net.minecraftforge.items.IItemHandler;
import net.minecraftforge.registries.ForgeRegistries;

/** Readback adapter compiled against Forge 47.4.0's installer-produced SRG runtime. */
@Mod("mce_create_probe")
public final class ForgePressProbe {
    private static final Gson JSON = new GsonBuilder().serializeNulls().create();
    private static final int TURN_INTERVAL = 4;
    private static final int SWITCH_TICK = 32;
    private static final int INPUT_TICK = 64;
    private static final int LAST_TICK = 220;

    private record Placement(String id, String block, int[] position, Map<String, String> state) {}
    private record Control(String source, String target, Map<String, Integer> stimuli) {}
    private record Shaft(String id, boolean continuously_cranked) {}
    private record Work(String shaft, String input_site, String intended_recipe, String intended_output) {}
    private record Fixture(String name, String profile_id, List<Placement> placements, Control control,
                           Shaft shaft_source, Work work) {}

    private final Path input = Path.of(System.getProperty("mce.create.fixture"));
    private final Path output = Path.of(System.getProperty("mce.create.trace"));
    private final List<Object> trace = new ArrayList<>();
    private final List<Rig> rigs = new ArrayList<>();
    private int tick = -20;
    private boolean active;

    public ForgePressProbe() {
        MinecraftForge.EVENT_BUS.addListener(this::start);
        MinecraftForge.EVENT_BUS.addListener(this::tick);
    }

    private void start(ServerStartedEvent event) {
        try {
            byte[] bytes = Files.readAllBytes(input);
            Fixture fixture = JSON.fromJson(new String(bytes, java.nio.charset.StandardCharsets.UTF_8), Fixture.class);
            var mods = new TreeMap<String, String>();
            ModList.get().getMods().forEach(mod -> mods.put(mod.getModId(), mod.getVersion().toString()));
            trace.add(Map.ofEntries(Map.entry("type", "header"), Map.entry("design", fixture.name()),
                Map.entry("profileId", fixture.profile_id()), Map.entry("mods", mods),
                Map.entry("fixtureSha256", HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes))),
                Map.entry("disableStress", AllConfigs.server().kinetics.disableStress.get()),
                Map.entry("javaMajor", System.getProperty("java.specification.version")),
                Map.entry("turnIntervalGt", TURN_INTERVAL), Map.entry("switchTick", SWITCH_TICK),
                Map.entry("inputTick", INPUT_TICK), Map.entry("lastTick", LAST_TICK),
                Map.entry("source", "HandCrankBlockEntity.turn(false)")));
            rigs.add(new Rig(event.getServer(), fixture, "run", 98));
            rigs.add(new Rig(event.getServer(), fixture, "stop", 130));
            for (Rig rig : rigs) {
                trace.add(rig.placed());
            }
            active = true;
        } catch (Exception | LinkageError problem) {
            failed(problem);
        }
    }

    private void tick(TickEvent.ServerTickEvent event) {
        if (!active || event.phase != TickEvent.Phase.END || ++tick < 0) {
            return;
        }
        try {
            for (Rig rig : rigs) {
                if (tick == SWITCH_TICK && rig.mode.equals("stop")) {
                    rig.powerSwitch(rig.fixture.control().stimuli().get("stop") > 0);
                }
                if (tick % TURN_INTERVAL == 0 && rig.fixture.shaft_source().continuously_cranked()) {
                    rig.drive().turn(false);
                }
                if (tick == INPUT_TICK) {
                    trace.add(rig.feed());
                }
                trace.add(rig.sample(tick));
            }
            if (tick == LAST_TICK) {
                active = false;
                Path pending = output.resolveSibling("game.pending.jsonl");
                Files.write(pending, trace.stream().map(JSON::toJson).toList());
                Files.move(pending, output);
                System.out.println("MCE_CREATE_PROBE completed " + output.getFileName());
            }
        } catch (Exception | LinkageError problem) {
            failed(problem);
        }
    }

    private void failed(Throwable problem) {
        active = false;
        problem.printStackTrace();
        try {
            Files.writeString(output.resolveSibling("probe-error.txt"), problem.toString());
        } catch (IOException writeError) {
            writeError.printStackTrace();
        }
    }

    private static final class Rig {
        final Fixture fixture;
        final String mode;
        final MinecraftServer server;
        final ServerLevel level;
        final int originX;
        final Map<String, Placement> placements = new LinkedHashMap<>();

        Rig(MinecraftServer server, Fixture fixture, String mode, int originX) {
            this.server = server;
            this.level = server.m_129783_(); // overworld
            this.fixture = fixture;
            this.mode = mode;
            this.originX = originX;
            fixture.placements().forEach(p -> placements.put(p.id(), p));
            runCommand("forceload add " + originX + " 98");
            for (Placement placement : fixture.placements().stream()
                .sorted(java.util.Comparator.comparingInt(p -> p.position()[1])).toList()) {
                place(placement, placement.state());
            }
        }

        private BlockPos pos(String id) {
            int[] at = placements.get(id).position();
            return new BlockPos(originX + at[0], 96 + at[1], 98 + at[2]);
        }

        private int runCommand(String command) {
            return server.m_129892_().m_230957_(server.m_129893_().m_81324_(), command);
        }

        private void place(Placement placement, Map<String, String> properties) {
            int[] at = placement.position();
            String states = properties.entrySet().stream().sorted(Map.Entry.comparingByKey())
                .map(p -> p.getKey() + "=" + p.getValue()).collect(Collectors.joining(","));
            String block = placement.block() + (states.isEmpty() ? "" : "[" + states + "]");
            String command = "setblock " + (originX + at[0]) + " " + (96 + at[1]) + " " + (98 + at[2]) + " " + block;
            if (runCommand(command) != 1) {
                throw new IllegalStateException("Placement failed: " + command);
            }
        }

        void powerSwitch(boolean enabled) {
            Placement lever = placements.get(fixture.control().source());
            Map<String, String> properties = new TreeMap<>(lever.state());
            properties.put("powered", Boolean.toString(enabled));
            place(lever, properties);
        }

        HandCrankBlockEntity drive() {
            return (HandCrankBlockEntity) level.m_7702_(pos(fixture.shaft_source().id()));
        }

        DepotBlockEntity depot() {
            return (DepotBlockEntity) level.m_7702_(pos(fixture.work().input_site()));
        }

        IItemHandler inventory() {
            return depot().getCapability(ForgeCapabilities.ITEM_HANDLER, null)
                .orElseThrow(() -> new IllegalStateException("Depot item handler missing"));
        }

        Map<String, Object> placed() {
            Map<String, String> states = new TreeMap<>();
            placements.keySet().forEach(id -> states.put(id, level.m_8055_(pos(id)).toString()));
            return Map.of("type", "placements", "mode", mode, "origin", new int[] {originX, 96, 98}, "states", states);
        }

        Map<String, Object> feed() {
            var ingot = new ItemStack(ForgeRegistries.ITEMS.getValue(new ResourceLocation("minecraft:iron_ingot")), 1);
            var press = (MechanicalPressBlockEntity) level.m_7702_(pos(fixture.work().shaft()));
            String recipe = press.getRecipe(ingot).map(value -> value.m_6423_().toString()).orElse("missing");
            int remaining = inventory().insertItem(0, ingot, false).m_41613_();
            return Map.of("type", "input", "mode", mode, "tick", INPUT_TICK, "item", "minecraft:iron_ingot",
                "offered", 1, "accepted", 1 - remaining, "remainder", remaining, "recipe", recipe);
        }

        Map<String, Object> sample(int tick) {
            Map<String, Object> shafts = new TreeMap<>();
            for (String id : placements.keySet()) {
                if (level.m_7702_(pos(id)) instanceof KineticBlockEntity kinetic) {
                    shafts.put(id, rotation(kinetic));
                }
            }
            var itemHandler = inventory();
            List<Map<String, Object>> slots = new ArrayList<>();
            for (int i = 0; i < itemHandler.getSlots(); i++) {
                slots.add(stack(itemHandler.getStackInSlot(i)));
            }
            return Map.of("type", "sample", "mode", mode, "tick", tick, "worldTick", level.m_46467_(),
                "shafts", shafts, "leverState", level.m_8055_(pos(fixture.control().source())).toString(),
                "clutchState", level.m_8055_(pos(fixture.control().target())).toString(),
                "held", stack(depot().getHeldItem()), "inventory", slots);
        }
    }

    private static Map<String, Object> stack(ItemStack item) {
        return item.m_41619_() ? Map.of("item", "minecraft:air", "count", 0)
            : Map.of("item", ForgeRegistries.ITEMS.getKey(item.m_41720_()).toString(), "count", item.m_41613_());
    }

    private static Map<String, Object> rotation(KineticBlockEntity shaft) {
        var data = shaft.m_187482_();  // saveWithoutMetadata, including Create's current Network state
        var network = data.m_128469_("Network");
        Map<String, Object> values = new LinkedHashMap<>();
        values.put("theoreticalRpm", shaft.getTheoreticalSpeed());
        values.put("effectiveRpm", shaft.getSpeed());
        values.put("generatedRpm", shaft.getGeneratedSpeed());
        values.put("overstressed", shaft.isOverStressed());
        values.put("source", shaft.source == null ? null : shaft.source.toString());
        values.put("network", data.m_128441_("Network") ? Map.of("id", network.m_128454_("Id"),
            "capacitySu", network.m_128457_("Capacity"), "loadSu", network.m_128457_("Stress"),
            "size", network.m_128451_("Size")) : null);
        return values;
    }
}
