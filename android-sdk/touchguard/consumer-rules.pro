# Consumer rules applied to every app that ships TouchGuard.
#
# The SDK does no reflection and has no serialization framework, so almost nothing needs keeping.
# The public entry points are kept so that an integrator calling them from Java, or through a
# dynamic-feature boundary, cannot have them stripped or renamed out from under them.
-keep public class com.touchguard.TouchGuard { public *; }
-keep public class com.touchguard.TouchGuardConfig { public *; }
-keep public class com.touchguard.TouchGuardResult { public *; }
-keep public enum com.touchguard.PrivacyMode { *; }
-keep public enum com.touchguard.TouchContext { *; }
-keep public class com.touchguard.core.TouchClassification { *; }
-keep public class com.touchguard.core.ClassificationReason { *; }

# androidx.security-crypto pulls in Tink, which references annotations that only exist on the
# compile classpath (error-prone, JSR-305). They are never loaded at runtime, so R8's "missing
# class" errors here are noise — but they fail the host's release build, not ours, which is why the
# suppression ships in the consumer rules rather than in the sample app.
-dontwarn com.google.errorprone.annotations.**
-dontwarn javax.annotation.**
-dontwarn javax.annotation.concurrent.**
