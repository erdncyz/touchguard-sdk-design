pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}

rootProject.name = "touchguard-android"

include(":touchguard-core")
include(":touchguard")
// Optional. The SDK works, and is fully offline, without it; see its module documentation for why
// the HTTP client and the ingest key handling are a separate artifact rather than part of :touchguard.
include(":touchguard-transport")
include(":sample-app")
