import json
from app.config import parse_ssid
from app.pocket import protocol as p


def test_parse_frames():
    assert p.parse_text('0{"sid":"abc","pingInterval":25000}').type == "open"
    assert p.parse_text("2").type == "ping"
    assert p.parse_text('40{"sid":"x"}').type == "connect"
    f = p.parse_text('42["successauth",{"id":"1"}]')
    assert (f.type, f.event, f.data) == ("event", "successauth", {"id": "1"})
    f = p.parse_text('451-["updateStream",{"_placeholder":true,"num":0}]')
    assert (f.type, f.event, f.attachments) == ("binary_event", "updateStream", 1)


def test_auth_message_and_ssid():
    msg = p.auth_message("SECRET", 42, True)
    assert msg.startswith('42["auth",') and '"isDemo":1' in msg and '"uid":42' in msg and '"platform":2' in msg
    full = '42["auth",{"session":"abc123","isDemo":0,"uid":777,"platform":2}]'
    assert parse_ssid(full) == ("abc123", 777, False)
    assert parse_ssid("rawsession") == ("rawsession", None, None)


def test_payloads():
    assert p.parse_ticks([["EURUSD_otc", 1700000000.5, 1.0812]]) == [("EURUSD_otc", 1700000000.5, 1.0812)]
    assert p.parse_ticks(["EURUSD_otc", 1700000000, 1.1]) == [("EURUSD_otc", 1700000000.0, 1.1)]
    assets = p.parse_assets([[5, "EURUSD_otc", "EUR/USD OTC", "currency", 2, 92, 60, 30, 3, 1, 170, 0, [], 0, True],
                             [6, "#AAPL", "Apple", "stock", 2, 50, 60, 30, 3, 0, 170, 0, [], 0, False], "junk"])
    assert assets[0]["payout"] == 92 and assets[0]["is_otc"] and assets[0]["is_active"]
    assert assets[1]["is_active"] is False and not assets[1]["is_otc"]
    h = p.parse_history({"asset": "EURUSD_otc", "period": 60, "history": [[1, 1.1], [2, 1.2]],
                         "candles": [[60, 1.0, 1.1, 1.2, 0.9]]})
    assert h["ticks"] == [(1.0, 1.1), (2.0, 1.2)]
    assert h["candles"][0] == {"time": 60.0, "open": 1.0, "close": 1.1, "high": 1.2, "low": 0.9, "volume": 0.0}


def test_session_token_format():
    full = '42["auth",{"sessionToken":"tok123","uid":55,"lang":"fr","currentUrl":"cabinet","isChart":1}]'
    assert parse_ssid(full) == ("tok123", 55, True)
    from app.config import parse_auth_payload
    tpl = parse_auth_payload(full)
    msg = p.auth_message("tok123", 55, False, tpl)
    body = json.loads(msg[2:])
    assert body[0] == "auth" and body[1]["sessionToken"] == "tok123" and "isDemo" not in body[1]
    assert body[1]["lang"] == "fr" and "session" not in body[1]


def test_auth_payload_tolerates_truncated_copy():
    from app.config import parse_auth_payload, describe_ssid
    cut = '42["auth",{"sessionToken":"tok999","uid":"321","isDemo":1,"extra":{"a":'
    d = parse_auth_payload(cut)
    assert d["sessionToken"] == "tok999" and d["uid"] == 321
    info = describe_ssid(cut)
    assert "tok999" not in info and "sessionToken" in info


def test_env_with_new_browser_format(monkeypatch):
    from app.config import EnvSettings
    monkeypatch.setenv("PO_SSID", '42["auth",{"sessionToken":"faketoken000","uid":"12345678","lang":"fr","currentUrl":"cabinet","isChart":1}]')
    monkeypatch.setenv("PO_UID", "")
    env = EnvSettings.load()
    assert env.ssid == "faketoken000" and env.uid == 12345678 and env.has_credentials


def test_separate_real_key(monkeypatch):
    from app.config import EnvSettings
    monkeypatch.setenv("PO_SSID", '42["auth",{"sessionToken":"demotok","uid":"111","currentUrl":"cabinet/demo"}]')
    monkeypatch.setenv("PO_SSID_REAL", '42["auth",{"sessionToken":"realtok","uid":"111","currentUrl":"cabinet"}]')
    monkeypatch.setenv("PO_UID", "")
    env = EnvSettings.load()
    assert env.credentials(True)[0] == "demotok"
    assert env.credentials(False)[0] == "realtok" and env.credentials(False)[2]["currentUrl"] == "cabinet"
    monkeypatch.setenv("PO_SSID_REAL", "")
    assert EnvSettings.load().credentials(False)[0] == "demotok"
