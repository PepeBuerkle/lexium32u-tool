import pytest

from lexium32u_tool.connection import LexiumClient, LexiumError
from lexium32u_tool.ds402 import StatusWord
from lexium32u_tool.parameters import Parameter, load_parameters


# --- Parameter ------------------------------------------------------------

def test_default_parameters_load():
    params = load_parameters()
    assert "_DCOMstatus" in params
    assert params["_DCOMstatus"].verified
    assert not params["DCOMcontrol"].verified  # bewusst gesperrt
    assert params["_p_act"].register_count == 2


@pytest.mark.parametrize(
    "type_, value",
    [("int16", -1234), ("uint16", 65535), ("int32", -100000), ("uint32", 4_000_000_000)],
)
@pytest.mark.parametrize("hwf", [True, False])
def test_encode_decode_roundtrip(type_, value, hwf):
    p = Parameter("x", 0, type_)
    assert p.decode(p.encode(value, high_word_first=hwf), high_word_first=hwf) == value


def test_int32_word_order():
    p = Parameter("x", 0, "int32")
    assert p.encode(0x00010002) == [0x0001, 0x0002]
    assert p.encode(0x00010002, high_word_first=False) == [0x0002, 0x0001]
    assert p.decode([0xFFFF, 0xFFFE]) == -2


def test_scaling():
    p = Parameter("u", 0, "uint16", scale=0.1)
    assert p.decode([3255]) == pytest.approx(325.5)
    assert p.encode(325.5) == [3255]


def test_out_of_range():
    with pytest.raises(ValueError):
        Parameter("x", 0, "uint16").encode(70000)


# --- DS402 ----------------------------------------------------------------

@pytest.mark.parametrize(
    "raw, state",
    [
        (0x0250, "Switch on disabled"),
        (0x0231, "Ready to switch on"),
        (0x0233, "Switched on"),
        (0x0237, "Operation enabled"),
        (0x0217, "Quick stop active"),
        (0x0218, "Fault"),
    ],
)
def test_statusword_states(raw, state):
    assert StatusWord(raw).state == state


def test_statusword_flags():
    s = StatusWord(0x0288)
    assert s.fault and s.warning


# --- Client mit Fake-Backend ---------------------------------------------

class _Resp:
    def __init__(self, registers=None, error=False):
        self.registers = registers or []
        self._error = error

    def isError(self):
        return self._error


class FakeBackend:
    def __init__(self):
        self.memory: dict[int, int] = {}

    def connect(self):
        return True

    def close(self):
        pass

    def read_holding_registers(self, address, count=1, slave=1):
        return _Resp([self.memory.get(address + i, 0) for i in range(count)])

    def write_registers(self, address, values, slave=1):
        for i, v in enumerate(values):
            self.memory[address + i] = v
        return _Resp()


def _client(**kwargs):
    return LexiumClient(FakeBackend(), **kwargs)


def test_client_read_write_verified():
    c = _client()
    p = Parameter("pos", 100, "int32", access="rw", verified=True)
    c.write(p, -5000)
    assert c.read(p) == -5000


def test_client_refuses_unverified_and_readonly():
    c = _client()
    with pytest.raises(LexiumError, match="nicht als geprüft"):
        c.write(Parameter("x", 1, "uint16", access="rw"), 1)
    with pytest.raises(LexiumError, match="schreibgeschützt"):
        c.write(Parameter("x", 1, "uint16", verified=True), 1)
    c.write(Parameter("x", 1, "uint16", access="rw"), 7, allow_unverified=True)
    assert c.read_registers(1, 2) == [0, 7]


def test_unit_keyword_detected():
    assert _client()._unit_kw == "slave"


# --- 32-bit-Zugriff (LXM32U) -------------------------------------------

def test_wide_decode_uses_low_word():
    p = Parameter("s", 0, "uint16")
    assert p.wire_count(True) == 2 and p.wire_count(False) == 1
    assert p.decode([0x0000, 0x6018]) == 0x6018
    assert p.decode([0x6018, 0x0000], high_word_first=False) == 0x6018


def test_wide_signed_16bit():
    p = Parameter("i", 0, "int16")
    assert p.encode(-2, wide=True) == [0xFFFF, 0xFFFE]
    assert p.decode([0xFFFF, 0xFFFE]) == -2
    assert p.decode([0x0000, 0xFFFE]) == -2


def test_client_wide_reads_two_registers():
    backend = FakeBackend()
    backend.memory = {6916: 0x0000, 6917: 0x6018}
    c = LexiumClient(backend)
    assert c.read(Parameter("DCOMstatus", 6916, "uint16")) == 0x6018
    narrow = LexiumClient(backend, wide_access=False)
    assert narrow.read(Parameter("x", 6917, "uint16")) == 0x6018


def test_client_wide_write_uint16():
    c = _client()
    c.write(Parameter("x", 10, "uint16", access="rw", verified=True), 0x1234)
    assert c.read_registers(10, 2) == [0x0000, 0x1234]


def test_timeout_becomes_lexium_error():
    class Silent(FakeBackend):
        def read_holding_registers(self, address, count=1, slave=1):
            raise TimeoutError("no response")

    with pytest.raises(LexiumError, match="Keine Antwort"):
        LexiumClient(Silent()).read_registers(0, 2)


def test_exception_response_is_described():
    class Refusing(FakeBackend):
        def read_holding_registers(self, address, count=1, slave=1):
            r = _Resp(error=True)
            r.exception_code = 3
            return r

    with pytest.raises(LexiumError, match="Ausnahme 3"):
        LexiumClient(Refusing()).read_registers(0, 1)


# --- Fehlercodes -------------------------------------------------------

def test_error_lookup():
    from lexium32u_tool.errors import describe, load_errors

    info = load_errors()[0x1301]
    assert info.error_class == 4 and info.needs_power_cycle
    assert "Aus- und Einschalten" in describe(0x1301)
    assert describe(0) == "kein Fehler"
    assert "Handbuch" in describe(0xFFFF)


def test_lexium_status_bits():
    s = StatusWord(0x6018)
    assert s.state == "Fault"
    assert s.active_bits == ["Fault", "Voltage enabled", "x_err", "x_end"]
