import json
import math
import struct

from scripts.generate_node_red_smart_dog_flow import (
    HOME_ASSISTANT,
    MODBUS_CLIENT,
    MQTT_BROKER,
    OUTPUT,
    READ_LAYOUTS,
    build_flow,
)


SETTINGS = OUTPUT.with_name("esa-comparison-settings.json")
BACKUP = OUTPUT.with_name("2026-09-11#12-11_backup_flows.json")


EXPECTED_SEQUENCES = [
    (40000, 8),
    (40014, 2),
    (40024, 6),
    (40038, 2),
    (40050, 2),
    (40082, 2),
    (41000, 8),
    (41023, 8),
    (41046, 8),
]

EXPECTED_MQTT_INPUTS = {
    "eos_connect/control/eos_ac_charge_demand",
    "eos_connect/control/eos_discharge_allowed",
    "eos_connect/status",
}


def _nodes():
    return json.loads(OUTPUT.read_text(encoding="utf-8"))


def _registers(raw):
    return list(struct.unpack(f">{len(raw) // 2}H", raw))


def _decode_like_flow(start_address, registers):
    raw = struct.pack(f">{len(registers)}H", *registers)
    result = {}
    for topic, _register, data_type, offset, factor, _unit in READ_LAYOUTS[start_address]:
        byte_offset = offset * 2
        if data_type == "s32":
            value = struct.unpack_from(">i", raw, byte_offset)[0]
        elif data_type == "u16":
            value = struct.unpack_from(">H", raw, byte_offset)[0]
        elif data_type == "f32":
            value = struct.unpack_from(">f", raw, byte_offset)[0]
        elif data_type == "u64":
            value = str(struct.unpack_from(">Q", raw, byte_offset)[0])
        else:  # pragma: no cover - protects future layout edits
            raise AssertionError(f"Unsupported layout type: {data_type}")
        result[topic] = value if data_type == "u64" else value * factor
    return result


def test_generated_asset_is_current_and_has_unique_resolved_wiring():
    nodes = _nodes()
    assert nodes == build_flow()

    ids = [node["id"] for node in nodes]
    assert len(ids) == len(set(ids))
    known = set(ids)
    for node in nodes:
        for output in node.get("wires", []):
            assert set(output) <= known

    tabs = [node for node in nodes if node["type"] == "tab"]
    assert [(tab["label"], tab["disabled"]) for tab in tabs] == [
        ("Smart Dog NEU", False)
    ]

    backup = json.loads(BACKUP.read_text(encoding="utf-8"))
    assert {node["id"] for node in nodes} == {node["id"] for node in backup}


def test_flow_uses_one_sequencer_one_flex_writer_and_embedded_configs():
    nodes = _nodes()
    types = [node["type"] for node in nodes]
    assert types.count("modbus-flex-sequencer") == 1
    assert types.count("modbus-flex-write") == 1
    assert "modbus-getter" not in types
    assert "modbus-write" not in types
    assert types.count("modbus-client") == 1
    assert types.count("mqtt-broker") == 1
    assert types.count("server") == 1
    assert types.count("global-config") == 1

    sequencer = next(node for node in nodes if node["type"] == "modbus-flex-sequencer")
    sequences = [
        (int(item["address"]), int(item["quantity"]))
        for item in sequencer["sequences"]
    ]
    assert sequences == EXPECTED_SEQUENCES
    assert sequencer["server"] == MODBUS_CLIENT

    writer = next(node for node in nodes if node["type"] == "modbus-flex-write")
    assert writer["server"] == MODBUS_CLIENT
    assert {node.get("broker") for node in nodes if node["type"].startswith("mqtt ")} == {
        MQTT_BROKER
    }
    assert {
        node.get("server")
        for node in nodes
        if node["type"] == "api-call-service"
    } == {HOME_ASSISTANT}


def test_flow_has_only_exact_qos_one_mqtt_subscriptions_and_no_schedules():
    nodes = _nodes()
    mqtt_inputs = [node for node in nodes if node["type"] == "mqtt in"]
    assert {node["topic"] for node in mqtt_inputs} == EXPECTED_MQTT_INPUTS
    assert all(node["qos"] == "1" for node in mqtt_inputs)
    assert all(node.get("crontab", "") == "" for node in nodes)
    assert [
        node["id"]
        for node in nodes
        if node["type"] == "inject" and node.get("repeat")
    ] == ["sdn_poll"]
    assert {
        node["id"]
        for node in nodes
        if node["type"] == "debug" and node.get("active", False)
    } == {
        "ec2996e52efec169",
        "29f029518dad11b0",
        "bc20481da974627d",
        "bb17ea81c8bc26ca",
        "6690b98140861571",
    }

    serialized = json.dumps(nodes).lower()
    for forbidden in ("getapikey", '"apikey"', "pv.support@", "timebase2015"):
        assert forbidden not in serialized


