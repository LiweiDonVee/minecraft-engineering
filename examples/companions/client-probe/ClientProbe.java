package mce.companionprobe;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonObject;
import java.io.File;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import net.fabricmc.loader.api.FabricLoader;

/** Checks the published mod entry points in one disposable client and world. */
public final class ClientProbe {
    private static final Gson JSON = new GsonBuilder().setPrettyPrinting().create();
    private static final String LITEMATICA = "fi.dy.masa.litematica.";
    private static final String TWEAKEROO = "fi.dy.masa.tweakeroo.";
    private static int inWorldTicks;
    private static boolean complete;
    private static Map<String, Object> pendingReceipt;
    private static String expectedHudLine;

    public static void tick(Object client) {
        if (complete) return;
        try {
            Object player = client.getClass().getField("field_1724").get(client);
            if (player == null || ++inWorldTicks < 70) return;
            if (pendingReceipt != null) {
                checkMiniHud(client);
                return;
            }
            Path bundle = Path.of(System.getProperty("mce.companion.inspection"));
            JsonObject plan = JSON.fromJson(Files.readString(bundle), JsonObject.class);
            Map<String, String> mods = new TreeMap<>();
            FabricLoader.getInstance().getAllMods().forEach(mod -> mods.put(mod.getMetadata().getId(),
                mod.getMetadata().getVersion().getFriendlyString()));

            String filename = plan.get("schematic").getAsString();
            File folder = new File("schematics");
            Class<?> schematicClass = Class.forName(LITEMATICA + "schematic.LitematicaSchematic");
            Object schematic = schematicClass.getMethod("createFromFile", File.class, String.class).invoke(null, folder, filename);
            require(schematic != null, "Litematica returned no schematic");
            int regions = (Integer) schematicClass.getMethod("getSubRegionCount").invoke(schematic);
            Object metadata = call(schematic, "getMetadata");
            int blocks = (Integer) call(metadata, "getTotalBlocks");
            List<Integer> size = blockCoordinates(call(metadata, "getEnclosingSize"));
            int[] origin = JSON.fromJson(plan.get("origin"), int[].class);
            require(regions == 1 && blocks == plan.get("blocks").getAsInt()
                && size.equals(Arrays.stream(JSON.fromJson(plan.get("size"), int[].class)).boxed().toList()), "Projection metadata differs");
            Class<?> position = Class.forName("net.minecraft.class_2338");
            Object anchor = position.getConstructor(int.class, int.class, int.class).newInstance(origin[0], origin[1], origin[2]);
            Class<?> placementClass = Class.forName(LITEMATICA + "schematic.placement.SchematicPlacement");
            Object placement = placementClass.getMethod("createFor", schematicClass, position, String.class, boolean.class, boolean.class)
                .invoke(null, schematic, anchor, "MCE field inspection", true, true);
            Object manager = Class.forName(LITEMATICA + "data.DataManager").getMethod("getSchematicPlacementManager").invoke(null);
            manager.getClass().getMethod("addSchematicPlacement", placementClass, boolean.class).invoke(manager, placement, false);
            require(((List<?>) call(manager, "getAllSchematicsPlacements")).contains(placement), "Placement was not registered");
            List<Integer> placed = blockCoordinates(call(placement, "getOrigin"));
            require(placed.equals(Arrays.stream(origin).boxed().toList()), "Placement origin differs");

            boolean standalone = mods.containsKey("freecam");
            Object camera = startCamera(standalone);
            require(camera != null && camera != player && call(client, "method_1560") == camera, "Free camera is not active");
            List<Map<String, Object>> cameraChecks = new ArrayList<>();
            List<Double> playerBefore = entityCoordinates(player);
            for (var entry : plan.getAsJsonArray("waypoints")) {
                JsonObject waypoint = entry.getAsJsonObject();
                List<Double> cameraBefore = entityCoordinates(camera);
                double[] target = JSON.fromJson(waypoint.get("camera"), double[].class);
                String command = waypoint.get("command").getAsString();
                if (standalone) restoreFreecamPosition(camera, target);
                else runCameraCommand(command);
                List<Double> cameraAfter = entityCoordinates(camera);
                String role = waypoint.get("role").getAsString();
                require(playerBefore.equals(entityCoordinates(player)) && !cameraBefore.equals(cameraAfter)
                    && cameraAfter.equals(Arrays.stream(target).boxed().toList()), "Only the camera should move to " + role);
                Map<String, Object> check = new LinkedHashMap<>();
                check.put("role", role);
                check.put("camera_before", cameraBefore);
                check.put("camera_after", cameraAfter);
                if (!standalone) check.put("command", command);
                cameraChecks.add(check);
            }

            Map<String, Object> receipt = new LinkedHashMap<>();
            receipt.put("status", "PASS");
            receipt.put("mods", mods);
            receipt.put("source_sha256", plan.get("source_sha256").getAsString());
            receipt.put("projection", Map.of("regions", regions, "blocks", blocks, "size", size, "origin", placed, "registered", true));
            receipt.put("camera", Map.of("waypoints", cameraChecks, "player_before", playerBefore,
                "player_after", entityCoordinates(player), "entry", standalone ? "FreeCamera.applyPosition" : "/fctp"));
            List<Double> finalCamera = entityCoordinates(camera);
            expectedHudLine = String.format("x: %.1f y: %.1f z: %.1f", finalCamera.get(0), finalCamera.get(1), finalCamera.get(2));
            pendingReceipt = receipt;
        } catch (Exception error) {
            error.printStackTrace();
            finish(client, Map.of("status", "FAIL", "error", error.toString()));
        }
    }

