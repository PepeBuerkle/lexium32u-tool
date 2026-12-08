import json
import threading
import urllib.error
import urllib.request

import pytest

from lexium32u_tool.connection import LexiumClient, LexiumError
from lexium32u_tool.parameters import Parameter, load_parameters
from lexium32u_tool.service import DriveService
from lexium32u_tool.simulator import SimulatedDrive
from lexium32u_tool.web import create_server


# --- Simulator -----------------------------------------------------------

def test_simulator_rejects_single_register():
    assert SimulatedDrive().read_holding_registers(6916, count=1).exception_code == 3


def test_simulator_matches_real_drive_at_start():
    c = LexiumClient(SimulatedDrive())
    params = load_parameters()
    assert c.read(params["_DCOMstatus"]) == 0x6018
    assert c.read(params["_LastError"]) == 0x1301


# --- Service -------------------------------------------------------------

def _service(control=False):
    svc = DriveService(load_parameters(), poll_interval=60, control_enabled=control)
    svc.connect({"simulate": True})
    return svc


def test_service_state_snapshot():
    svc = _service()
    s = svc.state()
    assert s["connected"] and s["status"]["state"] == "Fault"
    assert s["error"]["code"] == "1301" and s["error"]["power_cycle"]
    assert set(s["live"]) == {"_p_act", "_v_act", "_I_act", "_UDC_act"}
    svc.disconnect()
    assert not svc.state()["connected"]


def test_control_locked_by_default():
    svc = _service()
    with pytest.raises(LexiumError, match="gesperrt"):
        svc.control("fault_reset")
    svc.disconnect()


def test_control_state_machine_with_simulator():
    svc = _service(control=True)
    assert svc.control("fault_reset") == "Switch on disabled"
    svc.set_exclusive(True)
    assert svc.state()["exclusive"] and "exklusiv" in svc.state()["access_info"]
    assert svc.control("enable") == "Operation enabled"
    svc.control("quick_stop")
    assert svc.state()["status"]["state"] == "Quick stop active"
    assert svc.control("disable") == "Ready to switch on"
    with pytest.raises(LexiumError, match="Unbekannte Aktion"):
        svc.control("spin")
    svc.disconnect()


def test_enable_without_exclusive_reports_why():
    svc = _service(control=True)
    svc.control("fault_reset")
    with pytest.raises(LexiumError, match="exklusiven Zugriff"):
        svc.control("enable")
    assert svc.state()["access_info"] == "Feldbus-Hauptkanal, nicht exklusiv"
    svc.disconnect()


def test_exclusive_locked_and_released_on_disconnect():
    with pytest.raises(LexiumError, match="gesperrt"):
        _service().set_exclusive(True)
    drive = SimulatedDrive()
    svc = DriveService(load_parameters(), poll_interval=60, control_enabled=True,
                       client_factory=lambda cfg: LexiumClient(drive))
    svc.connect({})
    svc.set_exclusive(True)
    assert drive.exclusive
    svc.disconnect()
    assert not drive.exclusive


def test_write_rules():
    params = load_parameters()
    params["test"] = Parameter("test", 9000, "int32", access="rw", verified=True)
    locked = DriveService(params, poll_interval=60)
    locked.connect({"simulate": True})
    with pytest.raises(LexiumError, match="gesperrt"):
        locked.write("test", 1)
    locked.disconnect()

    svc = DriveService(params, poll_interval=60, control_enabled=True)
    svc.connect({"simulate": True})
    assert svc.write("test", 1234) == 1234
    for name in ("DCOMcontrol", "AccessExcl", "JOGactivate", "PAReeprSave"):
        with pytest.raises(LexiumError, match="Steuerungs-Funktionen"):
            svc.write(name, 1)
    with pytest.raises(LexiumError, match="schreibgeschützt"):
        svc.write("_p_act", 1)
    with pytest.raises(LexiumError, match="außerhalb"):
        svc.write("JOGv_slow", 0)            # Minimum laut Handbuch 1
    assert svc.write("JOGv_slow", 120) == 120
    svc.disconnect()


def test_parameter_database_loaded():
    params = load_parameters()
    assert len(params) > 700
    jog = params["JOGv_slow"]
    assert (jog.address, jog.min, jog.default, jog.group) == (10504, 1, 60, "Betriebsart Jog")
    assert params["_I_act"].scale == 0.01 and params["_I_act"].unit == "Arms"
    assert any(o["name"] == "Jog" for o in params["DCOMopmode"].options)


