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
    header = prefix + size.to_bytes(2, "big")
    length = size + 10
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
            if len(pending) < length:
                break
            frame = pending[:length]
            if crc16_modbus(frame[:-2]) == int.from_bytes(frame[-2:], "little"):
                return bytes(frame[8:-2])
            del pending[0]
    raise TimeoutError(f"Fără răspuns valid UP 0x78 pentru {block}")


def word(data, offset):
    return int.from_bytes(data[offset:offset + 2], "big")


def live_state(data):
    if len(data) != BLOCKS["live"][1]:
        raise ValueError("Lungime telemetrie invalidă")
    cells = word(data, 66)
    if cells != 9:
        raise ValueError("Profil neverificat: captura de referință are 9 celule")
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
    for index in range(cells):
        state[f"cell_{index + 1:02}"] = word(data, 68 + 2 * index) / 1000
    # Observed ES-UP values: 712 -> 21.2 C, 721 -> 22.1 C.
    if word(data, 86) == 3:
        probes = [(word(data, 88 + 2 * i) - 500) / 10 for i in range(3)]
        if all(-50 <= value <= 125 for value in probes):
            state.update({f"ntc_{i + 1:02}": value for i, value in enumerate(probes)})
            state["ntc_min"] = min(probes)
    for key, offset in (("mos_temperature", 16), ("ambient_temperature", 18)):
        value = (word(data, offset) - 500) / 10
        if -50 < value <= 125:
            state[key] = value
    return state


def parameter_state(block, data):
    if block == "performance":
        return {"cell_ov_alarm_mv": word(data, 0),
                "cell_ov_alarm_recovery_mv": word(data, 2),
                "cell_ov_alarm_delay_ms": word(data, 4),
                "cell_ov_protection_mv": word(data, 6),
                "cell_ov_protection_recovery_mv": word(data, 8),
                "cell_ov_protection_delay_ms": word(data, 10)}
    if block == "system_pack":
        return {"balance_activation_mv": word(data, 4), "balance_delta_mv": word(data, 6)}
    if block == "system_capacity":
        return {"nominal_capacity_ah": word(data, 0) / 100,
                "full_capacity_ah": word(data, 2) / 100}
    raise ValueError(f"Bloc parametri necunoscut: {block}")
