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
        return len(data)

    def flush(self):
        pass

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
        params = parameter_state("system_pack", bytes.fromhex("000000000e100032") + bytes(126))
        self.assertEqual((params["balance_activation_mv"], params["balance_delta_mv"]), (3600, 50))

    def test_cell_configuration_and_variable_telemetry(self):
        for count, length in [(9, 140), (16, 162)]:
            with self.subTest(count=count):
                data = bytearray(length)
                def put(offset, value):
                    data[offset:offset + 2] = value.to_bytes(2, "big")
                put(66, count)
                for i in range(count):
                    put(68 + 2 * i, 3200 + i)
                put(68 + 2 * count, 1)
                put(70 + 2 * count, 710)
                put(26, 0x0201)
                put(30, 0x0082)
                state = live_state(data)
                self.assertEqual(state[f"cell_{count:02}"], (3199 + count) / 1000)
                self.assertEqual(state["ntc_min"], 21)
                self.assertTrue(state["protection_cell_ov_active"])
                self.assertTrue(state["protection_charge_ut_active"])
                self.assertTrue(state["alarm_cell_uv_active"])
                self.assertTrue(state["alarm_charge_ut_active"])
                self.assertFalse(state["alarm_charge_ot_active"])
                self.assertNotIn("cell_09", live_state(data, 8))
                if count < 16:
                    with self.assertRaisesRegex(ValueError, "BMS raportează"):
                        live_state(data, 16)
                response = framed(bytes.fromhex(BLOCKS["live"][0]) + length.to_bytes(2, "big") + data)
                self.assertEqual(poll(Port([response[:7], response[7:]]), "live"), data)

    def test_performance_captured_thresholds(self):
        data = bytearray(208)
        for offset, value in [(0, 3550), (18, 2500), (88, 1050), (106, 500),
                              (130, 300), (184, 600), (194, 8000)]:
            data[offset:offset + 2] = value.to_bytes(2, "big")
        state = parameter_state("performance", data)
        self.assertEqual([state[k] for k in ("cell_ov_alarm_mv", "cell_uv_protection_mv",
                          "charge_ot_alarm_c", "charge_ut_protection_c", "discharge_ut_protection_c",
                          "cell_delta_alarm_mv", "cell_delta_protection_delay_ms")],
                         [3550, 2500, 55, 0, -20, 600, 8000])

    def test_pack_thresholds_and_live_limits(self):
        performance = bytearray(208)
        for offset, value in [(24, 3195), (42, 2250), (54, 1500), (62, 1800),
                              (82, 2500), (196, 10)]:
            performance[offset:offset + 2] = value.to_bytes(2, "big")
        state = parameter_state("performance", performance)
        self.assertEqual([state[k] for k in ("pack_ov_alarm_v", "pack_uv_protection_v",
                                            "charge_oc_protection_a", "charge_oc2_protection_a",
                                            "discharge_oc2_protection_a", "soc_low_alarm_pct")],
                         [31.95, 22.5, 150, 180, 250, 10])
        data = bytearray(140)
        data[67] = 9
        data[26:28] = (1 << 2).to_bytes(2, "big")
        data[30:32] = (1 << 15).to_bytes(2, "big")
        data[58:66] = bytes.fromhex("013c032000f005d2")
        live = live_state(data)
        self.assertTrue(live["protection_pack_ov_active"])
        self.assertTrue(live["alarm_soc_low_active"])
        self.assertEqual((live["charge_voltage_limit_v"], live["charge_current_limit_a"]), (31.6, 80))

    def test_labels_for_all_published_pack_fields(self):
        from jbd_bms_mqtt import telemetry_name
        data = bytearray(140)
        data[67] = 9
        values = {**live_state(data), **parameter_state("performance", bytes(208))}
        labels = {key: telemetry_name(key) for key in values}
        self.assertEqual(labels["protection_pack_ov_active"], "Protecție activă: supratensiune pachet")
        self.assertEqual(labels["charge_oc2_protection_a"], "Prag protecție: supracurent la încărcare (treapta 2)")
        self.assertEqual(len(set(labels.values())), len(labels))

    def test_clock_write_exact_capture_and_readback(self):
        from datetime import datetime
        from jbd_up import sync_clock

        read_prefix = bytes.fromhex(BLOCKS["clock"][0]) + b"\x00\x0c"
        write_prefix = bytes.fromhex("01 79 28 00 28 0c 00 0c")
        before = bytes.fromhex("07 ea 00 0b 00 1d 00 13 00 04 00 19")
        target = bytes.fromhex("07 ea 00 0b 00 1d 00 13 00 05 00 1a")
        port = Port([framed(read_prefix + before), framed(write_prefix + target),
                     framed(read_prefix + target)])
        now = datetime(2026, 11, 29, 19, 5, 26)
        self.assertEqual(sync_clock(port, now), (now.replace(minute=4, second=25), now, "confirmed", -61))
        self.assertEqual(port.sent[1], bytes.fromhex(
            "01 79 28 00 28 0c 00 10 24 4a 42 44 07 ea 00 0b 00 1d 00 13 00 05 00 1a 77 ba"))
        self.assertEqual([packet[1] for packet in port.sent], [0x78, 0x79, 0x78])

    def test_clock_without_ack_reads_back_without_retry(self):
        from datetime import datetime
        from unittest.mock import patch
        from jbd_up import sync_clock

        port = Port([])
        target = datetime(2026, 11, 29, 19, 5, 26)
        before = bytes.fromhex("07 ea 00 0b 00 1d 00 13 00 04 00 19")
        after = bytes.fromhex("07 ea 00 0b 00 1d 00 13 00 05 00 1c")
        with patch("jbd_up.exchange", side_effect=[before, TimeoutError(), after]) as exchange:
            self.assertEqual(sync_clock(port, target)[2], "confirmed_by_readback")
            self.assertEqual([call.args[1][1] for call in exchange.call_args_list], [0x78, 0x79, 0x78])
        with patch("jbd_up.exchange", side_effect=[before, TimeoutError(), before]):
            with self.assertRaisesRegex(ValueError, "neconfirmat"):
                sync_clock(port, target)
        with patch("jbd_up.exchange", return_value=after) as exchange:
            self.assertEqual(sync_clock(port, target)[2], "already_aligned")
            exchange.assert_called_once()

    def test_write_trace_captures_unexpected_bytes_and_valid_ack(self):
        from jbd_up import exchange
        prefix = bytes.fromhex("01 79 28 00 28 0c")
        command = framed(prefix + bytes.fromhex("00 00"))
        response = framed(prefix + bytes.fromhex("00 02 12 34"))
        port = Port([b"\xaa", response])
        lines = []
        self.assertEqual(exchange(port, command, prefix, 2, 1, trace=lines.append), b"\x12\x34")
        self.assertEqual(lines[0], f"TX {command.hex(' ')}")
        self.assertIn("RX aa", lines)
        self.assertIn("CRC valid", lines[-1])

    def test_clock_threshold_even_with_trace(self):
        from datetime import datetime, timedelta
        from unittest.mock import patch
        from jbd_up import sync_clock
        import struct

        target = datetime(2026, 11, 30, 13, 24, 4)
        for seconds in (-30, -29, 0, 29, 30):
            before = target + timedelta(seconds=seconds)
            def payload(value):
                return struct.pack(">6H", *value.timetuple()[:6])
            deltas = []
            with self.subTest(seconds=seconds), patch(
                    "jbd_up.exchange", side_effect=[payload(before), payload(target), payload(target)]) as wire:
                result = sync_clock(Port([]), target, trace=lambda _: None, on_delta=deltas.append)
                self.assertEqual(deltas, [seconds])
                self.assertEqual(result[3], seconds)
                self.assertEqual(wire.call_count, 1 if abs(seconds) < 30 else 3)

    def test_bench_test_checks_readback_and_adjacent_parameters(self):
        from unittest.mock import patch
        from jbd_up import bench_charge_oc2_test
        before = bytearray(208)
        before[54:56] = (1500).to_bytes(2, "big")
        before[62:64] = (1800).to_bytes(2, "big")
        after = bytearray(before)
        after[62:64] = (1750).to_bytes(2, "big")
        port = Port([])
        with patch("jbd_up.poll", side_effect=[before, after]), patch("jbd_up.exchange", side_effect=TimeoutError()) as wire:
            self.assertEqual(bench_charge_oc2_test(port, None)["after_a"], 175)
            self.assertEqual(wire.call_args.args[1][:-2], bytes.fromhex("01 79 18 3e 18 40 00 06 24 4a 42 44 06 d6"))
            wire.assert_called_once()
        after[64] = 1
        with patch("jbd_up.poll", side_effect=[before, after]), patch("jbd_up.exchange"):
            with self.assertRaisesRegex(ValueError, "Alți octeți"):
                bench_charge_oc2_test(port, None)
        with patch("jbd_up.poll", return_value=bytes(208)), patch("jbd_up.exchange") as wire:
            with self.assertRaises(ValueError):
                bench_charge_oc2_test(port, None)
            wire.assert_not_called()

    def test_restore_oc2_from_175_to_180(self):
        from unittest.mock import patch
        from jbd_up import bench_charge_oc2_test
        before = bytearray(208)
        before[54:56] = (1500).to_bytes(2, "big")
        before[62:64] = (1750).to_bytes(2, "big")
        after = bytearray(before)
        after[62:64] = (1800).to_bytes(2, "big")
        with patch("jbd_up.poll", side_effect=[before, after]), patch("jbd_up.exchange") as wire:
            self.assertEqual(bench_charge_oc2_test(Port([]), None, 180)["after_a"], 180)
            self.assertEqual(wire.call_args.args[1][:-2], bytes.fromhex("01 79 18 3e 18 40 00 06 24 4a 42 44 07 08"))
        with patch("jbd_up.poll") as wire:
            with self.assertRaises(ValueError):
                bench_charge_oc2_test(Port([]), None, 185)
            wire.assert_not_called()

    def test_system_identity_and_dates(self):
        record = bytearray(134)
        record[16:28] = b"UP16S0151234"
        record[46:52] = bytes.fromhex("07e8 000c 0005")
        record[52:59] = b"JBDTEST"
        record[82:88] = bytes.fromhex("07e8 0002 001c")
        record[88:93] = b"12345"
        result = parameter_state("system_pack", record)
        self.assertEqual([result[key] for key in ("bms_model", "bms_serial", "pack_serial",
                          "pack_barcode", "bms_manufactured", "pack_manufactured")],
                         ["UP16S015", "UP16S0151234", "JBDTEST", "12345", "2024-12-05", "2024-02-28"])
        record[86:88] = bytes(2)
        self.assertNotIn("pack_manufactured", parameter_state("system_pack", record))

    def test_adjust_soc_captured_frame_and_readback(self):
        from unittest.mock import patch
        from jbd_up import adjust_soc_on_bench
        before = {"soc": 46.13, "remaining_capacity": 138.39, "full_capacity": 300}
        after = {"soc": 41.14, "remaining_capacity": 123.43, "full_capacity": 300}
        with patch("jbd_up.poll", return_value=b"x"), patch("jbd_up.live_state", side_effect=[before, after]), patch("jbd_up.exchange") as write:
            result = adjust_soc_on_bench(Port([]), -1)
            self.assertEqual(write.call_args.args[1].hex(), "0179200620080006244a42441011902f")
            self.assertEqual(result["status"], "confirmed")
            self.assertEqual(result["after_remaining_ah"], 123.43)
        before["soc"] = 3
        with patch("jbd_up.poll", return_value=b"x"), patch("jbd_up.live_state", return_value=before), patch("jbd_up.exchange") as write:
            with self.assertRaises(ValueError):
                adjust_soc_on_bench(Port([]), -1)
            write.assert_not_called()
