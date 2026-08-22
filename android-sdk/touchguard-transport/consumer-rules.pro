# Consumer rules applied to every app that ships TouchGuardTransport.
#
# Nothing here is reached by reflection, so the only entries are the types a host names when it
# wires the transport up — including from Java, where a renamed constructor is a compile error the
# integrator cannot fix.
-keep public class com.touchguard.transport.HttpTelemetryTransport { public *; }
-keep public class com.touchguard.transport.HttpTelemetryTransport$Configuration { public *; }
-keep public class com.touchguard.transport.CachingIngestKeyProvider { public *; }
-keep public interface com.touchguard.transport.IngestKeyProvider { public *; }
-keep public interface com.touchguard.transport.IngestKeyStore { public *; }
-keep public interface com.touchguard.transport.HttpSender { public *; }
-keep public class com.touchguard.transport.SelfEnrollment { public *; }

# See :touchguard's consumer rules — androidx.security-crypto pulls in Tink, whose compile-only
# annotations R8 reports as missing. Repeated here because a host may depend on this module without
# depending on `:touchguard` directly through its own build file.
-dontwarn com.google.errorprone.annotations.**
-dontwarn javax.annotation.**
-dontwarn javax.annotation.concurrent.**
