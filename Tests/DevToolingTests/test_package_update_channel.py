import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[2]
CANARY_TAG = "canary-20261025-0415-100-2"


@unittest.skipUnless(sys.platform == "darwin", "App packaging uses macOS plist tools")
class PackageUpdateChannelTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="omniwm-package-channel-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        scripts = self.root / "Scripts"
        scripts.mkdir()
        shutil.copy2(SOURCE / "Scripts/package-app.sh", scripts / "package-app.sh")
        self.command(scripts / "ghostty-preflight.sh", 'printf "%s\\n" "$OMNIWM_TEST_ROOT/lib"\n')
        (scripts / "localization.py").write_text("raise SystemExit(0)\n")
        tools = self.root / "tools"
        tools.mkdir()
        for name in ("lipo", "spctl", "syspolicy_check", "xcrun"):
            self.command(tools / name, "exit 0\n")
        self.command(tools / "make", 'printf "%s\\n" "$@" > "$OMNIWM_TEST_ROOT/make-arguments"\n')
        self.command(tools / "swift", "exit 99\n")
        swiftly_bin = self.root / "swiftly/bin"
        swiftly_bin.mkdir(parents=True)
        self.command(swiftly_bin / "swift", 'printf "%s\\n" "$*" >> "$OMNIWM_TEST_ROOT/swift-arguments"\n'
                     'for arg in "$@"; do\n'
                     '  if [[ "$arg" == --show-bin-path ]]; then printf "%s\\n" "$OMNIWM_TEST_ROOT/build"; fi\n'
                     'done\n')
        self.command(tools / "ditto", 'for output in "$@"; do :; done\ntouch "$output"\n')
        self.command(tools / "codesign", 'if [[ -n "${OMNIWM_CANARY_TAG:-}" ]]; then\n'
                     '  plutil -extract OMNIWMCanaryTag raw "$OMNIWM_TEST_ROOT/dist/OmniWM.app/Contents/Info.plist" '
                     '>> "$OMNIWM_TEST_ROOT/signed-tags"\nfi\n')
        build = self.root / "build"
        build.mkdir()
        for name in ("OmniWM", "omniwmctl", "libOmniWMNowPlaying.dylib"):
            (build / name).touch()
        (build / "OmniWM_OmniWM.bundle").mkdir()
        resources = self.root / "Resources"
        (resources / "Licenses").mkdir(parents=True)
        (resources / "Licenses/Test.txt").touch()
        (resources / "AppIcon.icns").touch()
        luau = self.root / "Sources/OmniWMLuau"
        luau.mkdir(parents=True)
        for name in ("LICENSE.txt", "lua_LICENSE.txt"):
            (luau / name).touch()
        with (self.root / "Info.plist").open("wb") as handle:
            plistlib.dump({"CFBundleShortVersionString": "0.7.6", "CFBundleVersion": "88"}, handle)
        self.environment = {
            **os.environ, "PATH": f"{tools}:{os.environ['PATH']}", "OMNIWM_TEST_ROOT": str(self.root),
            "SWIFTLY_HOME_DIR": str(swiftly_bin.parent),
        }
        for key in ("OMNIWM_CANARY_TAG", "OMNIWM_APP_NAME", "OMNIWM_BUNDLE_ID"):
            self.environment.pop(key, None)

    @staticmethod
    def command(path, source):
        path.write_text("#!/bin/bash\nset -eu\n" + source)
        path.chmod(0o755)

    def package(self, tag=None, signing="true"):
        environment = dict(self.environment)
        if tag is not None:
            environment["OMNIWM_CANARY_TAG"] = tag
        return subprocess.run(
            ["bash", str(self.root / "Scripts/package-app.sh"), "release", signing],
            cwd=self.root, env=environment, text=True, capture_output=True,
        )

    def packaged_info(self):
        with (self.root / "dist/OmniWM.app/Contents/Info.plist").open("rb") as handle:
            return plistlib.load(handle)

    def test_canary_identity_is_embedded_before_signing_without_changing_stable_version(self):
        result = self.package(CANARY_TAG)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.packaged_info()["OMNIWMCanaryTag"], CANARY_TAG)
        self.assertEqual(self.packaged_info()["CFBundleShortVersionString"], "0.7.6")
        self.assertEqual(set((self.root / "signed-tags").read_text().splitlines()), {CANARY_TAG})

    def test_stable_package_has_no_canary_identity(self):
        result = self.package()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("OMNIWMCanaryTag", self.packaged_info())
        self.assertEqual((self.root / "make-arguments").read_text().splitlines(), [
            "-C", str(self.root), "release-check", "CONFIG=release",
        ])
        self.assertEqual((self.root / "swift-arguments").read_text().splitlines(), [
            "build -c release --arch arm64", "build -c release --arch arm64 --show-bin-path",
        ])

    def test_invalid_canary_identity_stops_before_building(self):
        result = self.package("v0.7.6")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid Canary release tag", result.stderr)
        self.assertFalse((self.root / "dist").exists())

    def test_unsigned_release_packages_the_app_without_signing_or_notarizing(self):
        for tool in ("codesign", "spctl", "syspolicy_check", "xcrun"):
            self.command(self.root / "tools" / tool, "exit 99\n")

        result = self.package(signing="false")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.packaged_info()["CFBundleShortVersionString"], "0.7.6")
        self.assertTrue((self.root / "dist/OmniWM.app/Contents/MacOS/OmniWM").is_file())


if __name__ == "__main__":
    unittest.main()
