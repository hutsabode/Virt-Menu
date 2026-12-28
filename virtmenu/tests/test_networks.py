"""Wi-Fi: what a network asks for, and the connections that are made for it."""
import pytest

pytest.importorskip("gi")
from virtmenu import wifi  # noqa: E402

NM = wifi.NM
if NM is None:
    pytest.skip("no libnm", allow_module_level=True)
F = getattr(NM, "80211ApSecurityFlags")


def test_what_a_network_asks_for():
    assert wifi.kind_of(0, 0, 0) == wifi.OPEN and wifi.kind_of(1, 0, 0) == wifi.WEP
    assert wifi.kind_of(1, 0, F.KEY_MGMT_PSK | F.KEY_MGMT_SAE) == wifi.PSK and wifi.kind_of(1, 0, F.KEY_MGMT_SAE) == wifi.SAE
    assert wifi.kind_of(1, 0, F.KEY_MGMT_802_1X) == wifi.LOGIN and wifi.kind_of(0, 0, F.KEY_MGMT_OWE) == wifi.OWE


def test_bad_passwords_are_caught_before_connecting():
    assert wifi.problem_with(wifi.PSK, "short") and not wifi.problem_with(wifi.PSK, "long enough") and not wifi.problem_with(wifi.PSK, "a" * 64)
    assert wifi.problem_with(wifi.PSK, "x" * 64) and wifi.problem_with(wifi.SAE, "") and not wifi.problem_with(wifi.SAE, "abc")
    assert "user" in wifi.problem_with(wifi.LOGIN, "x", "") and not wifi.problem_with(wifi.OPEN, "")


@pytest.mark.parametrize("kind", [wifi.OPEN, wifi.OWE, wifi.PSK, wifi.SAE, wifi.LOGIN, wifi.WEP])
def test_new_connections_are_what_networkmanager_accepts(kind):
    c = wifi.settings("Café näh", kind, "abcdefghij123", "hal", hidden=True)
    assert c.verify()
    assert wifi.name_of(c.get_setting_wireless().get_ssid()) == "Café näh" and c.get_setting_wireless().get_hidden()
    s = c.get_setting_wireless_security()
    assert (s is None) == (kind == wifi.OPEN)
    if kind in (wifi.PSK, wifi.SAE):
        assert s.get_psk() == "abcdefghij123" and s.get_key_mgmt() == kind
