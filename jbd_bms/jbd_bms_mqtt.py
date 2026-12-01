#!/usr/bin/env python3
"""
jbd_bms_mqtt.py  v2.3.10  -  JBD SRNE Broadcast Pasiv -> MQTT
============================================================
Port confirmat: /dev/ttyUSB1 @ 19200 bps, MOD PASIV (fara TX)

Protocol identificat din log 2026-05-10 (102/102 CRC OK):
---------------------------------------------------------------
FC=0x45 NU exista in protocolul SRNE standard (SRNE-MODBUS.pdf v3.9).
Functiile SRNE standard sunt: 03H, 06H, 10H, 78H, 79H.
=> Acesta este un broadcast PROPRIETAR JBD in modul compatibilitate SRNE.
   Semnificatia campurilor word1/word2/word3 este NECUNOSCUTA din documentatie.

Frame fix de 10 bytes, CRC16 Modbus (poly=0xA001, LSB first) VALIDAT:

  Byte 0:    pack_addr  uint8   adresa pack (0x02..0x0F), cicleaza x3 per val
  Byte 1:    0x45       marker fix FC proprietar JBD-SRNE
  Bytes 2-3: word1      uint16 big-endian, valoare constanta: 0x0000 (=0)
  Bytes 4-5: word2      uint16 big-endian, valoare constanta: 0x0054 (=84)
  Bytes 6-7: word3      uint16 big-endian, valoare constanta: 0x0000 (=0)
  Bytes 8-9: CRC16 Modbus al bytes 0-7 (LSB first)

  Semnificatia word1/word2/word3: NECUNOSCUTA - nu se presupune nimic.
  Valorile sunt publicate ca decimal si hex pentru analiza ulterioara.

MQTT publicat (prefix/state - JSON):
  pack_addr        adresa ultimului frame valid (uint8 decimal)
  pack_addr_hex    adresa hex, ex: "0x05"
  pack_addrs_seen  lista tuturor adreselor distincte vazute, ex: [2,3,4,...,15]
  word1_dec        bytes 2-3 uint16 decimal
  word1_hex        bytes 2-3 hex, ex: "0x0000"
  word2_dec        bytes 4-5 uint16 decimal
  word2_hex        bytes 4-5 hex, ex: "0x0054"
  word3_dec        bytes 6-7 uint16 decimal
  word3_hex        bytes 6-7 hex, ex: "0x0000"
  frame_hex        frame complet 10 bytes, ex: "05 45 00 00 00 54 00 00 D5 20"
  crc_ok_count     total frame-uri CRC valid de la pornire
  frames_per_min   rata medie frame-uri/minut
  last_seen        timestamp ISO ultima receptie valida

Autor: Smart-LK / Claude Sonnet, mai 2026
"""

import json
import logging
import os
import struct
import sys
import time
import signal
from threading import Event
from queue import Empty, Full, Queue
from zoneinfo import ZoneInfo
from datetime import datetime, timezone

import paho.mqtt.client as mqtt
import serial

from jbd_up import crc16_modbus, live_state, parameter_state, poll, sync_clock, clock_value, bench_charge_oc2_test, adjust_soc_on_bench

# =============================================================================
# CONFIG
# =============================================================================

DEFAULTS = {
    "serial_port":      "/dev/ttyUSB1",
    "baud_rate":        19200,
    "mqtt_host":        "core-mosquitto",
    "mqtt_port":        1883,
    "mqtt_user":        "",
    "mqtt_password":    "",
    "mqtt_prefix":      "jbd_bms",
    "device_name":      "Acumulator JBD",
    "device_id":        "jbd_bms_vidra",
    "publish_interval": 10,   # secunde intre publicari MQTT
    "log_level":        "INFO",
}


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    path = "/data/options.json"
    if os.path.exists(path):
        try:
            with open(path) as f:
                cfg.update(json.load(f))
        except Exception as e:
            print(f"[WARN] options.json: {e}, folosesc defaults")
    return cfg


cfg              = load_config()
def select_serial_port(options):
    return options.get("serial_port_by_id", "").strip() or options["serial_port"].strip()


