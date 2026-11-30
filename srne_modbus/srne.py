"""One serial owner; explicit SRNE register map; one optional checked write."""
import json
import logging
import re
import signal
import time
from queue import Empty, Full, Queue
from threading import Event

import minimalmodbus
import paho.mqtt.client as mqtt
import serial

LOG = logging.getLogger(__name__)
# shakthisachintha/SRNE-Hybrid-Inverter-Monitor, python/src/srnecommands.py
FIELDS = {
    "battery_soc": (0x0100, 0, False, "%", "battery"),
    "battery_voltage": (0x0101, 1, False, "V", "voltage"),
    "battery_current": (0x0102, 1, True, "A", "current"),
    "battery_charge_power": (0x010E, 0, False, "W", "power"),
    "pv_voltage": (0x0107, 1, False, "V", "voltage"),
    "pv_current": (0x0108, 1, False, "A", "current"),
    "pv_power": (0x0109, 0, False, "W", "power"),
    "output_power": (0x021B, 0, False, "W", "power"),
    "grid_charge_current": (0x021E, 1, False, "A", "current"),
    "charge_limit": (0xE20A, 1, False, "A", "current"),
}
ERRORS = (serial.SerialException, minimalmodbus.ModbusException, OSError, ValueError)


def command_value(payload, ceiling):
    if not re.fullmatch(rb"[0-9]{1,2}(?:\.0+)?", payload):
        raise ValueError("Curentul trebuie să fie exprimat în amperi întregi")
    value = int(payload.split(b".")[0])
    if not 5 <= value <= ceiling or value % 5:
        raise ValueError("Valoarea trebuie să fie între 5 A și plafon, în pași de 5 A")
    return value


def read(port, key):
    addr, decimals, signed, _, _ = FIELDS[key]
    return port.read_register(addr, decimals, functioncode=3, signed=signed)


def change_limit(port, value, ceiling):
    if type(value) is not int or value < 5 or value > min(ceiling, 80) or value % 5:
        raise ValueError("Limită în afara intervalului autorizat")
    previous = read(port, "charge_limit")
    if not 0 <= previous <= 80:
        raise ValueError("Registrul nu are o valoare plauzibilă pentru acest profil")
    if previous != value:
        port.write_register(FIELDS["charge_limit"][0], value, 1, functioncode=6)
    actual = read(port, "charge_limit")
    if actual != value:
        raise ValueError(f"Recitirea nu confirmă comanda: {actual} A")
    return actual


def main(cfg):
    device_id = cfg["device_id"]
    base = f"srne/{device_id}"
    status, command = f"{base}/status", f"{base}/charge_limit/set"
    write_status = f"{base}/write_status"
    ceiling = cfg["write_max_amps"] - cfg["write_max_amps"] % 5
    enabled = cfg["enable_writes"] and ceiling >= 5
    interval = cfg["poll_interval"]
    stop = Event()
    commands = Queue(maxsize=1)
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    path = cfg["serial_port"].strip()
    port = minimalmodbus.Instrument(path, cfg["slave_id"])
    port.serial.baudrate = cfg["baud_rate"]
    port.serial.exclusive = True
    port.serial.timeout = 0.5
    port.serial.write_timeout = 1
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"srne-{device_id}", clean_session=True)
    if cfg["mqtt_user"]:
        client.username_pw_set(cfg["mqtt_user"], cfg["mqtt_password"])
    client.will_set(status, "offline", qos=1, retain=True)
    number_config = f"homeassistant/number/{device_id}/charge_limit_set/config"

    def connected(client, userdata, flags, reason, properties):
        if reason.is_failure:
            LOG.error("MQTT: %s", reason)
            return
        client.publish(status, "offline", qos=1, retain=True)
        device = {"identifiers": [device_id], "name": "Invertor SRNE", "model": "HF2430S80-H", "manufacturer": "SRNE"}
        def entity(key, unit, kind):
            return {"name": key.replace("_", " ").capitalize(), "unique_id": f"{device_id}_{key}",
                    "device": device, "state_topic": f"{base}/{key}", "availability_topic": status,
                    "unit_of_measurement": unit, "device_class": kind}
        for key, (_, _, _, unit, kind) in FIELDS.items():
            data = entity(key, unit, kind)
            data["default_entity_id"] = f"sensor.invertor_srne_{key}"
            data.update(expire_after=3 * interval + 10, state_class="measurement")
            if key == "charge_limit":
                data["entity_category"] = "diagnostic"
            client.publish(f"homeassistant/sensor/{device_id}/{key}/config", json.dumps(data), qos=1, retain=True)
        if enabled:
            data = entity("charge_limit_set", "A", "current")
            data.update(state_topic=f"{base}/charge_limit", command_topic=command,
                        availability=[{"topic": status}, {"topic": write_status}],
                        availability_mode="all", min=5,
                        max=ceiling, step=5, mode="box", optimistic=False)
            del data["availability_topic"]
            client.publish(write_status, "offline", qos=1, retain=True)
            client.publish(number_config, json.dumps(data), qos=1, retain=True)
            client.subscribe(command, qos=1)
        else:
            client.publish(number_config, b"", qos=1, retain=True)
        LOG.info("MQTT conectat; scriere %s", "activată" if enabled else "dezactivată")

    def received(client, userdata, message):
        if not enabled or message.topic != command or message.retain:
            return
        try:
            commands.put_nowait((time.monotonic(), command_value(message.payload, ceiling)))
        except (ValueError, Full) as exc:
            LOG.warning("Comandă respinsă: %s", exc)

    client.on_connect = connected
    client.on_message = received
    LOG.info("SRNE %s @ %s, slave %s; topic %s", path, cfg["baud_rate"], cfg["slave_id"], base)
    client.connect(cfg["mqtt_host"], cfg["mqtt_port"])
    client.loop_start()
    try:
        while not stop.is_set():
            ready = False
            online = False
            for key in FIELDS:
                if stop.is_set():
                    break
                try:
                    value = read(port, key)
                except ERRORS as exc:
                    LOG.warning("Citire %s: %s", key, exc)
                    if key == "battery_soc":
                        break
                    continue
                online = True
                client.publish(f"{base}/{key}", str(value), qos=1)
                if key == "charge_limit":
                    ready = 0 <= value <= 80
            client.publish(status, "online" if online else "offline", qos=1, retain=True)
            client.publish(write_status, "online" if ready else "offline", qos=1, retain=True)
            try:
                received_at, value = commands.get_nowait()
            except Empty:
                pass
            else:
                if (ready and client.is_connected() and not stop.is_set()
                        and time.monotonic() - received_at <= interval + 8):
                    try:
                        actual = change_limit(port, value, ceiling)
                        client.publish(f"{base}/charge_limit", str(actual), qos=1)
                        client.publish(f"{base}/command_result", "confirmed")
                        LOG.info("Limită confirmată prin recitire: %s A", actual)
                    except ERRORS as exc:
                        LOG.error("Scriere neconfirmată; verifică pe invertor: %s", exc)
                        client.publish(f"{base}/command_result", "unconfirmed")
                else:
                    client.publish(f"{base}/command_result", "rejected_offline")
            stop.wait(interval)
    finally:
        try:
            if client.is_connected():
                client.publish(status, "offline", qos=1, retain=True).wait_for_publish(timeout=2)
        finally:
            client.disconnect()
            client.loop_stop()
            port.serial.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with open("/data/options.json") as config:
        main(json.load(config))
