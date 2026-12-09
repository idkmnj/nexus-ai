plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}
android {
    namespace = "ai.nexus.app"
    compileSdk = 34
    defaultConfig {
        applicationId = "ai.nexus.app"
        minSdk = 26
        targetSdk = 34
        versionCode = 15
        versionName = "1.0.14"
    }
    buildTypes { release { isMinifyEnabled = false } }
}
dependencies { implementation(kotlin("stdlib")) }