SERIAL_PORT      = select_serial_port(cfg)
BAUD_RATE        = int(cfg["baud_rate"])
MQTT_HOST        = cfg["mqtt_host"]
MQTT_PORT        = int(cfg["mqtt_port"])
MQTT_USER        = cfg["mqtt_user"]
MQTT_PASS        = cfg["mqtt_password"]
MQTT_PREFIX      = cfg["mqtt_prefix"]
DEVICE_NAME      = cfg["device_name"]
DEVICE_ID        = cfg["device_id"]
PUBLISH_INTERVAL = int(cfg["publish_interval"])

log_level = getattr(logging, cfg.get("log_level", "INFO").upper(), logging.INFO)
logging.basicConfig(
    level=log_level,
    format="%(asctime)s | %(levelname)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger(__name__)

# =============================================================================
# CRC16 MODBUS
# =============================================================================

# =============================================================================
# FRAME DETECTION
# =============================================================================

def extract_frames(buf: bytearray) -> tuple:
    """
    Cauta frame-uri JBD-SRNE de 10 bytes cu CRC16 Modbus valid.
    Criteriu de detectie: buf[i+1] == 0x45 si CRC valid.
    Returneaza (lista_frame_uri, buffer_ramas).
    """
    frames = []
    i = 0
    while i <= len(buf) - 10:
        if buf[i + 1] != 0x45:
            i += 1
            continue
        candidate = bytes(buf[i:i + 10])
        crc_recv  = struct.unpack("<H", candidate[8:10])[0]
        crc_calc  = crc16_modbus(candidate[:8])
        if crc_recv == crc_calc:
            frames.append({
                "raw":       candidate,
                "pack_addr": candidate[0],
                "word1":     struct.unpack(">H", candidate[2:4])[0],
                "word2":     struct.unpack(">H", candidate[4:6])[0],
                "word3":     struct.unpack(">H", candidate[6:8])[0],
            })
            buf = buf[i + 10:]
            i   = 0
        else:
            i += 1
    return frames, buf[i:]

# =============================================================================
# MQTT DISCOVERY
# =============================================================================

def publish_discovery(client: mqtt.Client):
    device = {
        "identifiers":  [DEVICE_ID],
        "name":         DEVICE_NAME,
        "manufacturer": "JBD",
        "model":        "JBD SRNE broadcast",
    }
    avail = {
        "availability_topic":    f"{MQTT_PREFIX}/status",
        "payload_available":     "online",
        "payload_not_available": "offline",
    }
    st = f"{MQTT_PREFIX}/state"

    def sensor(uid, name, tmpl, unit=None, dc=None, icon=None, ent_cat=None):
        c = {
            "unique_id":      f"{DEVICE_ID}_{uid}",
            "name":           name,
            "state_topic":    st,
            "value_template": tmpl,
            "state_class":    "measurement",
            "device":         device,
            **avail,
        }
        if unit:    c["unit_of_measurement"] = unit
        if dc:      c["device_class"]         = dc
        if icon:    c["icon"]                  = icon
        if ent_cat: c["entity_category"]       = ent_cat
        client.publish(
            f"homeassistant/sensor/{DEVICE_ID}/{uid}/config",
            json.dumps(c), retain=True
        )

    # Campuri publicate - fara interpretare, doar raw
    sensor("pack_addr",    "JBD SRNE Pack Addr",
           "{{ value_json.pack_addr }}", icon="mdi:identifier")
    sensor("word1_dec",    "JBD SRNE Word1 (dec)",
           "{{ value_json.word1_dec }}", icon="mdi:numeric")
    sensor("word2_dec",    "JBD SRNE Word2 (dec)",
           "{{ value_json.word2_dec }}", icon="mdi:numeric")
    sensor("word3_dec",    "JBD SRNE Word3 (dec)",
           "{{ value_json.word3_dec }}", icon="mdi:numeric")
    sensor("crc_ok_count", "JBD SRNE CRC OK total",
           "{{ value_json.crc_ok_count }}", icon="mdi:check-circle-outline",
           ent_cat="diagnostic")
    sensor("frames_per_min", "JBD SRNE Frames/min",
           "{{ value_json.frames_per_min }}", icon="mdi:timer-outline",
           ent_cat="diagnostic")

    log.info("MQTT Discovery publicat")

# =============================================================================
# MAIN LOOP
# =============================================================================

def main():
    log.info("=" * 60)
    log.info("  JBD BMS MQTT Bridge v2.3.10")
    log.info("  Protocol: JBD-SRNE broadcast pasiv (FC=0x45, 10 bytes)")
    log.info(f"  Port: {SERIAL_PORT} @ {BAUD_RATE} bps")
    log.info("  MOD PASIV - nu se trimite nimic pe port!")
    log.info("=" * 60)

    # --- MQTT ---
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=DEVICE_ID)
    if MQTT_USER:
        client.username_pw_set(MQTT_USER, MQTT_PASS)
    client.will_set(f"{MQTT_PREFIX}/status", "offline", retain=True)
    try:
        client.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
        client.loop_start()
        client.publish(f"{MQTT_PREFIX}/status", "offline", retain=True)
        log.info("MQTT conectat OK")
    except Exception as e:
        log.error(f"MQTT eroare: {e}")
        sys.exit(1)

    try:
        ser = open_serial()
    except serial.SerialException:
        client.loop_stop()
        client.disconnect()
        raise

    # --- State ---
    buf             = bytearray()
    crc_ok_count    = 0
    addrs_seen      = set()
    last_frame      = None      # ultimul frame valid
    last_publish    = 0.0
    start_time      = time.monotonic()
    discovery_done  = False

    try:
        while True:
            chunk = ser.read(256)
            if chunk:
                buf.extend(chunk)

            frames, buf = extract_frames(buf)

            for frm in frames:
                last_rx = time.monotonic()
                last_seen = datetime.now(timezone.utc).isoformat(timespec="seconds")
                crc_ok_count += 1
                addrs_seen.add(frm["pack_addr"])
                last_frame = frm
                log.debug(
                    f"Frame OK: addr=0x{frm['pack_addr']:02X} "
                    f"W1={frm['word1']}(0x{frm['word1']:04X}) "
                    f"W2={frm['word2']}(0x{frm['word2']:04X}) "
                    f"W3={frm['word3']}(0x{frm['word3']:04X})"
                )

            # Publica periodic
            now = time.monotonic()
            if last_frame and now - last_rx >= max(30, 2 * PUBLISH_INTERVAL):
                client.publish(f"{MQTT_PREFIX}/status", "offline", retain=True)
                last_frame = None
            if last_frame and (now - last_publish) >= PUBLISH_INTERVAL:
                if not discovery_done:
                    publish_discovery(client)
                    discovery_done = True

                elapsed_min = (now - start_time) / 60.0
                fpm = round(crc_ok_count / elapsed_min, 1) if elapsed_min > 0 else 0

                frm  = last_frame
                raw  = frm["raw"]
                state = {
                    "pack_addr":     frm["pack_addr"],
                    "pack_addr_hex": f"0x{frm['pack_addr']:02X}",
                    "pack_addrs_seen": sorted(list(addrs_seen)),
                    "word1_dec":     frm["word1"],
                    "word1_hex":     f"0x{frm['word1']:04X}",
                    "word2_dec":     frm["word2"],
                    "word2_hex":     f"0x{frm['word2']:04X}",
                    "word3_dec":     frm["word3"],
                    "word3_hex":     f"0x{frm['word3']:04X}",
                    "frame_hex":     raw.hex(" ").upper(),
                    "crc_ok_count":  crc_ok_count,
                    "frames_per_min": fpm,
                    "last_seen":     last_seen,
                }

                client.publish(f"{MQTT_PREFIX}/state", json.dumps(state), retain=True)
                client.publish(f"{MQTT_PREFIX}/status", "online", retain=True)
                last_publish = now

                log.info(
                    f"Publicat: addr=0x{frm['pack_addr']:02X} "
                    f"W1={frm['word1']}  W2={frm['word2']}  W3={frm['word3']}  "
                    f"CRC_OK={crc_ok_count}  fpm={fpm}"
                )

    except KeyboardInterrupt:
        log.info("Oprire manuala")
    finally:
        client.publish(f"{MQTT_PREFIX}/status", "offline", qos=1, retain=True).wait_for_publish(timeout=2)
        client.disconnect()
        client.loop_stop()
        if ser.is_open:
            ser.close()
        log.info(f"Stop. Total frame-uri CRC OK: {crc_ok_count}")