    private static Object startCamera(boolean standalone) throws ReflectiveOperationException {
        if (standalone) {
            Class<?> freecam = Class.forName("net.xolt.freecam.Freecam");
            freecam.getMethod("toggle").invoke(null);
            return freecam.getMethod("getFreeCamera").invoke(null);
        }
        Class<?> toggleClass = Class.forName(TWEAKEROO + "config.FeatureToggle");
        Object toggle = toggleClass.getField("TWEAK_FREE_CAMERA").get(null);
        toggleClass.getMethod("setBooleanValue", boolean.class).invoke(toggle, true);
        return Class.forName(TWEAKEROO + "util.CameraEntity").getMethod("getCamera").invoke(null);
    }

    private static void runCameraCommand(String command) throws ReflectiveOperationException {
        Class<?> dispatcher = Class.forName("net.fabricmc.fabric.impl.command.client.ClientCommandInternals");
        boolean handled = (Boolean) dispatcher.getMethod("executeCommand", String.class).invoke(null, command.substring(1));
        require(handled, "TweakerMore did not handle " + command);
    }

    private static void restoreFreecamPosition(Object camera, double[] coordinates) throws ReflectiveOperationException {
        Class<?> position = Class.forName("net.xolt.freecam.util.FreecamPosition");
        Object tripod = position.getConstructor(Class.forName("net.minecraft.class_1297")).newInstance(camera);
        position.getField("x").setDouble(tripod, coordinates[0]);
        position.getField("y").setDouble(tripod, coordinates[1]);
        position.getField("z").setDouble(tripod, coordinates[2]);
        camera.getClass().getMethod("applyPosition", position).invoke(camera, tripod);
    }

    private static void checkMiniHud(Object client) throws ReflectiveOperationException {
        Class<?> renderer = Class.forName("fi.dy.masa.minihud.event.RenderHandler");
        var lines = renderer.getDeclaredField("lines");
        lines.setAccessible(true);
        Object miniHud = renderer.getMethod("getInstance").invoke(null);
        for (Object line : (List<?>) lines.get(miniHud)) {
            if (line.toString().startsWith(expectedHudLine)) {
                pendingReceipt.put("minihud", Map.of("displayed_coordinates", line));
                finish(client, pendingReceipt);
                return;
            }
        }
        require(inWorldTicks < 130, "MiniHUD did not produce the camera coordinate line: " + expectedHudLine
            + ". Overlay lines: " + lines.get(miniHud));
    }

    private static List<Integer> blockCoordinates(Object position) throws ReflectiveOperationException {
        return List.of((Integer) call(position, "method_10263"), (Integer) call(position, "method_10264"),
            (Integer) call(position, "method_10260"));
    }

    private static List<Double> entityCoordinates(Object subject) throws ReflectiveOperationException {
        return List.of((Double) call(subject, "method_23317"), (Double) call(subject, "method_23318"),
            (Double) call(subject, "method_23321"));
    }

    private static Object call(Object target, String method) throws ReflectiveOperationException {
        return target.getClass().getMethod(method).invoke(target);
    }

    private static void require(boolean condition, String message) {
        if (!condition) throw new IllegalStateException(message);
    }

    private static void finish(Object client, Map<String, ?> receipt) {
        complete = true;
        try {
            Files.writeString(Path.of(System.getProperty("mce.companion.receipt")), JSON.toJson(receipt) + "\n");
            call(client, "method_1592"); // MinecraftClient.scheduleStop in the pinned intermediary mappings.
        } catch (Exception error) {
            error.printStackTrace();
        }
    }

    private ClientProbe() {}
}
