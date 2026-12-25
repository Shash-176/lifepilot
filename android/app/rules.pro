# Names stay as they are: the source is public, and a log has to be readable.
-dontobfuscate

# Reached from native code, which the shrinker can't see.
-keep class org.webrtc.** { *; }
-keep class org.jni_zero.** { *; }
-keep class org.tensorflow.lite.** { *; }
-dontwarn org.tensorflow.lite.**
-dontwarn org.jni_zero.JniZeroJni
