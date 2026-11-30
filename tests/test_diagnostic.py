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

    def test_telemetry_discovery_display_precision(self):
        import json
        from unittest.mock import Mock

        client = Mock()
        fields = {"voltage": 29.74, "pack_ov_alarm_v": 31.95, "cell_01": 3.306,
                  "cell_avg_voltage": 3.3062, "cell_delta_mv": 34, "ntc_min": 20.8,
                  "charge_oc_protection_recovery_delay_s": 60, "soc": 40.26,
                  "current": 6.65, "full_capacity": 300, "cycles": 84}
        bridge.telemetry_discovery(client, "test/state", fields, 10)
        configs = {args[0].split('/')[-2].removeprefix('up_'): json.loads(args[1])
                   for args, kwargs in client.publish.call_args_list}
        self.assertEqual([configs[k].get("suggested_display_precision") for k in fields],
                         [1, 1, 3, 3, 0, 0, 0, 0, 0, 0, None])
        self.assertEqual(configs["current"]["value_template"], "{{ value_json.current }}")

    def test_optional_mqtt_value_rounding(self):
        original = {"voltage": 29.74, "current": 6.65, "cell_01": 3.306,
                    "ntc_min": 20.8, "protection_cell_ov_active": False}
        self.assertEqual(bridge.rounded_values(original), {"voltage": 29.7, "current": 7,
                         "cell_01": 3.306, "ntc_min": 21, "protection_cell_ov_active": False})
        self.assertEqual(original["current"], 6.65)

    def test_clock_delta_discovery(self):
        import json
        from unittest.mock import Mock
        client = Mock()
        bridge.telemetry_discovery(client, "test/clock/state", {"clock_delta_seconds_s": -4}, 60)
        config = json.loads(client.publish.call_args.args[1])
        self.assertEqual(config["name"], "Diferență ceas BMS − HA")
        self.assertEqual(config["unit_of_measurement"], "s")
        self.assertEqual(config["value_template"], "{{ value_json.clock_delta_seconds_s }}")
        self.assertEqual(config["expire_after"], 180)

    def test_parameter_timeouts_only_warn_when_persistent(self):
        from unittest.mock import Mock
        logger = Mock()
        tracker = bridge.ParameterReadLog(logger)
        error = TimeoutError("no reply")
        tracker.failed("performance", error, 0)
        tracker.failed("system_capacity", error, 30)
        tracker.failed("performance", error, 30)
        logger.warning.assert_not_called()
        tracker.failed("performance", error, 60)
        tracker.failed("performance", error, 90)
        logger.warning.assert_called_once()
        tracker.failed("performance", error, 360)
        self.assertEqual(logger.warning.call_count, 2)
        tracker.recovered("performance")
        logger.info.assert_called_once()
        tracker.failed("performance", error, 390)
        self.assertEqual(logger.warning.call_count, 2)
