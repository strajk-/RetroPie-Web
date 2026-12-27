import java.util.Properties

plugins {
    id("com.android.application")
}

// The app's own version, apart from the panel's: it goes up only when the app changes. Every panel release carries
// the current APK as RetroPie-Web-App-<version>.apk, and the app updates itself from there (Updater.java).
// Android's build number (versionCode) is the version's first number: Android installs an APK only over the same
// or a lower build number, so within 1.x.y one can go to any version, newer or older (keeping the app's data), and
// a 2.0.0 (a change older versions can't follow, such as saved data they can't read) can't be left for a 1.x.
// For trying updates locally: -PappVersion=1.0.1 builds another version, -PreleasesUrl=... reads the releases from
// elsewhere (the address of GitHub's list: /latest is added for the newest).
val appVersion = (findProperty("appVersion") as String?) ?: "1.1.0"
val releasesUrl = (findProperty("releasesUrl") as String?)
    ?: "https://api.github.com/repos/strajk-/RetroPie-Web/releases"

// The release signing key: secrets/ at the repository's root (never in git; see secrets/README.md there). Android
// installs an update only over an app signed with the same key, so releases are always signed with this one.
// Without it (anyone else building the project) a release build comes out unsigned.
val signingFile = rootProject.file("../secrets/android-signing.env")
val signing = Properties().apply { if (signingFile.exists()) signingFile.inputStream().use { load(it) } }

android {
    namespace = "io.github.strajk.retropieweb"
    compileSdk = 36

    defaultConfig {
        applicationId = "io.github.strajk.retropieweb"
        minSdk = 24          // Android 7: most Android TV boxes and TVs in use
        targetSdk = 36
        versionName = appVersion
        versionCode = appVersion.substringBefore(".").toInt()
        applicationIdSuffix = (findProperty("idSuffix") as String?) ?: ""    // a separate test copy (tests only)
        buildConfigField("String", "RELEASES_URL", "\"" + releasesUrl + "\"")
        // The Native Player's WebRTC library carries its engine for each kind of processor: phones and TV boxes
        // (64 and 32 bit ARM) in every build, the emulator's (x86_64) only in debug builds
        ndk { abiFilters += listOf("arm64-v8a", "armeabi-v7a") }
    }

    buildFeatures {
        buildConfig = true
    }

    signingConfigs {
        if (signingFile.exists()) {
            create("release") {
                storeFile = signingFile.resolveSibling(signing.getProperty("RETROPIE_WEB_KEYSTORE"))
                storePassword = signing.getProperty("RETROPIE_WEB_KEYSTORE_PASSWORD")
                keyAlias = signing.getProperty("RETROPIE_WEB_KEY_ALIAS")
                keyPassword = signing.getProperty("RETROPIE_WEB_KEYSTORE_PASSWORD")
            }
        }
    }

    buildTypes {
        debug {
            ndk { abiFilters += "x86_64" }
        }
        release {
            if (signingFile.exists()) signingConfig = signingConfigs.getByName("release")
        }
    }

    // assets/start is the start page, the same files as in the browser preview; the preview's made-up arcades
    // (preview.js) stay out of the app
    androidResources {
        ignoreAssetsPatterns += "preview.js"
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

// The Native Player (NativeVideo.java, DirectDecoder.java), the live view's player besides the browser view: Low latency (WebRTC)
// drawn by the app itself
dependencies {
    implementation("io.github.webrtc-sdk:android:150.7871.10")
}
