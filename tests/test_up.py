import sys
import unittest
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "jbd_bms"))
from jbd_up import BLOCKS, crc16_modbus, live_state, parameter_state, poll


def framed(data):
    return data + crc16_modbus(data).to_bytes(2, "little")


class Port:
    in_waiting = 0

    def __init__(self, chunks):
        self.chunks = deque(chunks)
        self.sent = []

    def reset_input_buffer(self):
        pass

    def write(self, data):
        self.sent.append(data)

    def read(self, count):
        return self.chunks.popleft() if self.chunks else b""


class UPTests(unittest.TestCase):
    def test_validated_reads_with_noise_and_wrong_crc(self):
        for block, (prefix, size) in BLOCKS.items():
            with self.subTest(block=block):
                prefix = bytes.fromhex(prefix)
                payload = bytes(range(size))
                response = framed(prefix + size.to_bytes(2, "big") + payload)
                bad = response[:-1] + bytes([response[-1] ^ 1])
                port = Port([b"noise" + bad + response[:4], response[4:33], response[33:]])
                self.assertEqual(poll(port, block), payload)
                self.assertEqual(port.sent, [framed(prefix + b"\0\0")])
                self.assertEqual(port.sent[0][1], 0x78)

    def test_timeout_and_unknown_block(self):
        port = Port([])
        with self.assertRaises(TimeoutError):
            poll(port, "live", timeout=0)
        self.assertEqual(port.sent, [bytes.fromhex("01 78 10 00 10 a0 00 00 7f b2")])
        with self.assertRaises(KeyError):
            poll(port, "write")
        self.assertEqual(len(port.sent), 1)

    def test_temperature_decode(self):
        data = bytearray(140)
        for offset, value in [(16, 721), (18, 728), (66, 9), (86, 3),
                              (88, 712), (90, 713), (92, 710)]:
            data[offset:offset + 2] = value.to_bytes(2, "big")
        state = live_state(data)
        self.assertEqual((state["ntc_min"], state["ntc_01"], state["mos_temperature"],
                          state["ambient_temperature"]), (21.0, 21.2, 22.1, 22.8))
        data[87] = 0
        self.assertNotIn("ntc_min", live_state(data))

    def test_current_signed_and_crosses_high_word_boundary(self):
        data = bytearray(140)
        data[67] = 9
        for raw, amps in [(299493, -5.07), (300000, 0), (300672, 6.72), (327680, 276.8)]:
            with self.subTest(raw=raw):
                data[4:8] = raw.to_bytes(4, "big")
                self.assertEqual(live_state(data)["current"], amps)

    def test_decode(self):
        data = bytearray(140)
        for offset, value in [(0, 2937), (4, 4), (6, 37349), (8, 4543), (10, 13631),
                              (12, 30000), (14, 30000), (36, 84), (66, 9), (68, 3260)]:
            data[offset:offset + 2] = value.to_bytes(2, "big")
        state = live_state(data)
        self.assertEqual((state["voltage"], state["soc"], state["cell_01"]), (29.37, 45.43, 3.26))
        self.assertEqual(state["current"], -5.07)
        self.assertEqual(parameter_state("system_pack", bytes.fromhex("000000000e100032")),
                         {"balance_activation_mv": 3600, "balance_delta_mv": 50})
