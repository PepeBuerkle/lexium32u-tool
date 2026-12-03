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
    svc.control("fault_reset")
    assert svc.state()["status"]["state"] == "Switch on disabled"
    svc.control("enable")
    assert svc.state()["status"]["state"] == "Operation enabled"
    svc.control("quick_stop")
    assert svc.state()["status"]["state"] == "Quick stop active"
    svc.control("disable")
    assert svc.state()["status"]["state"] == "Ready to switch on"
    with pytest.raises(LexiumError, match="Unbekannte Aktion"):
        svc.control("spin")
    svc.disconnect()


def test_write_rules():
    params = load_parameters()
    params["test"] = Parameter("test", 9000, "int32", access="rw", verified=True)
    svc = DriveService(params, poll_interval=60)
    svc.connect({"simulate": True})
    assert svc.write("test", 1234) == 1234
    with pytest.raises(LexiumError, match="Steuerwort"):
        svc.write("DCOMcontrol", 6)
    with pytest.raises(LexiumError, match="schreibgeschützt"):
        svc.write("_p_act", 1)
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
    assert status == 200 and b"Lexium 32U Tool" in html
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