def test_mqtt_gate_starts_safe_and_invalid_values_cannot_release_permissions():
    nodes = _nodes()
    gate = next(node for node in nodes if node["id"] == "sdn_mqtt_gate")

    assert gate["initialize"].count("payload: false") == 2
    assert 'normalized === "true"' in gate["func"]
    assert 'normalized === "false"' in gate["func"]
    assert 'normalized === "1"' not in gate["func"]
    assert "state.chargeSeen = demand !== null" in gate["func"]
    assert "state.dischargeSeen = allowed !== null" in gate["func"]
    assert "if (invalidControl)" in gate["func"]
    assert gate["func"].count("payload: false") >= 4

    status = next(node for node in nodes if node["id"] == "sdn_mqtt_connection_status")
    guard = next(node for node in nodes if node["id"] == "sdn_mqtt_connection_guard")
    assert set(status["scope"]) == {
        "sdn_mqtt_charge",
        "sdn_mqtt_discharge",
        "sdn_mqtt_status",
    }
    assert 'status.fill === "green"' in guard["func"]
    assert 'payload: "offline"' in guard["func"]


def test_flow_keeps_helpers_but_uses_native_mqtt_outputs():
    nodes = _nodes()
    actions = [node for node in nodes if node["type"] == "api-call-service"]
    assert {node["action"] for node in actions} == {"input_number.set_value"}
    assert {node["entityId"][0] for node in actions} == {
        "input_number.node_red_load_power",
        "input_number.node_red_battery_soc",
        "input_number.node_red_battery_power",
    }
    assert len([node for node in nodes if node["type"] == "mqtt out"]) == 2

    telemetry = next(node for node in nodes if node["id"] == "sdn_telemetry")["func"]
    for topic in (
        "esa_energy/grid_import/state",
        "esa_energy/grid_export/state",
        "esa_energy/generated_power/state",
        "esa_energy/bhkw_power/state",
        "esa_energy/load_power/state",
        "esa_energy/battery_soc/state",
        "esa_energy/battery_power/state",
    ):
        assert topic in telemetry
    for topic in (
        "homeassistant/sensor/esa_energy/grid_import/config",
        "homeassistant/sensor/esa_energy/grid_export/config",
        "homeassistant/sensor/esa_energy/generated_power/config",
        "homeassistant/sensor/esa_energy/bhkw_power/config",
    ):
        assert topic in telemetry
    for metadata in (
        'name: "Energy Grid Import"',
        'objectId: "energy_grid_import"',
        'uniqueId: "esa_energy_grid_import"',
        'name: "Energy Grid Export"',
        'objectId: "energy_grid_export"',
        'uniqueId: "esa_energy_grid_export"',
        'name: "Energy Generated Power"',
        'objectId: "energy_generated_power"',
        'uniqueId: "esa_energy_generated_power"',
        'name: "Energy BHKW Power"',
        'objectId: "energy_bhkw_power"',
        'uniqueId: "esa_energy_bhkw_power"',
    ):
        assert metadata in telemetry
    bhkw_definition = telemetry.split("    bhkwPowerW: {", 1)[1].split("    },", 1)[0]
    for metadata in (
        'state: "esa_energy/bhkw_power/state"',
        'discovery: "homeassistant/sensor/esa_energy/bhkw_power/config"',
        'name: "Energy BHKW Power"',
        'objectId: "energy_bhkw_power"',
        'uniqueId: "esa_energy_bhkw_power"',
        'unit: "W"',
        'deviceClass: "power"',
    ):
        assert metadata in bhkw_definition
    assert (
        'new Set(["gridImportW", "gridExportW", "generatedPowerW", "loadPowerW", "bhkwPowerW"])'
        in telemetry
    )
    assert "nonNegativePowerTopics.has(msg.topic) && value < 0" in telemetry
    assert ">= 10000" in telemetry
    assert ">= 3600000" in telemetry
    assert "expire_after: 60" in telemetry
    assert "retain: false" in telemetry
    assert "retain: true" in telemetry
    assert telemetry.count("qos: 0") == 2
    assert 'state_class: "measurement"' in telemetry

    switch = next(node for node in nodes if node["id"] == "sdn_measurement_switch")
    assert switch["outputs"] == len(switch["rules"]) == len(switch["wires"]) == 8
    routes = {rule["v"]: switch["wires"][index] for index, rule in enumerate(switch["rules"])}
    assert "sdn_telemetry" in routes["gridImportW"]
    assert "sdn_telemetry" in routes["gridExportW"]
    assert "sdn_telemetry" in routes["generatedPowerW"]
    assert routes["bhkwPowerW"] == ["sdn_telemetry"]


