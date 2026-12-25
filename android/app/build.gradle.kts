plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
}

// Push rings need Firebase. Without app/google-services.json the app still builds and works:
// it checks the server for waiting calls when opened, and keeps local backup alarms.
val hasFirebase = file("google-services.json").exists()
if (hasFirebase) apply(plugin = "com.google.gms.google-services")

android {
    namespace = "org.lifepilot.app"
    compileSdk {
        version = release(37) { minorApiLevel = 2 }
    }

    defaultConfig {
        applicationId = "org.lifepilot.app"
        minSdk = 29
        targetSdk = 37
        versionCode = 3
        versionName = "0.7.0"
        buildConfigField("boolean", "HAS_FIREBASE", hasFirebase.toString())
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    // In India and some other countries, Google blocks a downloaded app that could read texts or notifications. So the app
    // you install with a tap leaves that out, and the full one is installed from a computer (docs/android.md).
    flavorDimensions += "reads"
    productFlavors {
        create("standard") { dimension = "reads"; isDefault = true }
        create("full") { dimension = "reads" }
    }

    // One app file for phones, and one for the emulator, so neither carries the other's voice library.
    splits.abi {
        isEnable = true
        reset()
        include("arm64-v8a", "x86_64")
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    buildTypes {
        // What goes on your phone: much quicker and a third of the size. It carries this computer's debug key, because
        // an update only installs over an app that was signed with the same one.
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "rules.pro")
            signingConfig = signingConfigs.getByName("debug")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    testOptions {
        unitTests.isIncludeAndroidResources = true
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2026.12.00")
    implementation(composeBom)
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.activity:activity-compose:1.13.1")
    implementation("androidx.fragment:fragment-ktx:1.9.2")
    implementation("androidx.core:core-ktx:1.20.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.11.0")
    implementation("com.squareup.okhttp3:okhttp:5.5.1")
    implementation("io.github.webrtc-sdk:android:150.7871.10")
    implementation("com.google.firebase:firebase-messaging:26.0.3")
    implementation("com.google.ai.edge.litert:litert:1.4.2")            // runs the small "Hey Jarvis" model on the phone

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20261213")
    testImplementation("org.robolectric:robolectric:4.18.1")        // Android itself, for tests on this computer
    testImplementation(composeBom)
    testImplementation("androidx.compose.ui:ui-test-junit4")
    debugImplementation("androidx.compose.ui:ui-test-manifest")

    androidTestImplementation("androidx.test:runner:1.7.0")
    androidTestImplementation("androidx.test.ext:junit:1.3.0")
}