def open_serial():
    return serial.Serial(SERIAL_PORT, BAUD_RATE, bytesize=serial.EIGHTBITS,
                         parity=serial.PARITY_NONE, stopbits=serial.STOPBITS_ONE,
                         timeout=0.1, write_timeout=1, exclusive=True)


def capture():
    duration = int(cfg.get("capture_seconds", 60))
    log.info("Captură RX: %s @ %s 8N1, %s secunde, fără MQTT/TX",
             SERIAL_PORT, BAUD_RATE, duration)
    with open_serial() as ser:
        deadline = time.monotonic() + duration
        total = 0
        while time.monotonic() < deadline:
            chunk = ser.read(256)
            if chunk:
                total += len(chunk)
                log.info("RX %s %s", datetime.now(timezone.utc).isoformat(),
                         chunk.hex(" ").upper())
    log.info("Captură terminată: %s bytes RX", total)


def telemetry_name(key):
    names = {
        "bms_serial": "Serie BMS", "pack_serial": "Serie acumulator", "pack_barcode": "Cod de bare acumulator",
        "bms_model": "Model BMS", "bms_manufactured": "Data fabricației BMS",
        "pack_manufactured": "Data fabricației acumulatorului", "balance_mode_code": "Cod mod balansare",
        "can_protocol_code": "Cod protocol CAN", "rs485_protocol_code": "Cod protocol RS485",
        "standby_sleep_mv": "Prag tensiune repaus", "standby_sleep_delay_min": "Întârziere repaus",
        "full_charge_calibration_v": "Tensiune calibrare încărcare completă",
        "full_charge_calibration_ma": "Curent calibrare încărcare completă",
        "cycle_damping_factor": "Factor amortizare cicluri", "cycle_coefficient_pct": "Coeficient cicluri",
        "total_charged_ah": "Sarcină totală încărcată", "total_discharged_ah": "Sarcină totală descărcată",
        "clock_delta_seconds_s": "Diferență ceas BMS − HA",
        "voltage": "Tensiune pachet", "current": "Curent", "power_w": "Putere baterie", "current_raw": "Curent brut",
        "soc": "Stare de încărcare (SoC)", "soh": "Stare de sănătate (SoH)", "cycles": "Cicluri",
        "remaining_capacity": "Capacitate rămasă", "full_capacity": "Capacitate maximă",
        "nominal_capacity": "Capacitate nominală", "full_capacity_ah": "Capacitate maximă (parametru)",
        "nominal_capacity_ah": "Capacitate nominală (parametru)",
        "cell_min_voltage": "Tensiune minimă celulă", "cell_max_voltage": "Tensiune maximă celulă",
        "cell_avg_voltage": "Tensiune medie celule", "cell_delta_mv": "Diferență tensiune celule",
        "cell_count_reported": "Număr celule raportate", "cell_count_published": "Număr celule publicate",
        "cell_min_index": "Celula cu tensiune minimă", "cell_max_index": "Celula cu tensiune maximă",
        "ntc_min": "Temperatură minimă NTC", "ntc_max": "Temperatură maximă NTC", "ntc_delta": "Diferență temperatură NTC",
        "mos_temperature": "Temperatură MOS", "ambient_temperature": "Temperatură ambient",
        "charge_voltage_limit_v": "Limită BMS tensiune încărcare", "discharge_voltage_limit_v": "Limită BMS tensiune descărcare",
        "charge_current_limit_a": "Limită BMS curent încărcare", "discharge_current_limit_a": "Limită BMS curent descărcare",
        "balance_activation_mv": "Tensiune pornire balans", "balance_delta_mv": "Diferență tensiune pentru balans",
        "alarm_mask": "Mască alarme", "protection_mask": "Mască protecții",
    }
    if key in names:
        return names[key]
    if key.startswith("cell_") and key[5:].isdigit():
        return f"Tensiune celula {key[5:]}"
    if key.startswith("ntc_") and key[4:].isdigit():
        return f"Temperatură NTC {key[4:]}"
    groups = {
        "cell_ov": "supratensiune celulă", "cell_uv": "subtensiune celulă",
        "pack_ov": "supratensiune pachet", "pack_uv": "subtensiune pachet",
        "cell_delta": "diferență tensiune celule", "temp_delta": "diferență temperatură",
        "charge_ot": "temperatură ridicată la încărcare", "charge_ut": "temperatură joasă la încărcare",
        "discharge_ot": "temperatură ridicată la descărcare", "discharge_ut": "temperatură joasă la descărcare",
        "mos_ot": "supratemperatură MOS", "ambient_ot": "temperatură ambient ridicată",
        "ambient_ut": "temperatură ambient joasă", "soc_low": "nivel de încărcare scăzut",
        "charge_oc": "supracurent la încărcare", "charge_oc2": "supracurent la încărcare (treapta 2)",
        "discharge_oc": "supracurent la descărcare", "discharge_oc2": "supracurent la descărcare (treapta 2)",
        "short_circuit": "scurtcircuit",
    }
    for prefix, label in (("alarm", "Alarmă activă"), ("protection", "Protecție activă")):
        if key.startswith(prefix + "_") and key.endswith("_active"):
            return f"{label}: {groups[key[len(prefix) + 1:-7]]}"
    suffixes = {"alarm": "Prag alarmă", "alarm_recovery": "Prag revenire alarmă",
                "alarm_delay_ms": "Întârziere alarmă", "protection": "Prag protecție",
                "protection_recovery": "Prag revenire protecție", "protection_delay_ms": "Întârziere protecție",
                "protection_recovery_delay_s": "Timp revenire protecție", "lock_count": "Declanșări până la blocare"}
    for group, label in groups.items():
        if key.startswith(group + "_"):
            suffix = key[len(group) + 1:]
            for unit in ("_mv", "_v", "_c", "_a", "_pct"):
                suffix = suffix.removesuffix(unit)
            if suffix in suffixes:
                return f"{suffixes[suffix]}: {label}"
    return key.replace("_", " ").capitalize()


