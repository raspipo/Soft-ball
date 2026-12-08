import base64
from datetime import datetime
import json
import os
import struct
import threading
import time
from flask import Flask, jsonify, render_template
import paho.mqtt.client as mqtt

app = Flask(__name__)

# MQTT configuratie
MQTT_BROKER = "eu1.cloud.thethings.network"
MQTT_PORT = 1883
MQTT_USER = "softwet@ttn"
MQTT_PASS = os.environ.get("MQTT_PASS", "")
MQTT_TOPIC = "v3/+/devices/+/up"

# Veiligheidsdrempels
TEMP_LOW_MAX = 5.0
TEMP_HIGH_MIN = 30.0
TEMP_CRITICAL_MIN = 45.0

HUM_LOW_MAX = 30.0
HUM_HIGH_MIN = 70.0

GAS_WARN_ADC = 1000
GAS_DANGER_ADC = 2200

sensor_data = {
    "temperature": 0.0,
    "humidity": 0.0,
    "gas_adc": 0,
    "gas_voltage": 0.0,
    "gas_alarm": False,
    "gps_fix": False,
    "gps_satellites": 0,
    "latitude": 0.0,
    "longitude": 0.0,
    "last_updated": "Geen data",
    "alerts": {}
}


def evaluate_safety(data: dict) -> dict:
    # 1. Gassensor (Groen = veilig, Geel = verhoogd, Rood = gevaar)
    if data["gas_alarm"] or data["gas_adc"] >= GAS_DANGER_ADC:
        gas_status = {"color": "#dc2626", "label": "GEVAAR: Hoog gasniveau / Alarm!"}
    elif data["gas_adc"] >= GAS_WARN_ADC:
        gas_status = {"color": "#eab308", "label": "Waarschuwing: Licht verhoogd"}
    else:
        gas_status = {"color": "#16a34a", "label": "Veilig: Schone lucht"}

    # 2. Temperatuur (Blauw = koud, Groen = normaal, Oranje = hoog, Rood = kritiek)
    temp = data["temperature"]
    if temp >= TEMP_CRITICAL_MIN:
        temp_status = {"color": "#dc2626", "label": "KRITIEK: Extreme hitte!"}
    elif temp > TEMP_HIGH_MIN:
        temp_status = {"color": "#f97316", "label": "Waarschuwing: Te hoge temperatuur"}
    elif temp < TEMP_LOW_MAX:
        temp_status = {"color": "#2563eb", "label": "Let op: Lage temperatuur"}
    else:
        temp_status = {"color": "#16a34a", "label": "Veilig: Normale temperatuur"}

    # 3. Luchtvochtigheid (Geel = droog, Groen = normaal, Paars = te vochtig)
    hum = data["humidity"]
    if hum > HUM_HIGH_MIN:
        hum_status = {"color": "#9333ea", "label": "Waarschuwing: Hoge luchtvochtigheid"}
    elif hum < HUM_LOW_MAX:
        hum_status = {"color": "#eab308", "label": "Let op: Lage luchtvochtigheid"}
    else:
        hum_status = {"color": "#16a34a", "label": "Veilig: Normale luchtvochtigheid"}

    # 4. GPS Status (Groen = actieve fix, Grijs = geen fix)
    if data["gps_fix"]:
        gps_status = {"color": "#16a34a", "label": f"Actieve GPS Fix ({data['gps_satellites']} sats)"}
    else:
        gps_status = {"color": "#64748b", "label": f"Zoeken naar satellieten ({data['gps_satellites']} sats)"}

    return {
        "gas": gas_status,
        "temperature": temp_status,
        "humidity": hum_status,
        "gps": gps_status
    }


def decode_payload(payload_bytes: bytes) -> dict:
    if len(payload_bytes) != 15:
        return {}

    temp_centi, hum_centi, gas_adc, flags, lat_fixed, lon_fixed = struct.unpack(">h H H B i i", payload_bytes)
    gas_voltage = (gas_adc * 3.3) / 4095.0

    decoded = {
        "temperature": round(temp_centi / 100.0, 2),
        "humidity": round(hum_centi / 100.0, 2),
        "gas_adc": gas_adc,
        "gas_voltage": round(gas_voltage, 2),
        "gas_alarm": bool(flags & 0x01),
        "gps_fix": bool(flags & 0x02),
        "gps_satellites": (flags >> 2) & 0x3F,
        "latitude": round(lat_fixed / 1000000.0, 6),
        "longitude": round(lon_fixed / 1000000.0, 6),
    }
    decoded["alerts"] = evaluate_safety(decoded)
    return decoded


def on_connect(client, userdata, flags, rc):
    client.subscribe(MQTT_TOPIC)


def on_message(client, userdata, msg):
    global sensor_data
    raw = msg.payload

    try:
        parsed_json = json.loads(raw.decode("utf-8"))
        if "uplink_message" in parsed_json and "frm_payload" in parsed_json["uplink_message"]:
            raw = base64.b64decode(parsed_json["uplink_message"]["frm_payload