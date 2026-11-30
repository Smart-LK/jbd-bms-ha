"""Read-only ES-UP frames observed on UP16S015 RS485-2."""
import time


def crc16_modbus(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc


# Exact address and ranges observed on the wire; no arbitrary register access.
BLOCKS = {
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
    header = prefix if block == "live" else prefix + size.to_bytes(2, "big")
    port.reset_input_buffer()
    port.write(command)
    deadline = time.monotonic() + timeout
    pending = bytearray()
    while time.monotonic() < deadline:
        pending.extend(port.read(port.in_waiting or 1))
        while True:
            offset = pending.find(header)
            if offset < 0:
                del pending[:-(len(header) - 1)]
                break
            del pending[:offset]
            if len(pending) < 8:
                break
            payload_length = word(pending, 6)
            if block == "live" and not 72 <= payload_length <= 256:
                del pending[0]
                continue
            length = payload_length + 10
            if len(pending) < length:
                break
            frame = pending[:length]
            if crc16_modbus(frame[:-2]) == int.from_bytes(frame[-2:], "little"):
                return bytes(frame[8:-2])
            del pending[0]
    raise TimeoutError(f"Fără răspuns valid UP 0x78 pentru {block}")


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
    }
    used = configured_cells or cells
    mv = [word(data, 68 + 2 * index) for index in range(used)]
    state.update({f"cell_{i + 1:02}": value / 1000 for i, value in enumerate(mv)})
    state.update(cell_count_reported=cells, cell_count_published=used,
                 cell_min_voltage=min(mv) / 1000, cell_max_voltage=max(mv) / 1000,
                 cell_avg_voltage=round(sum(mv) / used / 1000, 4),
                 cell_delta_mv=max(mv) - min(mv),
                 cell_min_index=mv.index(min(mv)) + 1, cell_max_index=mv.index(max(mv)) + 1)
    for prefix, offset, bits in (
        ("protection", 24, {0: "cell_ov", 1: "cell_uv", 8: "charge_ot", 9: "charge_ut",
                             10: "discharge_ot", 11: "discharge_ut", 15: "cell_delta", 16: "temp_delta"}),
        ("alarm", 28, {0: "cell_ov", 1: "cell_uv", 6: "charge_ot", 7: "charge_ut",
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
        return values
    if block == "system_pack":
        return {"balance_activation_mv": word(data, 4), "balance_delta_mv": word(data, 6)}
    if block == "system_capacity":
        return {"nominal_capacity_ah": word(data, 0) / 100,
                "full_capacity_ah": word(data, 2) / 100}
    raise ValueError(f"Bloc parametri necunoscut: {block}")
