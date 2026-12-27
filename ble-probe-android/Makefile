# BLE Probe — framework-only build, same recipe as Stillwatch WX.
SDK ?= $(HOME)/Android/Sdk
BUILD_TOOLS ?= $(SDK)/build-tools/37.0.0
ANDROID_JAR ?= $(SDK)/platforms/android-36/android.jar
KEYSTORE ?= $(HOME)/.android/debug.keystore

BUILD := build
SRC := src/dev/portal/bleprobe/MainActivity.java src/dev/portal/bleprobe/ProbeService.java src/dev/portal/bleprobe/BootReceiver.java
CLASSES := $(BUILD)/classes
CLASSES_JAR := $(BUILD)/bleprobe-classes.jar
DEX := $(BUILD)/classes.dex
UNSIGNED := $(BUILD)/bleprobe-unsigned.apk
ALIGNED := $(BUILD)/bleprobe-aligned.apk
APK := $(BUILD)/bleprobe.apk

.PHONY: all clean
all: $(APK)

$(APK): $(UNSIGNED)
	$(BUILD_TOOLS)/zipalign -f 4 $(UNSIGNED) $(ALIGNED)
	$(BUILD_TOOLS)/apksigner sign --ks $(KEYSTORE) --ks-pass pass:android \
		--key-pass pass:android --out $(APK) $(ALIGNED)
	$(BUILD_TOOLS)/apksigner verify --verbose $(APK)

$(UNSIGNED): AndroidManifest.xml $(DEX) $(wildcard res/drawable-*/icon.png)
	mkdir -p $(BUILD)
	$(BUILD_TOOLS)/aapt package -f -M AndroidManifest.xml \
		-S res -I $(ANDROID_JAR) -F $(UNSIGNED)
	cd $(BUILD) && $(BUILD_TOOLS)/aapt add \
		bleprobe-unsigned.apk classes.dex

$(DEX): $(SRC)
	mkdir -p $(BUILD) $(CLASSES)
	javac -source 8 -target 8 -cp $(ANDROID_JAR) -d $(CLASSES) $(SRC)
	cd $(CLASSES) && jar cf ../bleprobe-classes.jar .
	$(BUILD_TOOLS)/d8 --min-api 28 --output $(BUILD) $(CLASSES_JAR)

clean:
	rm -rf $(BUILD)
