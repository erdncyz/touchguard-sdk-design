import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    id("com.android.library")
    id("org.jetbrains.kotlin.android")
    `maven-publish`
}

android {
    namespace = "com.touchguard.transport"
    compileSdk = 36
    buildToolsVersion = "36.0.0"

    defaultConfig {
        minSdk = 24
        consumerProguardFiles("consumer-rules.pro")
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        buildConfig = false
        resValues = false
        shaders = false
    }

    testOptions {
        // Same reason as `:touchguard`: `android.util.Log` is an unmocked stub in the unit-test
        // android.jar, and every fail-safe path here logs on its way to returning a safe value.
        unitTests.isReturnDefaultValues = true
        unitTests.all {
            it.testLogging { events("passed", "skipped", "failed") }
        }
    }

    publishing {
        singleVariant("release") {
            withSourcesJar()
        }
    }
}

publishing {
    publications {
        afterEvaluate {
            create<MavenPublication>("release") {
                from(components["release"])
                artifactId = "touchguard-transport"
            }
        }
    }
}

kotlin {
    explicitApi()
    compilerOptions {
        jvmTarget.set(JvmTarget.JVM_17)
        allWarningsAsErrors.set(true)
    }
}

dependencies {
    // `api`, not `implementation`: the host writes `TelemetryPayload` and `TelemetryTransport` into
    // its own code when it wires this up, so those types have to be on its compile classpath.
    api(project(":touchguard"))

    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")
    // For the ingest key at rest. Same library the SDK uses for the installation id, and the only
    // dependency this module adds: the HTTP sender, the JSON writer and the HMAC are all written
    // against the platform, so an app that already has OkHttp or Moshi gets no second copy of either.
    implementation("androidx.security:security-crypto:1.1.0-alpha06")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.jetbrains.kotlinx:kotlinx-coroutines-test:1.10.2")
}