def test_read_many_and_watch():
    svc = _service()
    values = svc.read_many(["JOGv_slow", "JOGv_fast", "_UDC_act"])
    assert values["JOGv_slow"]["value"] == 60 and 300 < values["_UDC_act"]["value"] < 330
    svc.set_watch(["JOGv_slow", "_IO_DI_act"])
    svc.poll_once()
    assert svc.state()["watch_values"]["JOGv_slow"]["value"] == 60
    with pytest.raises(LexiumError, match="Unbekannte"):
        svc.set_watch(["gibtsnicht"])
    svc.disconnect()


def test_device_info_and_error_memory():
    svc = _service()
    info = svc.device_info()
    assert info["firmware"] == "PR0912.00 V01.23.45"
    errors = svc.error_memory()
    assert [e["code"] for e in errors] == ["1301", "7903"]
    assert errors[0]["class"] == 4 and "STO" in errors[0]["text"]
    assert svc.error_memory() == errors          # Lesezeiger wird jedes Mal zurückgesetzt
    svc.disconnect()


def test_status_extras():
    svc = _service()
    s = svc.state()
    assert s["io"]["di"] == 0b000101 and s["control_mode"] in ("Feldbus", "–")
    assert s["status"]["halt"] is False
    svc.disconnect()


def test_eeprom_requires_control():
    with pytest.raises(LexiumError, match="gesperrt"):
        _service().save_eeprom()
    svc = _service(control=True)
    svc.save_eeprom()
    svc.disconnect()


def _enabled_service():
    svc = _service(control=True)
    svc.control("fault_reset")
    svc.set_exclusive(True)
    svc.control("enable")
    return svc


def test_jog_requires_enabled_power_stage():
    svc = _service(control=True)
    with pytest.raises(LexiumError, match="Endstufe"):
        svc.jog(1)
    svc.disconnect()


def test_jog_moves_and_watchdog_stops():
    import time
    svc = _enabled_service()
    svc.jog(1)
    assert svc.state()["opmode"]["name"] == "Jog"
    for _ in range(6):                     # Browser hält die Taste: alle 0,1 s wiederholen
        time.sleep(0.1)
        svc.jog(1)
    assert svc.read("_v_act") > 20
    time.sleep(0.8)                        # keine Wiederholung mehr → Wächter stoppt
    assert svc.state()["jogging"] == 0
    assert any("Lebenszeichen" in e["text"] for e in svc.state()["comm_log"])
    svc.jog(-1, fast=True)
    svc.jog(0)
    assert svc.state()["jogging"] == 0
    svc.disconnect()


def test_recording_csv():
    svc = _service()
    svc.start_recording()
    svc.poll_once()
    svc.poll_once()
    svc.stop_recording()
    lines = svc.recording_csv().strip().splitlines()
    assert lines[0].startswith("Zeit;_DCOMstatus;_LastError;_p_act")
    assert len(lines) == 3 and ";0x6018;1301;" in lines[1]
    svc.disconnect()


# --- Webserver -----------------------------------------------------------

