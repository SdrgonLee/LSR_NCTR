from __future__ import annotations

import unittest

from custom_components.nctr60wifi.provision import (
    ProvisionPlan,
    check_text,
    queried_name,
    server_url,
)


class ProvisionPlanTests(unittest.TestCase):
    def test_payload_matches_nctr200_app_layout(self) -> None:
        plan = ProvisionPlan("Home24", "dummy-pass-9", "192.168.0.10")
        expected = (
            "WizFi250AirCmd:AT+WSET=0,Home24\r"
            "AT+WSEC=0,,dummy-pass-9\r"
            "AT+WNET=1\r"
            "AT+SCON=S,TCN,192.168.0.10,20000,,1\r"
            "AT+ABCD=S,TCN,http://nas.192.168.0.10.nip.io,20000,,1\r"
            "AT+FSOCK=6,15\r"
            "AT+MPROF=S\r"
        ).encode("ascii")
        self.assertEqual(plan.payload(), expected)
        self.assertEqual(plan.payload().count(b"\r"), 7)
        self.assertEqual(plan.payload().count(b"\n"), 0)

    def test_masked_lines_hide_password(self) -> None:
        plan = ProvisionPlan("Home24", "dummy-pass-9", "192.168.0.10")
        self.assertEqual(plan.lines(mask=True)[1], "AT+WSEC=0,,************")
        self.assertNotIn("dummy-pass-9", "\n".join(plan.lines(mask=True)))
        self.assertIn("dummy-pass-9", "\n".join(plan.lines()))

    def test_lookup_name_inserts_four_after_three_characters(self) -> None:
        plan = ProvisionPlan("Home24", "dummy-pass-9", "192.168.0.10")
        self.assertEqual(plan.target_url, "http://nas.192.168.0.10.nip.io")
        self.assertEqual(plan.lookup_name, "nas4.192.168.0.10.nip.io")
        self.assertEqual(queried_name("http://abc.example.com:20000/x"), "abc4.example.com")
        self.assertEqual(
            ProvisionPlan("Home24", "dummy-pass-9", "192.168.0.10", url="http://igs4.krb.co.kr").lookup_name,
            "igs44.krb.co.kr",
        )

    def test_custom_port_and_url(self) -> None:
        plan = ProvisionPlan(
            "Home24", "dummy-pass-9", "192.168.0.10", port=21000, url="http://svr.example.test"
        )
        lines = plan.lines()
        self.assertEqual(lines[3], "AT+SCON=S,TCN,192.168.0.10,21000,,1")
        self.assertEqual(lines[4], "AT+ABCD=S,TCN,http://svr.example.test,21000,,1")
        self.assertEqual(plan.lookup_name, "svr4.example.test")

    def test_rejects_values_unsafe_for_comma_separated_at_commands(self) -> None:
        bad_plans = [
            dict(ssid="Home,24", password="dummy-pass-9", server_ip="192.168.0.10"),
            dict(ssid="홈24", password="dummy-pass-9", server_ip="192.168.0.10"),
            dict(ssid="Home\n24", password="dummy-pass-9", server_ip="192.168.0.10"),
            dict(ssid="", password="dummy-pass-9", server_ip="192.168.0.10"),
            dict(ssid="Home24", password="pass,word", server_ip="192.168.0.10"),
            dict(ssid="Home24", password="한글암호", server_ip="192.168.0.10"),
            dict(ssid="Home24", password="", server_ip="192.168.0.10"),
            dict(ssid="Home24", password="dummy-pass-9", server_ip="192.168.0.999"),
            dict(ssid="Home24", password="dummy-pass-9", server_ip="192.168.0.10", port=0),
            dict(ssid="Home24", password="dummy-pass-9", server_ip="192.168.0.10", port=65536),
            dict(ssid="Home24", password="dummy-pass-9", server_ip="192.168.0.10", port=True),
            dict(ssid="Home24", password="dummy-pass-9", server_ip="192.168.0.10", url="http://a,b"),
            dict(ssid="Home24", password="dummy-pass-9", server_ip="192.168.0.10", url="http://ab"),
        ]
        for values in bad_plans:
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    ProvisionPlan(**values)

    def test_repr_hides_password(self) -> None:
        plan = ProvisionPlan("Home24", "dummy-pass-9", "192.168.0.10")
        self.assertNotIn("dummy-pass-9", repr(plan))

    def test_helpers(self) -> None:
        self.assertEqual(server_url("192.168.0.10"), "http://nas.192.168.0.10.nip.io")
        with self.assertRaises(ValueError):
            server_url("not-an-ip")
        with self.assertRaises(ValueError):
            queried_name("http://ab")
        with self.assertRaises(ValueError):
            check_text("x", "a,b")
        self.assertEqual(check_text("x", "Home 24"), "Home 24")


if __name__ == "__main__":
    unittest.main()
