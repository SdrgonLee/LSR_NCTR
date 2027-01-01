from __future__ import annotations

import unittest

from custom_components.nctr60wifi import messages as m
from custom_components.nctr60wifi.profiles import (
    CANDIDATE,
    PROFILES,
    REFERENCE,
    NCTR200_REFERENCE,
    NCTR60WIFI_CANDIDATE,
)


def make_state_body() -> bytearray:
    body = bytearray(103)
    body[0] = 0x82
    body[10] = 35
    body[14] = 45
    body[16] = 22
    body[32] = 24
    body[48] = 50  # NCTR-60WIFI candidate: heating water target
    body[49] = 40  # NCTR-60WIFI candidate: hot water target
    body[62] = 2
    return body


class StateParsingTests(unittest.TestCase):
    def test_parse_state_named_offsets(self) -> None:
        report = m.parse_state(NCTR60WIFI_CANDIDATE, bytes(make_state_body()))
        self.assertEqual(
            report,
            m.StateReport(
                flags=0x82,
                heating_water_current=35,
                ondol_target=45,
                hot_water_target=40,
                room_current=22,
                room_target=24,
                burner_level=2,
                heating_water_target=50,
            ),
        )

    def test_reference_profile_keeps_its_own_hot_water_offset(self) -> None:
        body = make_state_body()
        body[15] = 60
        report = m.parse_state(NCTR200_REFERENCE, bytes(body))
        self.assertEqual(report.hot_water_target, 60)
        self.assertIsNone(report.heating_water_target)

    def test_parse_state_rejects_other_lengths(self) -> None:
        self.assertIsNone(m.parse_state(NCTR60WIFI_CANDIDATE, b"\x00" * 102))
        self.assertIsNone(m.parse_state(NCTR60WIFI_CANDIDATE, b"\x00" * 104))

    def test_mode_and_power_flags(self) -> None:
        profile = NCTR60WIFI_CANDIDATE
        self.assertEqual(m.mode_of(profile, 0x00), "ondol")
        self.assertEqual(m.mode_of(profile, 0x01), "room")
        self.assertEqual(m.mode_of(profile, 0xC2), "reservation")
        self.assertEqual(m.mode_of(profile, 0x04), "away")
        self.assertIsNone(m.mode_of(profile, 0x09))
        self.assertTrue(m.power_of(0x82))
        self.assertTrue(m.power_of(0xC1))
        self.assertTrue(m.power_of(0x04))
        self.assertFalse(m.power_of(0x10))
        self.assertFalse(m.power_of(0x00))

    def test_message_names(self) -> None:
        self.assertEqual(m.message_name(0x01FF), "state")
        self.assertEqual(m.message_name(0x0003), "keepalive")
        self.assertEqual(m.message_name(0x7777), "unknown")


