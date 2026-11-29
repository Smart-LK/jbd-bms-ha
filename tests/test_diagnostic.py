import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "jbd_bms"))
import jbd_bms_mqtt as bridge


class DiagnosticTests(unittest.TestCase):
    def test_serial_path_whitespace(self):
        options = {"serial_port_by_id": " /dev/serial/by-id/adapter  ", "serial_port": " /dev/ttyUSB0 "}
        self.assertEqual(bridge.select_serial_port(options), "/dev/serial/by-id/adapter")
        options["serial_port_by_id"] = "  "
        self.assertEqual(bridge.select_serial_port(options), "/dev/ttyUSB0")

    def test_resync_and_fragmentation(self):
        payload = bytes.fromhex("05 45 00 00 00 54 00 00")
        frame = payload + bridge.crc16_modbus(payload).to_bytes(2, "little")
        corrupt = frame[:-1] + bytes([frame[-1] ^ 1])
        frames, remaining = bridge.extract_frames(bytearray(b"noise" + corrupt + frame[:4]))
        self.assertEqual(frames, [])
        self.assertLessEqual(len(remaining), 9)
        frames, remaining = bridge.extract_frames(remaining + frame[4:] + frame)
        self.assertEqual([item["raw"] for item in frames], [frame, frame])
        self.assertEqual(frames[0]["word2"], 84)
        self.assertFalse(remaining)

    def test_capture_does_not_use_mqtt_or_transmit(self):
        class ReceiveOnly:
            def read(self, size):
                return b"\x01\x02"

        with patch.object(bridge, "open_serial") as port, \
                patch.object(bridge.time, "monotonic", side_effect=[0, 0, 301]), \
                patch.object(bridge.mqtt, "Client") as mqtt, self.assertLogs(bridge.log) as logs:
            port.return_value.__enter__.return_value = ReceiveOnly()
            bridge.capture()
            self.assertTrue(any("01 02" in line for line in logs.output))
            mqtt.assert_not_called()
