"""ES-UP reads and explicit RTC sync on UP16S015 RS485-2."""
import time
import struct
from datetime import date, datetime


def crc16_modbus(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc


# Exact address and ranges observed on the wire; no arbitrary register access.
BLOCKS = {
    "clock": ("01 78 28 00 28 0f", 12),
    "live": ("01 78 10 00 10 a0", 140),
    "performance": ("01 78 18 00 19 00", 208),
    "system_pack": ("01 78 1c 00 1c a0", 134),
    "system_capacity": ("01 78 20 00 20 50", 64),
}


def poll(port, block, timeout=1.5):
    prefix_hex, size = BLOCKS[block]
    prefix = bytes.fromhex(prefix_hex)
    command = prefix + b"\0\0"
    command += crc16_modbus(command).to_bytes(2, "little")
    return exchange(port, command, prefix, None if block == "live" else size, timeout)


def exchange(port, command, prefix, size, timeout, trace=None):
    header = prefix if size is None else prefix + size.to_bytes(2, "big")
    port.reset_input_buffer()
    if trace:
        trace(f"TX {command.hex(' ')}")
    if port.write(command) != len(command):
        raise OSError("Transmisie serială incompletă")
    port.flush()
    trace_left = 512
    deadline = time.monotonic() + timeout
    pending = bytearray()
    while time.monotonic() < deadline:
        chunk = port.read(min(port.in_waiting or 1, 256))
        if trace and chunk and trace_left:
            captured = chunk[:trace_left]
            trace_left -= len(captured)
            trace(f"RX {captured.hex(' ')}")
            if not trace_left:
                trace("RX: limită jurnal 512 octeți")
        pending.extend(chunk)
        while True:
            offset = pending.find(header)
            if offset < 0:
                del pending[:-(len(header) - 1)]
                break
            del pending[:offset]
            if len(pending) < 8:
                break
            payload_length = word(pending, 6)
            if size is None and not 72 <= payload_length <= 256:
                del pending[0]
                continue
            length = payload_length + 10
            if len(pending) < length:
                break
            frame = pending[:length]
            if crc16_modbus(frame[:-2]) == int.from_bytes(frame[-2:], "little"):
                if trace:
                    trace(f"Cadru acceptat, CRC valid: {frame.hex(' ')}")
                return bytes(frame[8:-2])
            del pending[0]
    if trace:
        trace("Fără ACK cu antet, lungime și CRC așteptate")
    raise TimeoutError(f"Fără răspuns valid UP pentru {prefix.hex()}")


def clock_value(data):
    return datetime(*struct.unpack(">6H", data))


def sync_clock(port, target, trace=None, on_delta=None):
    """Only RTC write, matching the local ES-UP startup capture."""
    before = clock_value(poll(port, "clock"))
    prefix = bytes.fromhex("01 79 28 00 28 0c")
    target = target.replace(microsecond=0, tzinfo=None)
    delta = int((before - target).total_seconds())
    if on_delta:
        on_delta(delta)
    if abs(delta) < 30:
        return before, before, "already_aligned", delta
    values = struct.pack(">6H", target.year, target.month, target.day,
                         target.hour, target.minute, target.second)
    command = prefix + bytes.fromhex("00 10 24 4a 42 44") + values
    command += crc16_modbus(command).to_bytes(2, "little")
    acknowledged = False
    try:
        ack = clock_value(exchange(port, command, prefix, 12, 1.5, trace=trace))
        acknowledged = abs((ack - target).total_seconds()) <= 3
    except (TimeoutError, ValueError):
        # Firmware may return a different ACK or no ACK. Never resend the write.
        pass
    after = clock_value(poll(port, "clock"))
    if abs((after - target).total_seconds()) > 5 or (not acknowledged and after <= before and target > before):
        raise ValueError(f"Ceasul BMS neconfirmat: înainte={before}, cerut={target}, citit={after}")
    outcome = "confirmed" if acknowledged else "confirmed_by_readback"
    return before, after, outcome, delta


def word(data, offset):
    return int.from_bytes(data[offset:offset + 2], "big")


def live_state(data, configured_cells=0):
    if len(data) < 72:
        raise ValueError("Lungime telemetrie invalidă")
    cells = word(data, 66)
    ntc_offset = 68 + 2 * cells
    if not 1 <= cells <= 16 or ntc_offset + 2 > len(data):
        raise ValueError("Număr de celule invalid pentru cadrul primit")
    if not 0 <= configured_cells <= 16:
        raise ValueError("cell_count trebuie să fie 0–16")
    if configured_cells > cells:
        raise ValueError(f"Configurate {configured_cells} celule, dar BMS raportează {cells}")
    state = {
        "voltage": word(data, 0) / 100,
        "soc": word(data, 8) / 100,
        "remaining_capacity": word(data, 10) / 100,
        "full_capacity": word(data, 12) / 100,
        "nominal_capacity": word(data, 14) / 100,
        "cycles": word(data, 36),
        "current": (int.from_bytes(data[4:8], "big") - 300_000) / 100,
        "current_raw": word(data, 6),
        "soh": word(data, 22),
        "charge_voltage_limit_v": word(data, 58) / 10,
        "charge_current_limit_a": word(data, 60) / 10,
        "discharge_voltage_limit_v": word(data, 62) / 10,
        "discharge_current_limit_a": word(data, 64) / 10,
    }
    state["power_w"] = round(state["voltage"] * state["current"], 2)
    used = configured_cells or cells
    mv = [word(data, 68 + 2 * index) for index in range(used)]
    state.update({f"cell_{i + 1:02}": value / 1000 for i, value in enumerate(mv)})
    state.update(cell_count_reported=cells, cell_count_published=used,
                 cell_min_voltage=min(mv) / 1000, cell_max_voltage=max(mv) / 1000,
                 cell_avg_voltage=round(sum(mv) / used / 1000, 4),
                 cell_delta_mv=max(mv) - min(mv),
                 cell_min_index=mv.index(min(mv)) + 1, cell_max_index=mv.index(max(mv)) + 1)
    for prefix, offset, bits in (
        ("protection", 24, {2: "pack_ov", 3: "pack_uv", 4: "charge_oc", 5: "charge_oc2",
                             6: "discharge_oc", 7: "discharge_oc2", 12: "mos_ot", 13: "ambient_ot",
                             14: "ambient_ut", 17: "soc_low", 18: "short_circuit", 0: "cell_ov", 1: "cell_uv", 8: "charge_ot", 9: "charge_ut",
                             10: "discharge_ot", 11: "discharge_ut", 15: "cell_delta", 16: "temp_delta"}),
        ("alarm", 28, {2: "pack_ov", 3: "pack_uv", 4: "charge_oc", 5: "discharge_oc",
                        10: "mos_ot", 11: "ambient_ot", 12: "ambient_ut", 15: "soc_low", 0: "cell_ov", 1: "cell_uv", 6: "charge_ot", 7: "charge_ut",
                        8: "discharge_ot", 9: "discharge_ut", 13: "cell_delta", 14: "temp_delta"}),
    ):
        mask = int.from_bytes(data[offset:offset + 4], "big")
        state[f"{prefix}_mask"] = mask
        state.update({f"{prefix}_{name}_active": bool(mask & (1 << bit)) for bit, name in bits.items()})
    # Observed ES-UP values: 712 -> 21.2 C, 721 -> 22.1 C.
    count = word(data, ntc_offset)
    if 1 <= count <= 16 and ntc_offset + 2 + 2 * count <= len(data):
        probes = [(word(data, ntc_offset + 2 + 2 * i) - 500) / 10 for i in range(count)]
        if all(-50 <= value <= 125 for value in probes):
            state.update({f"ntc_{i + 1:02}": value for i, value in enumerate(probes)})
            state.update(ntc_min=min(probes), ntc_max=max(probes),
                         ntc_delta=round(max(probes) - min(probes), 1))
    for key, offset in (("mos_temperature", 16), ("ambient_temperature", 18)):
        value = (word(data, offset) - 500) / 10
        if -50 < value <= 125:
            state[key] = value
    return state


def parameter_state(block, data):
    if block == "performance":
        if len(data) != BLOCKS["performance"][1]:
            raise ValueError("Lungime Performance invalidă")
        values = {}
        for prefix, offset in (("cell_ov", 0), ("cell_uv", 12), ("cell_delta", 184)):
            for i, suffix in enumerate(("alarm_mv", "alarm_recovery_mv", "alarm_delay_ms",
                                        "protection_mv", "protection_recovery_mv", "protection_delay_ms")):
                values[f"{prefix}_{suffix}"] = word(data, offset + 2 * i)
        for prefix, offset in (("charge_ot", 88), ("charge_ut", 100), ("discharge_ot", 112),
                               ("discharge_ut", 124), ("mos_ot", 136), ("ambient_ot", 148)):
            for i, suffix in enumerate(("alarm_c", "alarm_recovery_c", "alarm_delay_ms",
                                        "protection_c", "protection_recovery_c", "protection_delay_ms")):
                raw = word(data, offset + 2 * i)
                values[f"{prefix}_{suffix}"] = raw if suffix.endswith("_ms") else (raw - 500) / 10
        for prefix, offset, unit, scale in (("pack_ov", 24, "v", 100), ("pack_uv", 36, "v", 100),
                                             ("soc_low", 196, "pct", 1)):
            for i, suffix in enumerate(("alarm", "alarm_recovery", "alarm_delay_ms",
                                        "protection", "protection_recovery", "protection_delay_ms")):
                raw = word(data, offset + 2 * i)
                if suffix.endswith("_ms"):
                    values[f"{prefix}_{suffix}"] = raw
                else:
                    values[f"{prefix}_{suffix}_{unit}"] = raw / scale
        for prefix, offset in (("charge_oc", 48), ("discharge_oc", 68)):
            for suffix, index, scale in (("alarm_a", 0, 10), ("alarm_delay_ms", 2, 1),
                                         ("protection_a", 3, 10), ("protection_delay_ms", 4, 1),
                                         ("protection_recovery_delay_s", 5, 1), ("lock_count", 6, 1)):
                values[f"{prefix}_{suffix}"] = word(data, offset + 2 * index) / scale
        for prefix, offset in (("charge_oc2", 62), ("discharge_oc2", 82)):
            values[f"{prefix}_protection_a"] = word(data, offset) / 10
            values[f"{prefix}_protection_delay_ms"] = word(data, offset + 2)
            values[f"{prefix}_protection_recovery_delay_s"] = word(data, offset + 4)
        return values
    if block == "system_pack":
        if len(data) != BLOCKS[block][1]:
            raise ValueError("Lungime System / PACK invalidă")
        values = {"balance_activation_mv": word(data, 4), "balance_delta_mv": word(data, 6),
                  "full_charge_calibration_v": word(data, 12) / 100,
                  "full_charge_calibration_ma": word(data, 14),
                  "standby_sleep_mv": word(data, 120), "standby_sleep_delay_min": word(data, 122),
                  "balance_mode_code": word(data, 124), "can_protocol_code": word(data, 118),
                  "rs485_protocol_code": word(data, 126)}
        for key, start in (("bms_serial", 16), ("pack_serial", 52), ("pack_barcode", 88)):
            text = data[start:start + 30].split(b"\0", 1)[0].strip()
            if text and all(32 <= byte <= 126 for byte in text):
                values[key] = text.decode("ascii")
        serial_number = values.get("bms_serial", "")
        model_prefix = serial_number[:8]
        if model_prefix.startswith("UP16S") and len(model_prefix) == 8 and model_prefix[5:].isdigit():
            values["bms_model"] = model_prefix
        for key, start in (("bms_manufactured", 46), ("pack_manufactured", 82)):
            try:
                values[key] = date(*(word(data, start + i) for i in (0, 2, 4))).isoformat()
            except ValueError:
                pass
        return values
    if block == "system_capacity":
        if len(data) != BLOCKS[block][1]:
            raise ValueError("Lungime System / capacitate invalidă")
        return {"nominal_capacity_ah": word(data, 0) / 100,
                "full_capacity_ah": word(data, 2) / 100,
                "cycle_damping_factor": word(data, 12), "cycle_coefficient_pct": word(data, 14),
                "total_charged_ah": int.from_bytes(data[16:20], "big") / 10,
                "total_discharged_ah": int.from_bytes(data[20:24], "big") / 10}
    raise ValueError(f"Bloc parametri necunoscut: {block}")


def bench_charge_oc2_test(port, trace, target_a=175):
    """Only the verified OC2 register and the two bench values are allowed."""
    if type(target_a) is not int or target_a not in (175, 180):
        raise ValueError("Sunt permise doar valorile 175 A și 180 A")
    target = target_a * 10
    expected = 1800 if target_a == 175 else 1750
    before = poll(port, "performance")
    if word(before, 62) != expected or word(before, 54) != 1500:
        raise ValueError(f"Proba cere OC2 inițial = {expected / 10:g} A și treapta 1 = 150 A")
    prefix = bytes.fromhex("01 79 18 3e 18 40")
    command = prefix + bytes.fromhex("00 06 24 4a 42 44") + target.to_bytes(2, "big")
    command += crc16_modbus(command).to_bytes(2, "little")
    acknowledged = False
    try:
        exchange(port, command, prefix, 0, 1.5, trace=trace)
        acknowledged = True
    except TimeoutError:
        pass  # Never resend; inspect actual state even without ACK.
    after = poll(port, "performance")
    if after[:62] != before[:62] or after[64:] != before[64:]:
        raise ValueError("Alți octeți Performance s-au schimbat; verifică blocul Performance înainte de reconectare")
    if word(after, 62) != target:
        raise ValueError(f"Pragul recitit este {word(after, 62) / 10:g} A, nu {target_a} A")
    return {"status": "confirmed", "ack": acknowledged, "before_a": expected / 10, "after_a": target_a}


def adjust_soc_on_bench(port, direction, trace=None):
    """Write a single observed SoC register, then verify SoC and capacity."""
    if direction not in (-1, 1):
        raise ValueError("Corecție SoC invalidă")
    before = live_state(poll(port, "live"))
    before_raw = round(before["soc"] * 100)
    target = before_raw + direction * 500
    if not 0 <= target <= 10000 or not 0 < before["full_capacity"] <= 655.35:
        raise ValueError("Corecția depășește limitele sau capacitatea maximă este invalidă")
    prefix = bytes.fromhex("01 79 20 06 20 08")
    command = prefix + bytes.fromhex("00 06 24 4a 42 44") + target.to_bytes(2, "big")
    command += crc16_modbus(command).to_bytes(2, "little")
    ack = False
    try:
        exchange(port, command, prefix, 0, 1.5, trace=trace)
        ack = True
    except TimeoutError:
        pass
    after = live_state(poll(port, "live"))
    expected_ah = after["full_capacity"] * after["soc"] / 100
    if (abs(after["soc"] - target / 100) > 0.2 or
            abs(after["remaining_capacity"] - expected_ah) > max(0.15, after["full_capacity"] * 0.002)):
        raise ValueError(f"Recitire SoC/capacitate neconfirmată: {after['soc']}%, {after['remaining_capacity']} Ah")
    return {"status": "confirmed" if ack else "confirmed_by_readback", "ack": ack,
            "before_soc": before["soc"], "target_soc": target / 100, "after_soc": after["soc"],
            "before_remaining_ah": before["remaining_capacity"], "after_remaining_ah": after["remaining_capacity"],
            "full_capacity_ah": after["full_capacity"]}
