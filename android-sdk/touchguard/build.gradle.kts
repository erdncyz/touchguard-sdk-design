import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    id("com.android.library")
    id("org.jetbrains.kotlin.android")
    `maven-publish`
}

android {
    namespace = "com.touchguard"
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
        // No BuildConfig, no resources, no shaders. The SDK ships code only, so it adds nothing to
        // the host's resource table and cannot collide with host resource names.
        buildConfig = false
        resValues = false
        shaders = false
    }

    testOptions {
        // Without this, every stub in the unit-test `android.jar` throws "not mocked" — including
        // `android.util.Log`. That makes the SDK's fail-safe paths (§85) the *only* paths a unit
        // test cannot enter, since each one logs a warning on its way to returning a safe value.
        // Defaulting them to no-ops is what lets those paths be tested at all.
        unitTests.isReturnDefaultValues = true
        unitTests.all {
            it.testLogging { events("passed", "skipped", "failed") }
        }
    }

    publishing {
        // Release only. A debug AAR of a security-relevant SDK on a public repository invites
        // someone to ship it by accident, and `debugSnapshot()` exposes behavioral detail that
        // is fine for a developer dashboard and not fine in production.
        singleVariant("release") {
            withSourcesJar()
        }
    }
}

publishing {
    publications {
        // `afterEvaluate` is required, not stylistic: AGP creates the `release` software component
        // during its own evaluation, so referencing it any earlier resolves to null.
        afterEvaluate {
            create<MavenPublication>("release") {
                from(components["release"])
                artifactId = "touchguard"
            }
        }
    }
}

kotlin {
    // Every public declaration must state its visibility and return type explicitly. This is an
    // SDK: an accidentally-public symbol becomes a support obligation.
    explicitApi()
    compilerOptions {
        jvmTarget.set(JvmTarget.JVM_17)
        allWarningsAsErrors.set(true)
    }
}

dependencies {
    // The engine. Exposed as `api` because the host reads its types (TouchClassification,
    // ClassificationReason) straight off the result.
    api(project(":touchguard-core"))

    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")
    // Only for the installation id at rest. Nothing else is persisted.
    implementation("androidx.security:security-crypto:1.1.0-alpha06")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.jetbrains.kotlinx:kotlinx-coroutines-test:1.10.2")
}
