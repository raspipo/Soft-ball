import base64
import json
import os
import struct
import threading
from datetime import datetime, timezone

import paho.mqtt.client as mqtt
from flask import Flask, jsonify, render_template_string

app = Flask(__name__)

# MQTT configuration
MQTT_BROKER = "eu1.cloud.thethings.network"
MQTT_PORT = 1883
MQTT_USER = "softwet@ttn"
MQTT_PASS = "NNSXS.5X2TMX4LA5KHOVST6A5QWB43XL2DTQI2YOPFM5Y.YIOLXXVUR7KNDTNWNDXAA2ZAHR35JYOJ4R56EGV7TTRCRPVGIRFA"
MQTT_TOPIC = "v3/+/devices/+/up"

# Safety thresholds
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
    "last_updated": "No data",
    "alerts": {},
}

data_lock = threading.Lock()


def evaluate_safety(data: dict) -> dict:
    if data["gas_alarm"] or data["gas_adc"] >= GAS_DANGER_ADC:
        gas_status = {
            "color": "#dc2626",
            "label": "DANGER: High gas level / alarm!",
        }
    elif data["gas_adc"] >= GAS_WARN_ADC:
        gas_status = {
            "color": "#eab308",
            "label": "Warning: Slightly elevated",
        }
    else:
        gas_status = {
            "color": "#16a34a",
            "label": "Safe: Clean air",
        }

    temp = data["temperature"]
    if temp >= TEMP_CRITICAL_MIN:
        temp_status = {
            "color": "#dc2626",
            "label": "CRITICAL: Extreme heat!",
        }
    elif temp > TEMP_HIGH_MIN:
        temp_status = {
            "color": "#f97316",
            "label": "Warning: Temperature too high",
        }
    elif temp < TEMP_LOW_MAX:
        temp_status = {
            "color": "#2563eb",
            "label": "Note: Low temperature",
        }
    else:
        temp_status = {
            "color": "#16a34a",
            "label": "Safe: Normal temperature",
        }

    hum = data["humidity"]
    if hum > HUM_HIGH_MIN:
        hum_status = {
            "color": "#9333ea",
            "label": "Warning: High humidity",
        }
    elif hum < HUM_LOW_MAX:
        hum_status = {
            "color": "#eab308",
            "label": "Note: Low humidity",
        }
    else:
        hum_status = {
            "color": "#16a34a",
            "label": "Safe: Normal humidity",
        }

    if data["gps_fix"]:
        gps_status = {
            "color": "#16a34a",
            "label": f"GPS fix active ({data['gps_satellites']} satellites)",
        }
    else:
        gps_status = {
            "color": "#64748b",
            "label": f"Searching for satellites ({data['gps_satellites']})",
        }

    return {
        "gas": gas_status,
        "temperature": temp_status,
        "humidity": hum_status,
        "gps": gps_status,
    }


def decode_payload(payload_bytes: bytes) -> dict:
    # Expected payload: 2-byte temp, 2-byte humidity, 2-byte gas ADC,
    # 1-byte flags, 4-byte latitude, 4-byte longitude = 15 bytes.
    if len(payload_bytes) != 15:
        return {}

    temp_centi, hum_centi, gas_adc, flags, lat_fixed, lon_fixed = struct.unpack(
        ">hHHBii", payload_bytes
    )

    decoded = {
        "temperature": round(temp_centi / 100.0, 2),
        "humidity": round(hum_centi / 100.0, 2),
        "gas_adc": gas_adc,
        "gas_voltage": round((gas_adc * 3.3) / 4095.0, 2),
        "gas_alarm": bool(flags & 0x01),
        "gps_fix": bool(flags & 0x02),
        "gps_satellites": (flags >> 2) & 0x3F,
        "latitude": round(lat_fixed / 1_000_000.0, 6),
        "longitude": round(lon_fixed / 1_000_000.0, 6),
    }

    decoded["alerts"] = evaluate_safety(decoded)
    return decoded


def on_connect(client, userdata, flags, rc):
    if rc == 0:
        app.logger.info("Connected to MQTT broker")
        client.subscribe(MQTT_TOPIC)
    else:
        app.logger.error("MQTT connection failed with code %s", rc)


