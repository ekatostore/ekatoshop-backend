"""Locations show what IP data gets right - country and network ("Ghana · MTN") - never a
guessed town."""
import pytest

from apps.accounts import clientinfo


@pytest.mark.parametrize("org,name", [
    ("SCANCOM PLC", "MTN"),
    ("MTN Ghana", "MTN"),
    ("Vodafone Ghana", "Telecel"),
    ("Ghana Telecom", "Telecel"),
    ("Millicom Ghana Company Limited", "AirtelTigo"),
    ("Hetzner Online GmbH", "Hetzner (data centre)"),
    ("Amazon.com, Inc.", "Amazon (data centre)"),
    ("SOME LOCAL ISP LIMITED", "Some Local Isp"),
    ("", None),
])
def test_network_names_people_recognise(org, name):
    assert clientinfo.network_name(org) == name


class FakeReader:
    def __init__(self, rec):
        self.rec = rec

    def get(self, ip):
        return self.rec


def test_label_is_country_and_network_not_the_town(monkeypatch):
    city = {"city": {"names": {"en": "Prestea"}}, "country": {"iso_code": "GH", "names": {"en": "Ghana"}}}
    monkeypatch.setattr(clientinfo, "_reader", lambda: FakeReader(city))
    monkeypatch.setattr(clientinfo, "_asn_reader", lambda: FakeReader({"autonomous_system_organization": "SCANCOM PLC"}))
    loc = clientinfo.locate("41.66.200.12")
    assert loc["label"] == "Ghana · MTN" and loc["country_code"] == "GH" and "Prestea" not in loc["label"]


def test_without_the_network_database_it_shows_the_country(monkeypatch):
    city = {"country": {"iso_code": "GH", "names": {"en": "Ghana"}}}
    monkeypatch.setattr(clientinfo, "_reader", lambda: FakeReader(city))
    monkeypatch.setattr(clientinfo, "_asn_reader", lambda: None)
    assert clientinfo.locate("41.66.200.12")["label"] == "Ghana"
