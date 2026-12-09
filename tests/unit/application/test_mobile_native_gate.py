"""An OTA bundle must not be handed to a shell that cannot run it.

v096 shipped the Android back button fix as JS while the `@capacitor/app`
plugin it needs stayed out of the installed APK. The bundle installed cleanly,
nothing failed, and the back button silently kept closing the app. This gate is
what stops that from happening again.
"""

from __future__ import annotations

from src.interfaces.http.routers.mobile import _parse_version, cannot_take_ota, needs_native_update

BUNDLE_NEEDING_NATIVE = {"version": "0.0.983", "minNativeBuild": 982}
PURE_WEB_BUNDLE = {"version": "0.0.983"}


def test_a_shell_older_than_the_floor_is_blocked():
    assert needs_native_update(BUNDLE_NEEDING_NATIVE, 1) is True


def test_a_shell_at_the_floor_is_allowed():
    assert needs_native_update(BUNDLE_NEEDING_NATIVE, 982) is False


def test_a_newer_shell_is_allowed():
    assert needs_native_update(BUNDLE_NEEDING_NATIVE, 1000) is False


def test_a_shell_that_cannot_report_its_build_counts_as_too_old():
    # Only the APKs predating the plugin that reports the build fail to report
    # it — exactly the ones that need replacing.
    assert needs_native_update(BUNDLE_NEEDING_NATIVE, None) is True


def test_a_bundle_with_no_floor_runs_anywhere():
    assert needs_native_update(PURE_WEB_BUNDLE, None) is False
    assert needs_native_update(PURE_WEB_BUNDLE, 1) is False


def test_a_malformed_floor_does_not_lock_everyone_out():
    # A typo in version.json must not brick updates for the whole fleet.
    assert needs_native_update({"minNativeBuild": "no"}, 1) is False


def test_a_floor_written_as_a_string_still_gates():
    assert needs_native_update({"minNativeBuild": "982"}, 1) is True


def test_two_part_versions_compare_against_three_part_ones():
    # The old parser raised IndexError on "1.0" and fell back to (0,0,0),
    # which made every release look newer than it.
    assert _parse_version("1.0") == (1, 0, 0)
    assert _parse_version("0.0.982") == (0, 0, 982)
    assert _parse_version("0.0.983") > _parse_version("0.0.982")


def test_an_unparseable_version_does_not_raise():
    assert _parse_version("beta") == (0, 0, 0)


OTA_FLOOR = {"version": "0.0.990", "minOtaVersion": "0.0.990"}


def test_a_bundle_whose_updater_sends_no_checksum_must_reinstall():
    # 0.0.987–0.0.989 run updater 8 (checksum required) but never send one.
    assert cannot_take_ota(OTA_FLOOR, "0.0.989") is True
    assert cannot_take_ota(OTA_FLOOR, "0.0.987") is True


def test_a_bundle_at_or_past_the_ota_floor_updates_normally():
    assert cannot_take_ota(OTA_FLOOR, "0.0.990") is False
    assert cannot_take_ota(OTA_FLOOR, "0.0.991") is False


def test_no_ota_floor_means_everyone_can_update():
    assert cannot_take_ota({"version": "0.0.990"}, "0.0.900") is False