def test_decoder_layout_covers_all_22_values_and_converts_battery_kw_to_w():
    assert sum(len(fields) for fields in READ_LAYOUTS.values()) == 22

    plant_limits = _decode_like_flow(
        40000,
        _registers(struct.pack(">iiii", 12345, 67890, -1, 755000)),
    )
    assert plant_limits == {
        "gridExportW": 12345,
        "generatedPowerW": 67890,
        "directMarketerMaxPowerW": -1,
        "supplierMaxPowerW": 755000,
    }

    battery_registers = _registers(struct.pack(">fffHH", 340.0, 1000.0, -12.5, 55, 98))
    decoded = _decode_like_flow(41000, battery_registers)
    assert math.isclose(decoded["batteryNominalPowerW"], 340000.0)
    assert math.isclose(decoded["batteryPowerW"], -12500.0)
    assert decoded["batteryNominalCapacityKWh"] == 1000.0
    assert decoded["batterySocPct"] == 55
    assert decoded["batterySohPct"] == 98

    signed = _decode_like_flow(40024, _registers(struct.pack(">iii", 755000, 620000, -7)))
    assert signed == {
        "gridImportW": 755000,
        "loadPowerW": 620000,
        "selfConsumptionW": -7,
    }

    bhkw = _decode_like_flow(40082, _registers(struct.pack(">i", -12345)))
    assert bhkw == {"bhkwPowerW": -12345}

    counters = _decode_like_flow(
        41023,
        _registers(struct.pack(">QQ", 9_007_199_254_740_993, 18_446_744_073_709_551_615)),
    )
    assert counters["batteryChargedWh"] == "9007199254740993"
    assert counters["batteryDischargedWh"] == "18446744073709551615"

    decoder = next(node for node in _nodes() if node["id"] == "sdn_decoder")["func"]
    decoder_node = next(node for node in _nodes() if node["id"] == "sdn_decoder")
    assert decoder_node["name"] == "22 Registerwerte dekodieren"
    assert "const decodedMessages = []" in decoder
    assert "return null;" in decoder
    assert "for (const decoded of decodedMessages) node.send(decoded)" in decoder


def test_bhkw_replaces_chp_topic_everywhere_and_uses_backup_global_config_id():
    nodes = _nodes()
    serialized_flow = json.dumps(nodes)
    serialized_generator = (OUTPUT.parents[1] / "scripts" / "generate_node_red_smart_dog_flow.py").read_text(
        encoding="utf-8"
    )

    assert "chpPowerW" not in serialized_flow
    assert "chpPowerW" not in serialized_generator
    assert "bhkwPowerW" in serialized_flow
    assert {node["id"] for node in nodes if node["type"] == "global-config"} == {
        "c545e0adbdfbe25f"
    }


def test_writer_is_whitelisted_and_encodes_float_and_int32_fc16():
    encoder = next(node for node in _nodes() if node["id"] == "sdn_write_encoder")[
        "func"
    ]
    for address in (40004, 40014, 41046, 41048, 41050, 41052):
        assert str(address) in encoder
    assert "buffer.writeFloatBE" in encoder
    assert "buffer.writeInt32BE" in encoder
    assert "fc: 16" in encoder
    assert "unitid: 2" in encoder


def test_comparison_profile_enables_mqtt_and_uses_discovered_soc():
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    assert settings["mqtt.enabled"] is True
    assert settings["mqtt.broker"] == "homeassistant"
    assert settings["mqtt.port"] == 1883
    assert settings["mqtt.tls"] is False
    assert settings["mqtt.ha_mqtt_auto_discovery"] is True
    assert settings["battery.soc_sensor"] == "sensor.energy_battery_soc"
    assert settings["load.load_sensor"] == "sensor.energy_load_power"
    assert settings["inverter.type"] == "default"
    assert "mqtt.user" not in settings
    assert "mqtt.password" not in settings