def display_precision(key, unit):
    if unit == "V":
        is_cell = (key.startswith("cell_") and
                   (key[5:].isdigit() or key.endswith("_voltage")))
        return 3 if is_cell else 1
    if unit in {"°C", "mV", "s", "ms", "%", "A", "Ah"}:
        return 0
    return None


def telemetry_unit(key):
    units = {"current": "A", "voltage": "V", "soc": "%", "soh": "%", "remaining_capacity": "Ah",
         "full_capacity": "Ah", "nominal_capacity": "Ah"}
    unit = units.get(key)
    if key.startswith("cell_") and key.removeprefix("cell_").isdigit():
        unit = "V"
    if key.endswith("_voltage"):
        unit = "V"
    if key.startswith("ntc_") or key.endswith(("_temperature", "_c")):
        unit = "°C"
    if key.endswith("_mv"):
        unit = "mV"
    elif key.endswith("_ms"):
        unit = "ms"
    elif key.endswith("_ah"):
        unit = "Ah"
    for suffix, symbol in (("_v", "V"), ("_a", "A"), ("_s", "s"), ("_pct", "%"), ("_w", "W"), ("_ma", "mA"), ("_delay_min", "min")):
        if key.endswith(suffix):
            unit = symbol
    return unit


def rounded_values(values):
    result = dict(values)
    for key, value in values.items():
        precision = display_precision(key, telemetry_unit(key))
        if precision is not None and type(value) in (int, float):
            result[key] = round(value, precision) if precision else round(value)
    return result


