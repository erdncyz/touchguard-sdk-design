plugins {
    id("com.android.library") version "8.13.2" apply false
    id("com.android.application") version "8.13.2" apply false
    id("org.jetbrains.kotlin.jvm") version "2.4.10" apply false
    id("org.jetbrains.kotlin.android") version "2.4.10" apply false
    // Sample app only. The SDK itself has no Compose dependency and never will: a UI framework
    // in a detection library is a version conflict waiting to happen in someone's host app.
    id("org.jetbrains.kotlin.plugin.compose") version "2.4.10" apply false
}

// One coordinate and one version for both published modules, set here rather than in each
// build file so `:touchguard` and `:touchguard-core` can never be released against each other
// at mismatched versions — they share an engine ABI, so a mismatch is a runtime failure.
allprojects {
    group = "com.touchguard"
    version = providers.gradleProperty("touchguard.version").get()
}

// POM metadata for whichever modules apply `maven-publish`, written once here rather than copied
// into each build file. Consumers read this: the licence and the SCM URL are how someone auditing
// a dependency for their own compliance review finds out what they just pulled in (§98, §101).
subprojects {
    plugins.withId("maven-publish") {
        extensions.configure<PublishingExtension> {
            publications.withType<MavenPublication>().configureEach {
                pom {
                    name.set(project.name)
                    description.set(
                        when (project.name) {
                            "touchguard-core" ->
                                "TouchGuard detection engine: pure Kotlin/JVM, no Android " +
                                    "dependency, no I/O. Behavioral human-vs-automation scoring."
                            "touchguard-transport" ->
                                "Optional TouchGuard telemetry transport: signs reports with a " +
                                    "per-installation HMAC key and POSTs them to a collector the " +
                                    "host names. Carries no endpoint and no credential of its own."
                            else ->
                                "TouchGuard for Android: on-device behavioral analysis that " +
                                    "classifies interaction as HUMAN, AUTOMATION or UNKNOWN. " +
                                    "Requires no permissions and collects no device identifiers."
                        },
                    )
                    url.set("https://github.com/erdncyz/touchguard-sdk-design")
                    licenses {
                        license {
                            name.set("The Apache License, Version 2.0")
                            url.set("https://www.apache.org/licenses/LICENSE-2.0.txt")
                        }
                    }
                    developers {
                        developer {
                            id.set("touchguard")
                            name.set("TouchGuard maintainers")
                        }
                    }
                    scm {
                        url.set("https://github.com/erdncyz/touchguard-sdk-design")
                        connection.set("scm:git:https://github.com/erdncyz/touchguard-sdk-design.git")
                        developerConnection.set("scm:git:ssh://git@github.com/erdncyz/touchguard-sdk-design.git")
                    }
                }
            }
            repositories {
                // mavenLocal is always available via `publishToMavenLocal`, which is what the
                // release check in docs/android.md runs. A real remote is deliberately opt-in:
                // credentials belong in the CI environment, never in a file in the repository
                // (§95 applies to publishing credentials just as much as to runtime secrets).
                val url = providers.gradleProperty("touchguard.publish.url").orNull
                if (url != null) {
                    maven {
                        name = "release"
                        setUrl(url)
                        credentials {
                            username = providers.gradleProperty("touchguard.publish.user").orNull
                            password = providers.gradleProperty("touchguard.publish.password").orNull
                        }
                    }
                }
            }
        }
    }
}
