import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    id("org.jetbrains.kotlin.jvm")
    `maven-publish`
}

// Pure Kotlin/JVM on purpose: no `android.*` import may ever appear in this module. That is
// what lets the whole detection engine be tested on a laptop with no emulator, and what lets
// the Swift port be held to identical numbers via shared/test-vectors.
java {
    sourceCompatibility = JavaVersion.VERSION_17
    targetCompatibility = JavaVersion.VERSION_17
    // Sources ship with the artifact. The scoring is statistical and the thresholds are tuned;
    // anyone integrating this will eventually need to read why a verdict came out the way it did,
    // and sending them to a decompiler for that is not a real answer.
    withSourcesJar()
}

kotlin {
    compilerOptions {
        jvmTarget.set(JvmTarget.JVM_17)
        allWarningsAsErrors.set(true)
    }
    explicitApi()
}

dependencies {
    testImplementation("junit:junit:4.13.2")
    // Test-only. The shipped module has zero dependencies beyond the Kotlin stdlib.
    testImplementation("com.google.code.gson:gson:2.13.2")
}

publishing {
    publications {
        // Published on its own, not only as a transitive of `:touchguard`, because it is useful
        // alone: a server-side replay of recorded gestures, or an offline calibration run, needs
        // the engine and nothing Android.
        create<MavenPublication>("maven") {
            from(components["java"])
            artifactId = "touchguard-core"
        }
    }
}

tasks.withType<Test>().configureEach {
    useJUnit()
    testLogging {
        events("passed", "failed", "skipped")
        showStandardStreams = true
    }
}