@pytest.fixture
def server():
    svc = DriveService(load_parameters(), poll_interval=60)
    srv = create_server(svc, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    svc.disconnect()
    srv.server_close()


def _req(url, body=None, headers=None):
    h = {"Content-Type": "application/json", **(headers or {})}
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers=h, method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.status, r.read()


def test_index_and_api(server):
    status, html = _req(server + "/")
    assert status == 200 and b"Lexium 32U" in html and b"Parameter" in html
    _, body = _req(server + "/api/params")
    assert any(p["name"] == "_DCOMstatus" for p in json.loads(body))
    _, body = _req(server + "/api/connect", {"simulate": True}, {"X-Lexium": "1"})
    state = json.loads(body)
    assert state["connected"] and state["status"]["raw"] == "0x6018"
    _, body = _req(server + "/api/read", {"name": "_UDC_act"}, {"X-Lexium": "1"})
    assert 300 < json.loads(body)["value"] < 330


def test_post_without_header_rejected(server):
    with pytest.raises(urllib.error.HTTPError) as exc:
        _req(server + "/api/connect", {"simulate": True})
    assert exc.value.code == 403


def test_foreign_host_rejected(server):
    with pytest.raises(urllib.error.HTTPError) as exc:
        _req(server + "/api/state", headers={"Host": "evil.example"})
    assert exc.value.code == 403


def test_control_locked_over_http(server):
    _req(server + "/api/connect", {"simulate": True}, {"X-Lexium": "1"})
    with pytest.raises(urllib.error.HTTPError) as exc:
        _req(server + "/api/control", {"action": "enable"}, {"X-Lexium": "1"})
    assert exc.value.code == 400 and "gesperrt" in json.loads(exc.value.read())["error"]


def test_lexium_port_detection_windows_and_mac():
    from types import SimpleNamespace as P
    from lexium32u_tool.connection import is_lexium_port
    win = P(vid=0x1CBE, pid=0x0002, product=None, description="USB Serial Device (COM3)")
    mac = P(vid=None, pid=None, product="Lexium32U", description="n/a")
    other = P(vid=0x0403, pid=0x6001, product="FT232R", description="USB Serial Port (COM4)")
    assert is_lexium_port(win) and is_lexium_port(mac) and not is_lexium_port(other)


def test_system_ports_hidden():
    from types import SimpleNamespace as P
    from lexium32u_tool.connection import is_system_port
    assert is_system_port(P(device="/dev/cu.Bluetooth-Incoming-Port"))
    assert is_system_port(P(device="/dev/cu.debug-console"))
    assert not is_system_port(P(device="/dev/cu.usbmodem00000000011"))
    assert not is_system_port(P(device="COM3"))


# --- Betriebsarten Profile Position / Velocity / Homing -----------------

def test_homing_methods_from_manual():
    info = _service().mode_info()
    methods = {m["value"]: m["text"] for m in info["homing_methods"]}
    assert len(methods) == 23 and methods[35] == "Positionseinstellung" and "LIMP" in methods[18]
    assert info["params"]["PPv_target"]["unit"] == "usr_v"


def test_motion_requires_control_and_enabled_drive():
    with pytest.raises(LexiumError, match="gesperrt"):
        _service().motion("pp", {"position": 0, "velocity": 60})
    svc = _service(control=True)
    with pytest.raises(LexiumError, match="Endstufe"):
        svc.motion("pv", {"velocity": 60})
    svc.disconnect()


def _wait_for(check, timeout=5.0, svc=None):
    import time
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if svc:
            svc.touch()                                      # Oberfläche fragt weiter ab
        if check():
            return True
        time.sleep(0.05)
    return False


def test_profile_position_absolute_and_relative():
    svc = _enabled_service()
    assert svc.motion("pp", {"position": 20000, "velocity": 600}) == "Profile Position"
    assert svc.state()["opmode"]["name"] == "ProfilePosition"
    assert _wait_for(lambda: (svc.poll_once(), svc.state()["motion"] is None)[1], svc=svc)
    assert svc.read("_p_act") == 20000 and svc.state()["status"]["target_reached"]
    svc.motion("pp", {"position": -5000, "velocity": 600, "relative": True})
    assert _wait_for(lambda: svc.read("_p_act") == 15000, svc=svc)
    with pytest.raises(LexiumError, match="außerhalb"):
        svc.motion("pp", {"position": 0, "velocity": 0})      # PPv_target min. 1
    svc.disconnect()


def test_profile_velocity_stop_and_watchdog():
    import time
    svc = _enabled_service()
    svc.motion("pv", {"velocity": 120})
    assert _wait_for(lambda: svc.read("_v_act") > 100, svc=svc)
    with pytest.raises(LexiumError, match="laufende Bewegung"):
        svc.jog(1)
    svc.stop_motion()
    assert _wait_for(lambda: abs(svc.read("_v_act")) < 5)
    svc.motion("pv", {"velocity": -80})
    svc.touch()
    time.sleep(2.0)                                          # Oberfläche meldet sich nicht mehr
    assert svc.state()["motion"] is None
    assert any("kein Lebenszeichen von der Oberfläche" in e["text"] for e in svc.state()["comm_log"])
    assert _wait_for(lambda: abs(svc.read("_v_act")) < 5)
    svc.disconnect()


def test_homing_and_position_setting():
    svc = _enabled_service()
    assert not svc.state()["status"]["ref_ok"]
    svc.motion("hm", {"method": 35, "position": 1234})
    svc.poll_once()
    assert svc.read("_p_act") == 1234 and svc.state()["status"]["ref_ok"]
    svc.motion("hm", {"method": 17, "velocity": 50})
    assert _wait_for(lambda: (svc.poll_once(), svc.state()["motion"] is None)[1], svc=svc)
    assert svc.read("_p_act") == 0 and svc.state()["status"]["ref_ok"]   # HMp_home = 0
    with pytest.raises(LexiumError, match="gibt es laut Handbuch nicht"):
        svc.motion("hm", {"method": 5})
    svc.disconnect()


def test_motion_over_http(server):
    _req(server + "/api/connect", {"simulate": True}, {"X-Lexium": "1"})
    _, body = _req(server + "/api/modes")
    assert len(json.loads(body)["homing_methods"]) == 23
    with pytest.raises(urllib.error.HTTPError) as exc:
        _req(server + "/api/motion", {"mode": "pv", "velocity": 10}, {"X-Lexium": "1"})
    assert exc.value.code == 400 and "gesperrt" in json.loads(exc.value.read())["error"]