def on_message(client, userdata, msg):
    try:
        message = json.loads(msg.payload.decode("utf-8"))
        encoded_payload = message["uplink_message"]["frm_payload"]
        payload_bytes = base64.b64decode(encoded_payload, validate=True)

        decoded = decode_payload(payload_bytes)
        if not decoded:
            app.logger.warning("Received payload with an unexpected length")
            return

        decoded["last_updated"] = datetime.now(timezone.utc).astimezone().isoformat(
            timespec="seconds"
        )

        with data_lock:
            sensor_data.update(decoded)

    except (
        UnicodeDecodeError,
        json.JSONDecodeError,
        KeyError,
        ValueError,
        struct.error,
    ) as exc:
        app.logger.warning("Could not process MQTT message: %s", exc)


@app.route("/api/data")
def api_data():
    with data_lock:
        return jsonify(sensor_data)


@app.route("/")
def dashboard():
    return render_template_string(
        """
        <!doctype html>
        <html lang="en">
        <head>
            <meta charset="utf-8">
            <meta name="viewport" content="width=device-width, initial-scale=1">
            <title>Sensor Control Center</title>
            <style>
                :root {
                    color-scheme: dark;
                    font-family: system-ui, sans-serif;
                    background: #0b1120;
                    color: #e5e7eb;
                }

                * {
                    box-sizing: border-box;
                }

                body {
                    max-width: 1100px;
                    margin: 0 auto;
                    padding: 2rem 1rem 4rem;
                }

                header {
                    display: flex;
                    justify-content: space-between;
                    align-items: center;
                    gap: 1rem;
                    margin-bottom: 2rem;
                }

                h1 {
                    margin: 0;
                    font-size: clamp(1.6rem, 4vw, 2.4rem);
                }

                h2 {
                    margin-top: 0;
                }

                .muted {
                    color: #94a3b8;
                }

                .overview {
                    display: grid;
                    grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
                    gap: 1rem;
                }

                .tile {
                    --status: #64748b;
                    display: block;
                    min-height: 180px;
                    padding: 1.25rem;
                    border: 2px solid var(--status);
                    border-radius: 16px;
                    background: #111827;
                    color: inherit;
                    text-decoration: none;
                    transition: filter 0.2s, box-shadow 0.2s, transform 0.2s;
                }

                .tile:hover {
                    transform: translateY(-3px);
                }

                .tile.active {
                    filter: brightness(1.4);
                    box-shadow: 0 0 24px var(--status);
                }

                .tile h2 {
                    margin-bottom: 0.5rem;
                }

                .value {
                    margin: 0.6rem 0;
                    font-size: 1.8rem;
                    font-weight: 700;
                }

                .status {
                    color: var(--status);
                    font-weight: 600;
                }

                .hint {
                    color: #cbd5e1;
                    font-size: 0.9rem;
                }

                .details {
                    margin-top: 2.5rem;
                }

                .detail-card {
                    --status: #64748b;
                    margin: 1rem 0;
                    padding: 1.25rem;
                    border-left: 5px solid var(--status);
                    border-radius: 10px;
                    background: #111827;
                    scroll-margin-top: 1rem;
                }

                .detail-card p {
                    margin: 0.4rem 0;
                }

                a.api-link {
                    color: #93c5fd;
                }

                @media (max-width: 600px) {
                    header {
                        align-items: flex-start;
                        flex-direction: column;
                    }
                }
            </style>
        </head>
        <body>
            <header>
                <div>
                    <h1>Sensor Control Center</h1>
                    <p class="muted">
                        Live overview · Last update:
                        <span id="last_updated">No data</span>
                    </p>
                </div>
                <a class="api-link" href="/api/data" target="_blank">
                    Open raw data
                </a>
            </header>

            <main>
                <section class="overview" aria-label="Sensor status overview">
                    <a class="tile" id="tile-gas" href="#detail-gas">
                        <h2>Gas</h2>
                        <p class="value" id="gas-value">—</p>
                        <p class="status" id="gas-status">Waiting for data</p>
                        <span class="hint">Select for details ↓</span>
                    </a>

                    <a class="tile" id="tile-temperature"
                       href="#detail-temperature">
                        <h2>Temperature</h2>
                        <p class="value" id="temperature-value">—</p>
                        <p class="status" id="temperature-status">
                            Waiting for data
                        </p>
                        <span class="hint">Select for details ↓</span>
                    </a>

                    <a class="tile" id="tile-humidity" href="#detail-humidity">
                        <h2>Humidity</h2>
                        <p class="value" id="humidity-value">—</p>
                        <p class="status" id="humidity-status">Waiting for data</p>
                        <span class="hint">Select for details ↓</span>
                    </a>

                    <a class="tile" id="tile-gps" href="#detail-gps">
                        <h2>GPS</h2>
                        <p class="value" id="gps-value">—</p>
                        <p class="status" id="gps-status">Waiting for data</p>
                        <span class="hint">Select for details ↓</span>
                    </a>
                </section>

                <section class="details">
                    <h2>Sensor details</h2>

                    <article class="detail-card" id="detail-gas">
                        <h3>Gas sensor</h3>
                        <p>ADC: <span id="gas-adc">—</span></p>
                        <p>Voltage: <span id="gas-voltage">—</span> V</p>
                        <p>Alarm: <span id="gas-alarm">—</span></p>
                    </article>

                    <article class="detail-card" id="detail-temperature">
                        <h3>Temperature</h3>
                        <p>Reading:
                            <span id="temperature-detail">—</span> °C
                        </p>
                    </article>

                    <article class="detail-card" id="detail-humidity">
                        <h3>Humidity</h3>
                        <p>Reading:
                            <span id="humidity-detail">—</span> %
                        </p>
                    </article>

                    <article class="detail-card" id="detail-gps">
                        <h3>GPS</h3>
                        <p>Fix: <span id="gps-fix">—</span></p>
                        <p>Satellites: <span id="gps-satellites">—</span></p>
                        <p>Latitude: <span id="latitude">—</span></p>
                        <p>Longitude: <span id="longitude">—</span></p>
                    </article>
                </section>
            </main>

            <script>
                function setStatus(sensor, alert) {
                    if (!alert) return;

                    const tile = document.getElementById(`tile-${sensor}`);
                    const detail = document.getElementById(`detail-${sensor}`);
                    const status = document.getElementById(`${sensor}-status`);

                    tile.style.setProperty("--status", alert.color);
                    detail.style.setProperty("--status", alert.color);
                    status.textContent = alert.label;

                    const isNormal = alert.color.toLowerCase() === "#16a34a";
                    tile.classList.toggle("active", !isNormal);
                }

                async function refresh() {
                    try {
                        const response = await fetch("/api/data", {
                            cache: "no-store"
                        });

                        if (!response.ok) {
                            throw new Error("Could not load sensor data");
                        }

                        const data = await response.json();

                        document.getElementById("last_updated").textContent =
                            data.last_updated;

                        document.getElementById("gas-value").textContent =
                            `${data.gas_adc} ADC`;
                        document.getElementById("gas-adc").textContent =
                            data.gas_adc;
                        document.getElementById("gas-voltage").textContent =
                            data.gas_voltage;
                        document.getElementById("gas-alarm").textContent =
                            data.gas_alarm ? "Active" : "Inactive";

                        document.getElementById("temperature-value").textContent =
                            `${data.temperature} °C`;
                        document.getElementById("temperature-detail").textContent =
                            data.temperature;

                        document.getElementById("humidity-value").textContent =
                            `${data.humidity} %`;
                        document.getElementById("humidity-detail").textContent =
                            data.humidity;

                        document.getElementById("gps-value").textContent =
                            data.gps_fix ? "Fix active" : "No fix";
                        document.getElementById("gps-fix").textContent =
                            data.gps_fix ? "Active" : "Searching";
                        document.getElementById("gps-satellites").textContent =
                            data.gps_satellites;
                        document.getElementById("latitude").textContent =
                            data.latitude;
                        document.getElementById("longitude").textContent =
                            data.longitude;

                        for (const sensor of [
                            "gas",
                            "temperature",
                            "humidity",
                            "gps"
                        ]) {
                            setStatus(sensor, data.alerts?.[sensor]);
                        }
                    } catch (error) {
                        console.error("Dashboard update failed:", error);
                    }
                }

                refresh();
                setInterval(refresh, 5000);
            </script>
        </body>
        </html>
        """
    )


def start_mqtt():
    if not MQTT_PASS:
        raise RuntimeError(
            "Set the MQTT_PASS environment variable before starting the app."
        )

    client = mqtt.Client()
    client.username_pw_set(MQTT_USER, MQTT_PASS)
    client.on_connect = on_connect
    client.on_message = on_message

    client.connect(MQTT_BROKER, MQTT_PORT, keepalive=60)
    client.loop_start()
    return client


if __name__ == "__main__":
    mqtt_client = start_mqtt()

    try:
        app.run(host="0.0.0.0", port=5000, debug=False)
    finally:
        mqtt_client.loop_stop()
        mqtt_client.disconnect()