def telemetry_discovery(client, topic, values, interval):
    for key, value in values.items():
        unit = telemetry_unit(key)
        config = {
            "unique_id": f"{DEVICE_ID}_up_{key}",
            "name": telemetry_name(key),
            "device": {"identifiers": [DEVICE_ID], "name": DEVICE_NAME,
                       "manufacturer": "JBD", "model": "UP16S015"},
            "state_topic": topic,
            "value_template": "{{ value_json." + key + " }}",
            "availability_topic": f"{MQTT_PREFIX}/up/status",
            "expire_after": 3 * interval,
        }
        if unit:
            config["unit_of_measurement"] = unit
        precision = display_precision(key, unit)
        if precision is not None:
            config["suggested_display_precision"] = precision
        if unit == "°C":
            config.update(device_class="temperature", state_class="measurement")
        if key in {"bms_manufactured", "pack_manufactured"}:
            config["device_class"] = "date"
        if key == "current":
            config.update(device_class="current", state_class="measurement")
        if unit == "V":
            config["device_class"] = "voltage"
        if "/parameters/" in topic or key in {"current_raw", "clock_delta_seconds_s"}:
            config["entity_category"] = "diagnostic"
        domain = "sensor"
        if isinstance(value, bool):
            domain = "binary_sensor"
            config.update(value_template="{{ 'ON' if value_json." + key + " else 'OFF' }}",
                          device_class="problem")
        client.publish(f"homeassistant/{domain}/{DEVICE_ID}/up_{key}/config",
                       json.dumps(config), qos=1, retain=True)


