plugins {
    java
}

group = "dev.worldspec"
version = "0.1.0"

// Match these to the Paper and WorldEdit versions in your plugins.lock.
// Paper API versions look like 26.3.build.265-stable (1.21.x: 1.21.8-R0.1-SNAPSHOT).
val paperApi = providers.gradleProperty("paperApi").getOrElse("26.3.build.265-stable")
val worldEdit = providers.gradleProperty("worldEdit").getOrElse("7.4.6")

repositories {
    mavenCentral()
    maven("https://repo.papermc.io/repository/maven-public/")
    maven("https://maven.enginehub.org/repo/")
}

dependencies {
    compileOnly("io.papermc.paper:paper-api:$paperApi")
    compileOnly("com.sk89q.worldedit:worldedit-bukkit:$worldEdit") { isTransitive = false }
    compileOnly("com.sk89q.worldedit:worldedit-core:$worldEdit") { isTransitive = false }
}

java {
    // Paper 26.x APIs are compiled for Java 25. Use 21 only for 1.21.x servers.
    toolchain.languageVersion.set(JavaLanguageVersion.of(providers.gradleProperty("javaVersion").getOrElse("25").toInt()))
}

tasks.processResources {
    filesMatching("plugin.yml") { expand("version" to project.version) }
}

tasks.jar {
    archiveFileName.set("worldspec-baker.jar")
}