class CommandBodyTests(unittest.TestCase):
    profile = NCTR60WIFI_CANDIDATE

    def test_reference_bodies(self) -> None:
        p = self.profile
        cases = [
            (m.room_body(p, 26), "010000001a00"),
            (m.power_body(True), "010000000001"),
            (m.power_body(False), "010000000002"),
            (m.ondol_body(p, 45), "000000002d00"),
            (m.hot_water_body(p, 60), "000000003c00"),
            (m.hot_water_only_body(p, 60), "000000003c00"),
            (m.heating_water_body(p, 60), "000000003c00"),
            (m.bath_body(), "000000003c00"),
            (m.away_body(), "010200000000"),
            (m.reservation_body(p, 3, 15), "01000000030f"),
        ]
        for body, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(body.hex(), expected)
                self.assertEqual(len(body), 6)

    def test_ranges_are_enforced(self) -> None:
        p = self.profile
        bad_calls = [
            lambda: m.room_body(p, 9),
            lambda: m.room_body(p, 46),
            lambda: m.room_body(p, True),
            lambda: m.ondol_body(p, 44),
            lambda: m.ondol_body(p, 86),
            lambda: m.hot_water_body(p, 34),
            lambda: m.hot_water_body(p, 61),
            lambda: m.hot_water_only_body(p, 34),
            lambda: m.heating_water_body(p, 44),
            lambda: m.heating_water_body(p, 86),
            lambda: m.reservation_body(p, 0, 15),
            lambda: m.reservation_body(p, 25, 15),
            lambda: m.reservation_body(p, 3, 9),
            lambda: m.reservation_body(p, 3, 91),
        ]
        for call in bad_calls:
            with self.subTest(call=call):
                with self.assertRaises(ValueError):
                    call()

    def test_schedule_parse_build_and_roundtrip(self) -> None:
        text = "00:00-09:00,18:00-24:00"
        slots = m.parse_schedule(text)
        self.assertEqual(len(slots), 48)
        self.assertTrue(all(slots[0:18]))
        self.assertFalse(any(slots[18:36]))
        self.assertTrue(all(slots[36:48]))
        body = m.schedule_body(slots)
        self.assertEqual(len(body), 49)
        self.assertEqual(body[0], 1)
        self.assertEqual(body[1:19], b"\x01" * 18)
        self.assertEqual(body[19:37], b"\x00" * 18)
        self.assertEqual(body[37:49], b"\x01" * 12)
        self.assertEqual(m.slots_to_text(slots), text)

    def test_schedule_edge_cases(self) -> None:
        self.assertEqual(m.parse_schedule("09:30-10:00"), tuple([0] * 19 + [1] + [0] * 28))
        self.assertEqual(m.parse_schedule("off"), tuple([0] * 48))
        self.assertEqual(m.parse_schedule(" OFF "), tuple([0] * 48))
        self.assertEqual(m.schedule_body(m.parse_schedule("off")), b"\x01" + bytes(48))
        self.assertEqual(m.slots_to_text(tuple([0] * 48)), "off")
        with self.assertRaises(ValueError):
            m.schedule_body(tuple([2] * 48))
        with self.assertRaises(ValueError):
            m.schedule_body(tuple([0] * 47))
        with self.assertRaises(ValueError):
            m.slots_to_text(tuple([0] * 47))

    def test_schedule_rejects_invalid_text(self) -> None:
        for text in (
            "",
            "   ",
            "00:00",
            "00:00-09:15",
            "24:30-24:00",
            "18:00-09:00",
            "00:00-24:00,",
            "aa:bb-01:00",
            "00:00-24:00-25:00",
        ):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    m.parse_schedule(text)


class ProfileTests(unittest.TestCase):
    def test_candidate_is_explicitly_unverified(self) -> None:
        self.assertEqual(NCTR200_REFERENCE.evidence, REFERENCE)
        self.assertEqual(NCTR60WIFI_CANDIDATE.evidence, CANDIDATE)
        self.assertIs(PROFILES["nctr60wifi"], NCTR60WIFI_CANDIDATE)
        self.assertIs(PROFILES["nctr200"], NCTR200_REFERENCE)
        self.assertIs(NCTR200_REFERENCE.saving_mode_supported, False)
        self.assertIsNone(NCTR60WIFI_CANDIDATE.saving_mode_supported)
        self.assertNotEqual(NCTR200_REFERENCE.key, NCTR60WIFI_CANDIDATE.key)
        self.assertEqual(NCTR200_REFERENCE.identity_reply, "time_reply")
        self.assertEqual(NCTR60WIFI_CANDIDATE.identity_reply, "ack")

    def test_candidate_matches_verified_v3_evidence(self) -> None:
        for name in ("identity_length", "time_reply_declared_length", "ranges"):
            with self.subTest(name=name):
                self.assertEqual(
                    getattr(NCTR60WIFI_CANDIDATE, name),
                    getattr(NCTR200_REFERENCE, name),
                )
        state = NCTR60WIFI_CANDIDATE.state
        self.assertEqual(state.length, 103)
        self.assertEqual(state.room_current, 16)
        self.assertEqual(state.room_target, 32)
        self.assertEqual(state.hot_water_target, 49)
        self.assertEqual(state.heating_water_target, 48)
        self.assertEqual(NCTR200_REFERENCE.state.hot_water_target, 15)
        self.assertIsNone(NCTR200_REFERENCE.state.heating_water_target)
        self.assertEqual(dict(NCTR60WIFI_CANDIDATE.status_modes), dict(NCTR200_REFERENCE.status_modes))


if __name__ == "__main__":
    unittest.main()