class ParameterReadLog:
    """Limit warnings per block without hiding persistent failures."""

    def __init__(self, logger):
        self.logger = logger
        self.failures = {}
        self.last_warning = {}

    def failed(self, block, error, now):
        count = self.failures.get(block, 0) + 1
        self.failures[block] = count
        last = self.last_warning.get(block)
        if count >= 3 and (last is None or now - last >= 300):
            self.logger.warning("Parametri %s: %d citiri consecutive eșuate: %s", block, count, error)
            self.last_warning[block] = now
        else:
            self.logger.debug("Parametri %s: citire eșuată (%d): %s; reîncerc doar citirea", block, count, error)

    def recovered(self, block):
        count = self.failures.pop(block, 0)
        if self.last_warning.pop(block, None) is not None:
            self.logger.info("Parametri %s: citire restabilită după %d eșecuri", block, count)


def telemetry():
    if BAUD_RATE != 19200:
        sys.exit("Modul up_read a fost validat numai la 19200 baud")
    base = f"{MQTT_PREFIX}/up"
    log.info("up_read: %s @ %s, MQTT %s:%s, topic %s/state",
             SERIAL_PORT, BAUD_RATE, MQTT_HOST, MQTT_PORT, base)
    status = f"{base}/status"
    rtc_enabled = cfg.get("enable_clock_write", False)
    clock_trace = cfg.get("trace_clock_write", False)
    tz = ZoneInfo(cfg.get("clock_timezone", "Europe/Bucharest"))
    clock_requests = Queue(maxsize=1)
    bench_enabled = cfg.get("enable_bench_param_test", False)
    bench_requests = Queue(maxsize=1)
    bench_topic = f"{base}/bench/charge_oc2/set"
    arm_topic = f"{base}/bench/arm"
    bench_discovery = f"homeassistant/button/{DEVICE_ID}/up_bench_charge_oc2/config"
    restore_discovery = f"homeassistant/button/{DEVICE_ID}/up_bench_restore_oc2/config"
    soc_up_discovery = f"homeassistant/button/{DEVICE_ID}/up_soc_increase/config"
    soc_down_discovery = f"homeassistant/button/{DEVICE_ID}/up_soc_decrease/config"
    arm_discovery = f"homeassistant/switch/{DEVICE_ID}/up_bench_arm/config"
    arm_deadline = 0.0
    link_generation = object()
    clock_topic = f"{base}/clock/sync"
    clock_discovery = f"homeassistant/button/{DEVICE_ID}/up_clock_sync/config"
    stopped = Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    signal.signal(signal.SIGINT, lambda *_: stopped.set())
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=DEVICE_ID)
    if MQTT_USER:
        client.username_pw_set(MQTT_USER, MQTT_PASS)
    client.will_set(status, "offline", qos=1, retain=True)
    def connected(client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            log.error("MQTT: %s", reason_code)
        else:
            log.info("up_read: MQTT conectat")
            client.publish(status, "offline", qos=1, retain=True)
            device = {"identifiers": [DEVICE_ID], "name": DEVICE_NAME}
            if bench_enabled:
                client.publish(f"{arm_topic}/state", "OFF", qos=1, retain=True)
                client.publish(arm_discovery, json.dumps({
                    "name": "Permite o scriere BMS (60 s)", "unique_id": f"{DEVICE_ID}_up_bench_arm",
                    "device": device, "availability_topic": status, "command_topic": f"{arm_topic}/set",
                    "state_topic": f"{arm_topic}/state", "retain": False,
                }), qos=1, retain=True)
                for topic, key, label, payload in (
                    (bench_discovery, "up_bench_charge_oc2", "Banc: test OC2 încărcare 180 → 175 A", "TEST_180_TO_175_ON_BENCH"),
                    (restore_discovery, "up_bench_restore_oc2", "Banc: restaurează OC2 la 180 A", "RESTORE_175_TO_180_ON_BENCH"),
                    (soc_up_discovery, "up_soc_increase", "Banc: SoC +5 puncte procentuale", "SOC_PLUS_5"),
                    (soc_down_discovery, "up_soc_decrease", "Banc: SoC −5 puncte procentuale", "SOC_MINUS_5"),
                ):
                    client.publish(topic, json.dumps({
                        "name": label, "unique_id": f"{DEVICE_ID}_{key}", "device": device,
                        "availability_topic": status, "command_topic": bench_topic,
                        "payload_press": payload, "retain": False,
                    }), qos=1, retain=True)
                client.subscribe([(bench_topic, 0), (f"{arm_topic}/set", 0)])
            else:
                for topic in (bench_discovery, restore_discovery, soc_up_discovery, soc_down_discovery, arm_discovery):
                    client.publish(topic, b"", qos=1, retain=True)
            if rtc_enabled:
                client.publish(clock_discovery, json.dumps({
                    "name": "Sincronizează ceasul BMS", "unique_id": f"{DEVICE_ID}_up_clock_sync",
                    "device": {"identifiers": [DEVICE_ID], "name": DEVICE_NAME},
                    "availability_topic": status, "command_topic": clock_topic,
                    "payload_press": "SYNC", "retain": False,
                }), qos=1, retain=True)
                client.subscribe(clock_topic, qos=0)
            else:
                client.publish(clock_discovery, b"", qos=1, retain=True)

    def received(client, userdata, message):
        nonlocal arm_deadline
        if bench_enabled and not message.retain:
            now = time.monotonic()
            if message.topic == f"{arm_topic}/set" and message.payload in (b"ON", b"OFF"):
                armed = message.payload == b"ON"
                arm_deadline = now + 60 if armed else 0
                client.publish(f"{arm_topic}/state", "ON" if armed else "OFF", qos=1, retain=True)
            elif message.topic == bench_topic and now < arm_deadline:
                target = {b"TEST_180_TO_175_ON_BENCH": 175, b"RESTORE_175_TO_180_ON_BENCH": 180, b"SOC_PLUS_5": "soc_up", b"SOC_MINUS_5": "soc_down"}.get(message.payload)
                if target is not None:
                    try:
                        bench_requests.put_nowait((now, target, link_generation))
                    except Full:
                        log.warning("Există deja o cerere de scriere OC2")
        if rtc_enabled and message.topic == clock_topic and not message.retain and message.payload == b"SYNC":
            try:
                clock_requests.put_nowait(time.monotonic())
            except Full:
                log.warning("Există deja o cerere de sincronizare")

    def disconnected(client, userdata, flags, reason, properties):
        nonlocal arm_deadline, link_generation
        arm_deadline = 0
        link_generation = object()

    client.on_disconnect = disconnected
    client.on_connect = connected
    client.on_message = received

    with open_serial() as port:
        client.connect(MQTT_HOST, MQTT_PORT)
        client.loop_start()
        discovered = {}
        param_read_log = ParameterReadLog(log)
        next_params = dict.fromkeys(("performance", "system_pack", "system_capacity"), 0)
        next_clock_read = 0
        clock_interval = max(60, PUBLISH_INTERVAL)
        first_sample = True
        configured_cells = int(cfg.get("cell_count", 0))

        def publish_values(topic, values, interval):
            if not client.is_connected():
                return
            keys = set(values)
            if discovered.get(topic) != keys:
                telemetry_discovery(client, topic, values, interval)
                discovered[topic] = keys
            if cfg.get("round_mqtt_values", False):
                values = rounded_values(values)
            client.publish(topic, json.dumps(values), qos=1)

        try:
            while not stopped.is_set():
                if not client.is_connected():
                    stopped.wait(1)
                    continue
                cycle_started = time.monotonic()
                if arm_deadline and cycle_started >= arm_deadline:
                    arm_deadline = 0
                    client.publish(f"{arm_topic}/state", "OFF", qos=1, retain=True)
                try:
                    state = live_state(poll(port, "live"), configured_cells)
                except (TimeoutError, ValueError) as exc:
                    log.warning("Telemetrie: %s", exc)
                    client.publish(status, "offline", qos=1, retain=True)
                    stopped.wait(PUBLISH_INTERVAL)
                    continue
                if first_sample or discovered.get(f"{base}/state") != set(state):
                    for index in range(state["cell_count_published"] + 1, 17):
                        client.publish(f"homeassistant/sensor/{DEVICE_ID}/up_cell_{index:02}/config",
                                       b"", qos=1, retain=True)
                if first_sample:
                    log.info("up_read: primul răspuns valid: %.2f V, %.2f%% SoC", state["voltage"], state["soc"])
                    first_sample = False
                log.debug("up_read: %s", state)
                publish_values(f"{base}/state", state, PUBLISH_INTERVAL)
                client.publish(status, "online", qos=1, retain=True)
                if time.monotonic() >= next_clock_read:
                    next_clock_read = time.monotonic() + clock_interval
                    try:
                        bms_clock = clock_value(poll(port, "clock"))
                        local = datetime.now(tz).replace(microsecond=0, tzinfo=None)
                        publish_values(f"{base}/clock/state", {
                            "clock_delta_seconds_s": int((bms_clock - local).total_seconds()),
                        }, clock_interval)
                    except (TimeoutError, ValueError) as exc:
                        log.warning("Citire ceas BMS: %s", exc)
                if cfg.get("read_parameters", False):
                    for block in next_params:
                        if stopped.is_set():
                            break
                        now = time.monotonic()
                        if now < next_params[block]:
                            continue
                        try:
                            values = parameter_state(block, poll(port, block))
                        except (TimeoutError, ValueError) as exc:
                            next_params[block] = now + max(30, PUBLISH_INTERVAL)
                            param_read_log.failed(block, exc, now)
                            continue
                        param_read_log.recovered(block)
                        refresh = 900 if block == "performance" else 6 * 3600
                        next_params[block] = now + refresh
                        publish_values(f"{base}/parameters/{block}", values, refresh)
                try:
                    bench_requested, target, generation = bench_requests.get_nowait()
                except Empty:
                    pass
                else:
                    if (generation is link_generation and not stopped.is_set() and client.is_connected()
                            and time.monotonic() < arm_deadline and time.monotonic() - bench_requested <= 15):
                        arm_deadline = 0
                        client.publish(f"{arm_topic}/state", "OFF", qos=1, retain=True)
                        try:
                            if target in ("soc_up", "soc_down"):
                                bench_result = adjust_soc_on_bench(port, 1 if target == "soc_up" else -1,
                                                                   lambda line: log.info("SoC %s", line))
                                next_params["system_capacity"] = 0
                                log.info("Corecție SoC: %s", bench_result)
                            else:
                                bench_result = bench_charge_oc2_test(port, lambda line: log.info("OC2 %s", line), target_a=target)
                                next_params["performance"] = 0
                                log.info("Test OC2: %s", bench_result)
                        except (OSError, ValueError) as exc:
                            bench_result = {"status": "unconfirmed"}
                            log.warning("Scriere %s neconfirmată; verifică valorile recitite, fără retry: %s", target, exc)
                    else:
                        bench_result = {"status": "rejected"}
                    client.publish(f"{base}/bench/charge_oc2/result", json.dumps(bench_result), qos=1)
                try:
                    requested = clock_requests.get_nowait()
                except Empty:
                    pass
                else:
                    if not stopped.is_set() and client.is_connected() and time.monotonic() - requested <= 15:
                        try:
                            before, after, outcome, delta = sync_clock(
                                port, datetime.now(tz),
                                trace=(lambda line: log.info("RTC %s", line)) if clock_trace else None,
                                on_delta=lambda seconds: log.info("RTC diferență înainte: BMS − HA = %+d s", seconds))
                            result = {"status": outcome, "delta_before_seconds": delta, "before": before.isoformat(), "after": after.isoformat()}
                            log.info("Ceas BMS: %s, %s → %s", outcome, before, after)
                            next_clock_read = 0
                        except (OSError, ValueError, serial.SerialException) as exc:
                            result = {"status": "unconfirmed"}
                            log.warning("Ceas BMS neconfirmat, fără retry: %s", exc)
                    else:
                        result = {"status": "expired"}
                    client.publish(f"{base}/clock/result", json.dumps(result), qos=1)
                stopped.wait(max(0, PUBLISH_INTERVAL - (time.monotonic() - cycle_started)))
        finally:
            try:
                if client.is_connected():
                    client.publish(status, "offline", qos=1, retain=True).wait_for_publish(timeout=2)
            finally:
                client.disconnect()
                client.loop_stop()


if __name__ == "__main__":
    mode = cfg.get("mode", "capture")
    if mode == "capture":
        capture()
    elif mode == "mqtt_diagnostic":
        main()
    elif mode == "up_read":
        telemetry()
    else:
        sys.exit(f"Mod necunoscut: {mode}")
