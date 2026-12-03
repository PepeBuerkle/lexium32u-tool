import pytest

from lexium32u_tool.connection import LexiumClient, LexiumError
from lexium32u_tool.ds402 import StatusWord
from lexium32u_tool.parameters import Parameter, load_parameters


# --- Parameter ------------------------------------------------------------

def test_default_parameters_load():
    params = load_parameters()
    assert "DCOMstatus" in params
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


def _client():
    return LexiumClient("fake", backend=FakeBackend())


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
    assert c.read_registers(1, 1) == [7]


def test_unit_keyword_detected():
    assert _client()._unit_kw == "slave"
