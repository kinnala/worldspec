package dev.worldspec.baker;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.sk89q.worldedit.EditSession;
import com.sk89q.worldedit.WorldEdit;
import com.sk89q.worldedit.bukkit.BukkitAdapter;
import com.sk89q.worldedit.extent.clipboard.Clipboard;
import com.sk89q.worldedit.extent.clipboard.io.ClipboardFormat;
import com.sk89q.worldedit.extent.clipboard.io.ClipboardFormats;
import com.sk89q.worldedit.extent.clipboard.io.ClipboardReader;
import com.sk89q.worldedit.function.operation.Operation;
import com.sk89q.worldedit.function.operation.Operations;
import com.sk89q.worldedit.math.BlockVector3;
import com.sk89q.worldedit.math.transform.AffineTransform;
import com.sk89q.worldedit.session.ClipboardHolder;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import org.bukkit.Bukkit;
import org.bukkit.World;
import org.bukkit.WorldCreator;
import org.bukkit.WorldType;
import org.bukkit.plugin.java.JavaPlugin;

/**
 * Build-time helper for worldspec. Reads plugins/WorldspecBaker/bake.json, creates or loads each
 * world, pastes its schematics with the WorldEdit API, saves, writes result.json and shuts the
 * server down. It never runs on a live server.
 */
public final class BakerPlugin extends JavaPlugin {

    private final List<String> errors = new ArrayList<>();
    private final Gson gson = new GsonBuilder().setPrettyPrinting().create();

    @Override
    public void onEnable() {
        // Run once the server has finished starting, on the main thread.
        Bukkit.getScheduler().runTask(this, this::bakeAndStop);
    }

    private void bakeAndStop() {
        int pasted = 0;
        try {
            File jobFile = new File(getDataFolder(), "bake.json");
            JsonObject job = gson.fromJson(Files.readString(jobFile.toPath(), StandardCharsets.UTF_8), JsonObject.class);
            for (JsonElement el : job.getAsJsonArray("worlds")) {
                pasted += bakeWorld(el.getAsJsonObject());
            }
        } catch (Exception e) {
            errors.add("bake failed: " + e);
            getLogger().severe("bake failed: " + e);
        }
        writeResult(pasted);
        Bukkit.shutdown();
    }

    private int bakeWorld(JsonObject spec) {
        String name = spec.get("name").getAsString();
        WorldCreator creator = new WorldCreator(name).environment(environment(str(spec, "environment")));
        String seed = str(spec, "seed");
        if (seed != null) {
            creator.seed(parseSeed(seed));
        }
        String type = str(spec, "type");
        if (type != null) {
            creator.type(WorldType.valueOf(type.toUpperCase(Locale.ROOT)));
        }
        String generator = str(spec, "generator");
        if (generator != null) {
            creator.generator(generator);
        }
        World world = creator.createWorld();
        if (world == null) {
            errors.add(name + ": world could not be created or loaded");
            return 0;
        }

        int count = 0;
        JsonArray builds = spec.getAsJsonArray("builds");
        for (JsonElement b : builds) {
            JsonObject build = b.getAsJsonObject();
            String file = build.get("schematic").getAsString();
            try {
                paste(world, new File(file), build.get("x").getAsInt(), build.get("y").getAsInt(),
                        build.get("z").getAsInt(), build.get("rotate").getAsInt());
                count++;
                getLogger().info(name + ": pasted " + file);
            } catch (Exception e) {
                errors.add(name + ": " + file + ": " + e.getMessage());
                getLogger().severe(name + ": " + file + ": " + e);
            }
        }
        world.save();
        return count;
    }

    private void paste(World world, File file, int x, int y, int z, int rotate) throws IOException {
        ClipboardFormat format = ClipboardFormats.findByFile(file);
        if (format == null) {
            throw new IOException("unknown schematic format");
        }
        Clipboard clipboard;
        try (InputStream in = new FileInputStream(file); ClipboardReader reader = format.getReader(in)) {
            clipboard = reader.read();
        }
        try (EditSession session = WorldEdit.getInstance().newEditSession(BukkitAdapter.adapt(world))) {
            ClipboardHolder holder = new ClipboardHolder(clipboard);
            if (rotate != 0) {
                // Same direction as the //rotate command.
                holder.setTransform(new AffineTransform().rotateY(-rotate));
            }
            Operation operation = holder.createPaste(session)
                    .to(BlockVector3.at(x, y, z))
                    .ignoreAirBlocks(false)
                    .build();
            Operations.complete(operation);
        } catch (com.sk89q.worldedit.WorldEditException e) {
            throw new IOException(e.getMessage(), e);
        }
    }

    private void writeResult(int pasted) {
        JsonObject result = new JsonObject();
        result.addProperty("ok", errors.isEmpty());
        result.addProperty("pasted", pasted);
        JsonArray errs = new JsonArray();
        errors.forEach(errs::add);
        result.add("errors", errs);
        try {
            Files.writeString(new File(getDataFolder(), "result.json").toPath(), gson.toJson(result),
                    StandardCharsets.UTF_8);
        } catch (IOException e) {
            getLogger().severe("could not write result.json: " + e);
        }
    }

    private static String str(JsonObject o, String key) {
        JsonElement e = o.get(key);
        return e == null || e.isJsonNull() ? null : e.getAsString();
    }

    private static World.Environment environment(String env) {
        if (env == null) {
            return World.Environment.NORMAL;
        }
        return switch (env) {
            case "nether" -> World.Environment.NETHER;
            case "end" -> World.Environment.THE_END;
            default -> World.Environment.NORMAL;
        };
    }

    private static long parseSeed(String seed) {
        try {
            return Long.parseLong(seed);
        } catch (NumberFormatException e) {
            return seed.hashCode(); // same rule Minecraft uses for text seeds
        }
    }
}
