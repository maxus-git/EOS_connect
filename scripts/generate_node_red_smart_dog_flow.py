"""Generate the importable ``Smart Dog NEU`` Node-RED flow."""

from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "deployment" / "node-red-smart-dog-neu.json"

TAB = "sdn_tab"
MODBUS_CLIENT = "94066e36157b6603"
MQTT_BROKER = "00969d63d3664c5d"
HOME_ASSISTANT = "3e1e1506.cfd1ba"


READ_LAYOUTS = {
    40000: [
        ["gridExportW", 40000, "s32", 0, 1, "W"],
        ["generatedPowerW", 40002, "s32", 2, 1, "W"],
        ["directMarketerMaxPowerW", 40004, "s32", 4, 1, "W"],
        ["supplierMaxPowerW", 40006, "s32", 6, 1, "W"],
    ],
    40014: [["directMarketerActive", 40014, "s32", 0, 1, None]],
    40024: [
        ["gridImportW", 40024, "s32", 0, 1, "W"],
        ["loadPowerW", 40026, "s32", 2, 1, "W"],
        ["selfConsumptionW", 40028, "s32", 4, 1, "W"],
    ],
    40038: [["batteryStatePct", 40038, "s32", 0, 1, "%"]],
    40050: [["gridReactivePowerVar", 40050, "s32", 0, 1, "VAr"]],
    40082: [["bhkwPowerW", 40082, "s32", 0, 1, "W"]],
    41000: [
        ["batteryNominalPowerW", 41000, "f32", 0, 1000, "W"],
        ["batteryNominalCapacityKWh", 41002, "f32", 2, 1, "kWh"],
        ["batteryPowerW", 41004, "f32", 4, 1000, "W"],
        ["batterySocPct", 41006, "u16", 6, 1, "%"],
        ["batterySohPct", 41007, "u16", 7, 1, "%"],
    ],
    41023: [
        ["batteryChargedWh", 41023, "u64", 0, 1, "Wh"],
        ["batteryDischargedWh", 41027, "u64", 4, 1, "Wh"],
    ],
    41046: [
        ["minDischargePct", 41046, "f32", 0, 1, "%"],
        ["maxDischargePct", 41048, "f32", 2, 1, "%"],
        ["minChargePct", 41050, "f32", 4, 1, "%"],
        ["maxChargePct", 41052, "f32", 6, 1, "%"],
    ],
}


DECODER_TEMPLATE = r"""const request = msg.modbusRequest || {};
const address = Number(request.address ?? msg.address);
const registers = Array.isArray(msg.payload)
    ? msg.payload
    : (msg.responseBuffer && Array.isArray(msg.responseBuffer.data)
        ? msg.responseBuffer.data
        : null);

const layouts = __LAYOUTS__;

const fields = layouts[address];
if (!fields || !registers) {
    node.warn("Unbekannte oder leere Modbus-Antwort für Startadresse " + address);
    return null;
}

const required = Math.max(...fields.map(field => field[3] + (field[2] === "u64" ? 4 : field[2] === "u16" ? 1 : 2)));
if (registers.length < required) {
    node.warn("Zu kurze Modbus-Antwort für " + address + ": " + registers.length + " statt " + required + " Register");
    return null;
}

const buffer = Buffer.alloc(registers.length * 2);
for (let i = 0; i < registers.length; i++) {
    const register = Number(registers[i]);
    if (!Number.isInteger(register) || register < 0 || register > 65535) {
        node.warn("Ungültiges Register an Offset " + i + " für " + address);
        return null;
    }
    buffer.writeUInt16BE(register, i * 2);
}

function decode(type, offset) {
    const byteOffset = offset * 2;
    if (type === "s32") return buffer.readInt32BE(byteOffset);
    if (type === "u16") return buffer.readUInt16BE(byteOffset);
    if (type === "f32") return buffer.readFloatBE(byteOffset);
    if (type === "u64") return buffer.readBigUInt64BE(byteOffset).toString();
    throw new Error("Nicht unterstützter Datentyp " + type);
}

const decodedMessages = [];
for (const [topic, register, type, offset, factor, unit] of fields) {
    let value = decode(type, offset);
    if (type !== "u64") {
        value = Number(value) * Number(factor);
        if (!Number.isFinite(value)) {
            node.warn("Ungültiger Wert aus Register " + register);
            return null;
        }
    }
    decodedMessages.push({topic, payload: value, register, unit});
}
for (const decoded of decodedMessages) node.send(decoded);
return null;"""

DECODER = DECODER_TEMPLATE.replace(
    "__LAYOUTS__", json.dumps(READ_LAYOUTS, ensure_ascii=False, separators=(",", ":"))
)


MQTT_GATE = r"""let state = context.get("state") || {
    online: false,
    chargeSeen: false,
    dischargeSeen: false,
    chargeAllowed: false,
    dischargeAllowed: false
};

function boolValue(value) {
    if (typeof value === "boolean") return value;
    if (typeof value === "string") {
        const normalized = value.trim().toLowerCase();
        if (normalized === "true") return true;
        if (normalized === "false") return false;
    }
    return null;
}

function numberValue(value) {
    if (typeof value === "number") return Number.isFinite(value) ? value : null;
    if (typeof value === "string" && value.trim() !== "") {
        const parsed = Number(value);
        return Number.isFinite(parsed) ? parsed : null;
    }
    return null;
}

let invalidControl = false;

if (msg.topic === "eos_connect/status") {
    state.online = String(msg.payload ?? "").trim().toLowerCase() === "online";
    if (!state.online) {
        // A new online session must provide both setpoints again. This prevents
        // cached values from being released ahead of reconnect publications.
        state.chargeSeen = false;
        state.dischargeSeen = false;
    }
} else if (msg.topic === "eos_connect/control/eos_ac_charge_demand") {
    const demand = numberValue(msg.payload);
    state.chargeSeen = demand !== null;
    state.chargeAllowed = demand !== null && demand > 0;
    invalidControl = demand === null;
    if (invalidControl) node.warn("Ungültige EOS-AC-Ladeanforderung: " + msg.payload);
} else if (msg.topic === "eos_connect/control/eos_discharge_allowed") {
    const allowed = boolValue(msg.payload);
    state.dischargeSeen = allowed !== null;
    state.dischargeAllowed = allowed === true;
    invalidControl = allowed === null;
    if (invalidControl) node.warn("Ungültige EOS-Entladefreigabe: " + msg.payload);
} else {
    node.warn("Unbekanntes EOS-MQTT-Topic: " + msg.topic);
    return null;
}

context.set("state", state);

if (invalidControl) {
    node.status({fill: "red", shape: "dot", text: "Ungültiger EOS-Sollwert – Laden/Entladen gesperrt"});
    return [
        {topic: "ladenFreigabe", payload: false},
        {topic: "entladenFreigabe", payload: false}
    ];
}

if (!state.online) {
    node.status({fill: "red", shape: "dot", text: "EOS offline – Laden/Entladen gesperrt"});
    return [
        {topic: "ladenFreigabe", payload: false},
        {topic: "entladenFreigabe", payload: false}
    ];
}

if (!state.chargeSeen || !state.dischargeSeen) {
    node.status({fill: "yellow", shape: "ring", text: "Warte auf beide retained Sollwerte"});
    return null;
}

node.status({
    fill: "green",
    shape: "dot",
    text: "EOS online | Laden " + (state.chargeAllowed ? "EIN" : "AUS") +
        " | Entladen " + (state.dischargeAllowed ? "EIN" : "AUS")
});
return [
    {topic: "ladenFreigabe", payload: state.chargeAllowed},
    {topic: "entladenFreigabe", payload: state.dischargeAllowed}
];"""


MQTT_GATE_INITIALIZE = r"""context.set("state", {
    online: false,
    chargeSeen: false,
    dischargeSeen: false,
    chargeAllowed: false,
    dischargeAllowed: false
});
node.send([
    {topic: "ladenFreigabe", payload: false},
    {topic: "entladenFreigabe", payload: false}
]);"""


MQTT_CONNECTION_GUARD = r"""const status = msg.status || {};
// A green MQTT-node status only means "connected to the broker"; EOS must still
// publish its own retained online state. Every other connection state is unsafe.
if (status.fill === "green") return null;
return {
    topic: "eos_connect/status",
    payload: "offline",
    mqttConnectionStatus: status.text || "missing"
};"""


CONTROLLER = r"""const NETZ_LIMIT_W = 755000;
const MIN_SEND_INTERVAL_MS = 5000;
const HYSTERESE_W = 5000;
const WAIT_FOR_SETPOINT = true;
const SOLL_TOLERANZ_W = 10000;
const SAFETY_REDUCTION_ENABLED = true;

function clamp(value, min, max) { return Math.min(Math.max(value, min), max); }
function formatKW(valueW) { return (valueW / 1000).toFixed(1); }

if (context.get("ladenFreigabe") === undefined) context.set("ladenFreigabe", false);
if (context.get("entladenFreigabe") === undefined) context.set("entladenFreigabe", false);

let forceCalculation = false;
switch (msg.topic) {
    case "gridImportW": {
        const value = Number(msg.payload);
        if (!Number.isFinite(value)) { node.warn("Ungültige Bezugsleistung: " + msg.payload); return null; }
        context.set("gridImportW", value);
        context.set("gridImportNew", true);
        break;
    }
    case "batteryPowerW": {
        const value = Number(msg.payload);
        if (!Number.isFinite(value)) { node.warn("Ungültige Speicher-Istleistung: " + msg.payload); return null; }
        context.set("batteryPowerW", value);
        context.set("batteryPowerNew", true);
        break;
    }
    case "batteryNominalPowerW": {
        const value = Number(msg.payload);
        if (!Number.isFinite(value) || value <= 0) { node.warn("Ungültige Speicher-Nennleistung: " + msg.payload); return null; }
        context.set("batteryNominalPowerW", value);
        forceCalculation = context.get("ladenFreigabe") === true;
        break;
    }
    case "ladenFreigabe": {
        const allowed = msg.payload === true;
        context.set("ladenFreigabe", allowed);
        context.set("lastChargeSetpointW", undefined);
        context.set("lastSendTime", undefined);
        if (!allowed) {
            node.status({fill: "grey", shape: "ring", text: "Laden AUS | 41050=0 / 41052=100"});
            return [null, null, {payload: 0, topic: "41050"}, {payload: 100, topic: "41052"}];
        }
        forceCalculation = true;
        break;
    }
    case "entladenFreigabe": {
        const allowed = msg.payload === true;
        context.set("entladenFreigabe", allowed);
        return [
            {payload: 0, topic: "41046"},
            {payload: allowed ? 100 : 0, topic: "41048"},
            null,
            null
        ];
    }
    default:
        node.warn("Unbekanntes internes Topic: " + msg.topic);
        return null;
}

if (context.get("ladenFreigabe") !== true) {
    node.status({fill: "grey", shape: "ring", text: "Laden AUS | 41050=0 / 41052=100"});
    return null;
}

const bothNew = context.get("gridImportNew") === true && context.get("batteryPowerNew") === true;
if (!bothNew && !forceCalculation) return null;
if (bothNew) {
    context.set("gridImportNew", false);
    context.set("batteryPowerNew", false);
}

const gridImportW = context.get("gridImportW");
const batteryPowerW = context.get("batteryPowerW");
const nominalPowerW = context.get("batteryNominalPowerW");
if (![gridImportW, batteryPowerW, nominalPowerW].every(Number.isFinite) || nominalPowerW <= 0) {
    node.status({fill: "yellow", shape: "ring", text: "Warte auf gültige Messwerte"});
    return null;
}

let newSetpointW = clamp(batteryPowerW + NETZ_LIMIT_W - gridImportW, 0, nominalPowerW);
const lastSetpointW = context.get("lastChargeSetpointW");
const hasLastSetpoint = Number.isFinite(lastSetpointW);
const safetyReduction = SAFETY_REDUCTION_ENABLED && hasLastSetpoint &&
    gridImportW > NETZ_LIMIT_W && newSetpointW < lastSetpointW;
const now = Date.now();
const lastSendTime = context.get("lastSendTime");

if (MIN_SEND_INTERVAL_MS > 0 && Number.isFinite(lastSendTime) && now - lastSendTime < MIN_SEND_INTERVAL_MS) {
    node.status({fill: "blue", shape: "ring", text: "Sendegrenze | Netz " + formatKW(gridImportW) + " kW"});
    return null;
}
if (WAIT_FOR_SETPOINT && hasLastSetpoint && !safetyReduction &&
    Math.abs(lastSetpointW - batteryPowerW) > SOLL_TOLERANZ_W) {
    node.status({fill: "yellow", shape: "ring", text: "Warte auf Speicher | Ist " +
        formatKW(batteryPowerW) + " / Soll " + formatKW(lastSetpointW) + " kW"});
    return null;
}
if (hasLastSetpoint && HYSTERESE_W > 0 && !safetyReduction &&
    Math.abs(newSetpointW - lastSetpointW) < HYSTERESE_W) {
    node.status({fill: "green", shape: "ring", text: "Hysterese | Netz " +
        formatKW(gridImportW) + " kW | Soll " + formatKW(lastSetpointW) + " kW"});
    return null;
}
if (hasLastSetpoint && Math.abs(newSetpointW - lastSetpointW) < 1 && !safetyReduction) return null;

let chargePct = Math.floor(clamp(newSetpointW / nominalPowerW * 100, 0, 100) * 100) / 100;
context.set("lastChargeSetpointW", newSetpointW);
context.set("lastSendTime", now);
node.status({
    fill: safetyReduction ? "red" : "green",
    shape: "dot",
    text: (safetyReduction ? "Reduziere | " : "") + "Netz " + formatKW(gridImportW) +
        " kW | Ist " + formatKW(batteryPowerW) + " | Soll " + formatKW(newSetpointW) +
        " kW (" + chargePct.toFixed(2) + " %)"
});

return [
    {payload: 0, topic: "41046"},
    {payload: context.get("entladenFreigabe") === true ? 100 : 0, topic: "41048"},
    {payload: chargePct, topic: "41050"},
    {payload: chargePct, topic: "41052"}
];"""


WRITE_ENCODER = r"""const address = Number(msg.topic ?? msg.address);
const value = Number(msg.payload);
const floatAddresses = new Set([41046, 41048, 41050, 41052]);
const intAddresses = new Set([40004, 40014]);

if ((!floatAddresses.has(address) && !intAddresses.has(address)) || !Number.isFinite(value)) {
    node.warn("Abgewiesener Modbus-Schreibzugriff: Adresse=" + address + ", Wert=" + msg.payload);
    return null;
}
if (floatAddresses.has(address) && (value < 0 || value > 100)) {
    node.warn("Prozentwert außerhalb 0..100 für Register " + address + ": " + value);
    return null;
}
if (intAddresses.has(address) && (!Number.isInteger(value) || value < -2147483648 || value > 2147483647)) {
    node.warn("Ungültiger Int32-Wert für Register " + address + ": " + value);
    return null;
}

const buffer = Buffer.alloc(4);
if (floatAddresses.has(address)) buffer.writeFloatBE(value, 0);
else buffer.writeInt32BE(value, 0);

msg.writeValue = value;
msg.payload = {
    value: [buffer.readUInt16BE(0), buffer.readUInt16BE(2)],
    fc: 16,
    unitid: 2,
    address,
    quantity: 2
};
return msg;"""


TELEMETRY = r"""const definitions = {
    gridImportW: {
        state: "esa_energy/grid_import/state",
        discovery: "homeassistant/sensor/esa_energy/grid_import/config",
        name: "Energy Grid Import", objectId: "energy_grid_import", uniqueId: "esa_energy_grid_import",
        unit: "W", deviceClass: "power"
    },
    gridExportW: {
        state: "esa_energy/grid_export/state",
        discovery: "homeassistant/sensor/esa_energy/grid_export/config",
        name: "Energy Grid Export", objectId: "energy_grid_export", uniqueId: "esa_energy_grid_export",
        unit: "W", deviceClass: "power"
    },
    generatedPowerW: {
        state: "esa_energy/generated_power/state",
        discovery: "homeassistant/sensor/esa_energy/generated_power/config",
        name: "Energy Generated Power", objectId: "energy_generated_power", uniqueId: "esa_energy_generated_power",
        unit: "W", deviceClass: "power"
    },
    bhkwPowerW: {
        state: "esa_energy/bhkw_power/state",
        discovery: "homeassistant/sensor/esa_energy/bhkw_power/config",
        name: "Energy BHKW Power", objectId: "energy_bhkw_power", uniqueId: "esa_energy_bhkw_power",
        unit: "W", deviceClass: "power"
    },
    loadPowerW: {
        state: "esa_energy/load_power/state",
        discovery: "homeassistant/sensor/esa_energy/load_power/config",
        name: "Energy Load Power", objectId: "energy_load_power", uniqueId: "esa_energy_load_power",
        unit: "W", deviceClass: "power"
    },
    batterySocPct: {
        state: "esa_energy/battery_soc/state",
        discovery: "homeassistant/sensor/esa_energy/battery_soc/config",
        name: "Energy Battery SOC", objectId: "energy_battery_soc", uniqueId: "esa_energy_battery_soc",
        unit: "%", deviceClass: "battery"
    },
    batteryPowerW: {
        state: "esa_energy/battery_power/state",
        discovery: "homeassistant/sensor/esa_energy/battery_power/config",
        name: "Energy Battery Power", objectId: "energy_battery_power", uniqueId: "esa_energy_battery_power",
        unit: "W", deviceClass: "power"
    }
};

const definition = definitions[msg.topic];
const value = Number(msg.payload);
const nonNegativePowerTopics = new Set(["gridImportW", "gridExportW", "generatedPowerW", "loadPowerW", "bhkwPowerW"]);
if (!definition || !Number.isFinite(value) || (nonNegativePowerTopics.has(msg.topic) && value < 0) ||
    (msg.topic === "batterySocPct" && (value < 0 || value > 100))) {
    node.warn("Ungültiger Telemetriewert für " + msg.topic + ": " + msg.payload);
    return null;
}

const now = Date.now();
const stateKey = "lastState_" + msg.topic;
const discoveryKey = "lastDiscovery_" + msg.topic;
let state = null;
let discovery = null;

if (now - (context.get(stateKey) || 0) >= 10000) {
    context.set(stateKey, now);
    state = {topic: definition.state, payload: String(Math.round(value)), qos: 0, retain: false};
}
if (now - (context.get(discoveryKey) || 0) >= 3600000) {
    context.set(discoveryKey, now);
    discovery = {
        topic: definition.discovery,
        qos: 0,
        retain: true,
        payload: JSON.stringify({
            name: definition.name,
            object_id: definition.objectId,
            unique_id: definition.uniqueId,
            state_topic: definition.state,
            unit_of_measurement: definition.unit,
            device_class: definition.deviceClass,
            state_class: "measurement",
            expire_after: 60,
            device: {
                identifiers: ["esa_energy_management"],
                name: "ESA Energy Management",
                manufacturer: "ESA GmbH"
            }
        })
    };
}
return [state, discovery];"""


MANUAL_WRITES = r"""const messages = {
    charge5: [[41050, 5], [41052, 5]],
    discharge10: [[41046, 10], [41048, 10]],
    reset: [[41046, 0], [41048, 100], [41050, 0], [41052, 100]]
};
const writes = messages[msg.topic];
if (!writes) return null;
for (const [address, value] of writes) node.send({topic: String(address), payload: value});
return null;"""


def base(node_id: str, node_type: str, x: int, y: int, **extra):
    return {"id": node_id, "type": node_type, "z": TAB, "x": x, "y": y, **extra}


def inject(node_id: str, name: str, x: int, y: int, payload, payload_type: str, topic=""):
    return base(
        node_id,
        "inject",
        x,
        y,
        name=name,
        props=[{"p": "payload"}, {"p": "topic", "vt": "str"}],
        repeat="",
        crontab="",
        once=False,
        onceDelay=0.1,
        topic=topic,
        payload=str(payload).lower() if payload_type == "bool" else str(payload),
        payloadType=payload_type,
        wires=[[]],
    )


def function(node_id: str, name: str, code: str, outputs: int, x: int, y: int, wires):
    return base(
        node_id,
        "function",
        x,
        y,
        name=name,
        func=code,
        outputs=outputs,
        timeout=0,
        noerr=0,
        initialize="",
        finalize="",
        libs=[],
        wires=wires,
    )


def ha_action(node_id: str, name: str, entity: str, x: int, y: int):
    return base(
        node_id,
        "api-call-service",
        x,
        y,
        name=name,
        server=HOME_ASSISTANT,
        version=7,
        debugenabled=False,
        action="input_number.set_value",
        floorId=[],
        areaId=[],
        deviceId=[],
        entityId=[entity],
        labelId=[],
        data='{"value": $number(payload)}',
        dataType="jsonata",
        mergeContext="",
        mustacheAltTags=False,
        outputProperties=[],
        queue="none",
        blockInputOverrides=True,
        domain="input_number",
        service="set_value",
        wires=[[]],
    )


def mqtt_in(node_id: str, name: str, topic: str, x: int, y: int):
    return base(
        node_id,
        "mqtt in",
        x,
        y,
        name=name,
        topic=topic,
        qos="1",
        datatype="auto-detect",
        broker=MQTT_BROKER,
        nl=False,
        rap=True,
        rh=0,
        inputs=0,
        wires=[["sdn_mqtt_gate"]],
    )


def build_flow():
    nodes = [
        {
            "id": TAB,
            "type": "tab",
            "label": "Smart Dog NEU",
            "disabled": False,
            "info": "MQTT-geführte SmartDog-Regelung. Vor Aktivierung altes EOS-MQTT und alten SmartDog-Flow deaktivieren.",
            "env": [],
        },
        base("sdn_comment_read", "comment", 180, 40, name="1. Modbus lesen – 9 Blocksequenzen", info="Alle Batterie-Leistungswerte werden direkt nach dem Lesen von kW nach W umgerechnet.", wires=[]),
        base(
            "sdn_poll",
            "inject",
            150,
            100,
            name="Alle Register alle 2 s",
            props=[{"p": "payload"}],
            repeat="2",
            crontab="",
            once=True,
            onceDelay=1,
            topic="",
            payload="",
            payloadType="date",
            wires=[["sdn_sequencer"]],
        ),
        base(
            "sdn_sequencer",
            "modbus-flex-sequencer",
            390,
            100,
            name="SmartDog Registerblöcke",
            sequences=[
                {"name": "plant_limits", "unitid": "2", "fc": "FC3", "address": "40000", "quantity": "8"},
                {"name": "direct_marketer_active", "unitid": "2", "fc": "FC3", "address": "40014", "quantity": "2"},
                {"name": "plant_power", "unitid": "2", "fc": "FC3", "address": "40024", "quantity": "6"},
                {"name": "battery_state", "unitid": "2", "fc": "FC3", "address": "40038", "quantity": "2"},
                {"name": "reactive_power", "unitid": "2", "fc": "FC3", "address": "40050", "quantity": "2"},
                {"name": "chp_power", "unitid": "2", "fc": "FC3", "address": "40082", "quantity": "2"},
                {"name": "battery_live", "unitid": "2", "fc": "FC3", "address": "41000", "quantity": "8"},
                {"name": "battery_counters", "unitid": "2", "fc": "FC3", "address": "41023", "quantity": "8"},
                {"name": "battery_setpoints", "unitid": "2", "fc": "FC3", "address": "41046", "quantity": "8"},
            ],
            server=MODBUS_CLIENT,
            showStatusActivities=False,
            showErrors=True,
            showWarnings=True,
            logIOActivities=False,
            useIOFile=False,
            ioFile="",
            useIOForPayload=False,
            emptyMsgOnFail=True,
            keepMsgProperties=True,
            delayOnStart=True,
            startDelayTime="1",
            wires=[["sdn_decoder"], ["sdn_read_response"]],
        ),
        function("sdn_decoder", "22 Registerwerte dekodieren", DECODER, 1, 650, 100, [["sdn_measurement_switch", "sdn_measurement_debug"]]),
        base(
            "sdn_measurement_switch",
            "switch",
            920,
            100,
            name="Regel- und Telemetriewerte",
            property="topic",
            propertyType="msg",
            rules=[
                {"t": "eq", "v": "gridImportW", "vt": "str"},
                {"t": "eq", "v": "loadPowerW", "vt": "str"},
                {"t": "eq", "v": "batteryNominalPowerW", "vt": "str"},
                {"t": "eq", "v": "batteryPowerW", "vt": "str"},
                {"t": "eq", "v": "batterySocPct", "vt": "str"},
                {"t": "eq", "v": "gridExportW", "vt": "str"},
                {"t": "eq", "v": "generatedPowerW", "vt": "str"},
                {"t": "eq", "v": "bhkwPowerW", "vt": "str"},
            ],
            checkall="true",
            repair=False,
            outputs=8,
            wires=[
                ["sdn_controller", "ec2996e52efec169", "sdn_telemetry"],
                ["sdn_helper_load", "sdn_telemetry", "29f029518dad11b0"],
                ["sdn_controller"],
                ["sdn_controller", "sdn_helper_battery_power", "sdn_telemetry", "bc20481da974627d"],
                ["sdn_helper_battery_soc", "sdn_telemetry", "6690b98140861571"],
                ["bb17ea81c8bc26ca", "sdn_telemetry"],
                ["sdn_telemetry"],
                ["sdn_telemetry"],
            ],
        ),
        base("sdn_measurement_debug", "debug", 890, 160, name="Alle 22 Messwerte", active=False, tosidebar=True, console=False, tostatus=False, complete="true", targetType="full", statusVal="", statusType="auto", wires=[]),
        base("sdn_read_response", "modbus-response", 650, 160, name="Modbus-Leseantwort", registerShowMax=20, wires=[]),
        base("sdn_comment_mqtt", "comment", 200, 260, name="2. EOS MQTT – retained + Offline-Sperre", info="Ohne online-Status und beide Sollwerte bleiben Laden und Entladen gesperrt.", wires=[]),
        mqtt_in("sdn_mqtt_charge", "EOS AC-Ladeanforderung", "eos_connect/control/eos_ac_charge_demand", 150, 300),
        mqtt_in("sdn_mqtt_discharge", "EOS Entladefreigabe", "eos_connect/control/eos_discharge_allowed", 140, 360),
        mqtt_in("sdn_mqtt_status", "EOS Status", "eos_connect/status", 110, 420),
        base(
            "sdn_mqtt_connection_status",
            "status",
            150,
            500,
            name="MQTT-Verbindungsstatus",
            scope=["sdn_mqtt_charge", "sdn_mqtt_discharge", "sdn_mqtt_status"],
            wires=[["sdn_mqtt_connection_guard"]],
        ),
        function(
            "sdn_mqtt_connection_guard",
            "Broker getrennt → offline",
            MQTT_CONNECTION_GUARD,
            1,
            410,
            500,
            [["sdn_mqtt_gate"]],
        ),
        function("sdn_mqtt_gate", "EOS online + beide Sollwerte?", MQTT_GATE, 2, 500, 360, [["sdn_controller"], ["sdn_controller"]]),
        base("sdn_control_debug", "debug", 760, 420, name="EOS-Freigaben", active=False, tosidebar=True, console=False, tostatus=False, complete="true", targetType="full", statusVal="", statusType="auto", wires=[]),
        base("sdn_comment_control", "comment", 1160, 300, name="3. 755-kW-Speicherregelung", info="Regelung arbeitet intern ausschließlich in Watt.", wires=[]),
        function(
            "sdn_controller",
            "Speicher-Leistungsfreigabe (alles W)",
            CONTROLLER,
            4,
            1190,
            360,
            [["sdn_write_encoder"], ["sdn_write_encoder"], ["sdn_write_encoder"], ["sdn_write_encoder"]],
        ),
        function("sdn_write_encoder", "Whitelist + FC16 kodieren", WRITE_ENCODER, 1, 1480, 360, [["sdn_flex_write"]]),
        base(
            "sdn_flex_write",
            "modbus-flex-write",
            1710,
            360,
            name="SmartDog Flex-Write",
            showStatusActivities=False,
            showErrors=True,
            showWarnings=True,
            server=MODBUS_CLIENT,
            emptyMsgOnFail=True,
            keepMsgProperties=True,
            wires=[["sdn_write_debug", "sdn_write_response"], ["sdn_write_error"]],
        ),
        base("sdn_write_debug", "debug", 1950, 300, name="Modbus-Schreibvorgang", active=False, tosidebar=True, console=False, tostatus=True, complete="true", targetType="full", statusVal="writeValue", statusType="msg", wires=[]),
        base("sdn_write_error", "debug", 1940, 440, name="Modbus-Schreibfehler", active=False, tosidebar=True, console=False, tostatus=False, complete="true", targetType="full", statusVal="", statusType="auto", wires=[]),
        base("sdn_write_response", "modbus-response", 1950, 360, name="Modbus-Schreibantwort", registerShowMax=20, wires=[]),
        base("sdn_comment_telemetry", "comment", 1170, 500, name="4. HA-Helper + native MQTT-Telemetrie", info="State nicht retained, Discovery retained, expire_after 60 s.", wires=[]),
        ha_action("sdn_helper_load", "Set Load Power (W)", "input_number.node_red_load_power", 1120, 540),
        ha_action("sdn_helper_battery_power", "Set Battery Power (W)", "input_number.node_red_battery_power", 1120, 600),
        ha_action("sdn_helper_battery_soc", "Set Battery SOC (%)", "input_number.node_red_battery_soc", 1120, 660),
        function("sdn_telemetry", "MQTT-Telemetrie (10 s) + Discovery", TELEMETRY, 2, 1150, 740, [["sdn_mqtt_state"], ["sdn_mqtt_discovery"]]),
        base("sdn_mqtt_state", "mqtt out", 1480, 720, name="MQTT Sensorzustände", topic="", qos="", retain="", respTopic="", contentType="", userProps="", correl="", expiry="", broker=MQTT_BROKER, wires=[]),
        base("sdn_mqtt_discovery", "mqtt out", 1480, 780, name="MQTT HA Discovery", topic="", qos="", retain="", respTopic="", contentType="", userProps="", expiry="", broker=MQTT_BROKER, wires=[]),
        base("sdn_comment_manual", "comment", 180, 860, name="TEST – manuelle Eingriffe mit Vorsicht", info="Freigabe-Tests respektieren die EOS-Offline-Sperre. Direkte Registertests umgehen die Regelung bewusst.", wires=[]),
        inject("sdn_manual_charge_on", "TEST Laden freigeben", 170, 920, 1, "num", "eos_connect/control/eos_ac_charge_demand"),
        inject("sdn_manual_charge_off", "TEST Laden ausschalten", 170, 960, 0, "num", "eos_connect/control/eos_ac_charge_demand"),
        inject("sdn_manual_discharge_on", "TEST Entladen freigeben", 170, 1000, True, "bool", "eos_connect/control/eos_discharge_allowed"),
        inject("sdn_manual_discharge_off", "TEST Entladen sperren", 170, 1040, False, "bool", "eos_connect/control/eos_discharge_allowed"),
        inject("sdn_manual_charge5", "DIREKT Laden 5 %", 560, 920, "", "date", "charge5"),
        inject("sdn_manual_discharge10", "DIREKT Entladen 10 %", 560, 960, "", "date", "discharge10"),
        inject("sdn_manual_reset", "DIREKT Reset 0/100", 560, 1000, "", "date", "reset"),
        function("sdn_manual_pairs", "Direkte Registerpaare", MANUAL_WRITES, 1, 810, 960, [["sdn_write_encoder"]]),
        inject("sdn_manual_active0", "DIREKT 40014 = 0", 1120, 920, 0, "num", "40014"),
        inject("sdn_manual_active1", "DIREKT 40014 = 1", 1120, 960, 1, "num", "40014"),
        inject("sdn_manual_limit_minus1", "DIREKT 40004 = -1", 1120, 1000, -1, "num", "40004"),
        inject("sdn_manual_limit0", "DIREKT 40004 = 0", 1120, 1040, 0, "num", "40004"),
        inject("sdn_manual_limit5000", "DIREKT 40004 = 5000", 1120, 1080, 5000, "num", "40004"),
        base("ec2996e52efec169", "debug", 1310, 40, name="gridImportW", active=True, tosidebar=False, console=False, tostatus=True, complete="payload", targetType="msg", statusVal="payload", statusType="auto", wires=[]),
        base("29f029518dad11b0", "debug", 1310, 100, name="loadPowerW", active=True, tosidebar=False, console=False, tostatus=True, complete="payload", targetType="msg", statusVal="payload", statusType="auto", wires=[]),
        base("bc20481da974627d", "debug", 1320, 160, name="batteryPowerW", active=True, tosidebar=False, console=False, tostatus=True, complete="payload", targetType="msg", statusVal="payload", statusType="auto", wires=[]),
        base("bb17ea81c8bc26ca", "debug", 1510, 40, name="gridExportW", active=True, tosidebar=False, console=False, tostatus=True, complete="payload", targetType="msg", statusVal="payload", statusType="auto", wires=[]),
        base("6690b98140861571", "debug", 1520, 160, name="batterySocPct", active=True, tosidebar=False, console=False, tostatus=True, complete="payload", targetType="msg", statusVal="payload", statusType="auto", wires=[]),
        {
            "id": MODBUS_CLIENT,
            "type": "modbus-client",
            "name": "ECO Data Kraftwerksregler",
            "clienttype": "tcp",
            "bufferCommands": True,
            "stateLogEnabled": False,
            "queueLogEnabled": False,
            "failureLogEnabled": True,
            "tcpHost": "192.168.6.80",
            "tcpPort": "502",
            "tcpType": "DEFAULT",
            "serialPort": "/dev/ttyUSB",
            "serialType": "RTU-BUFFERD",
            "serialBaudrate": "9600",
            "serialDatabits": "8",
            "serialStopbits": "1",
            "serialParity": "none",
            "serialConnectionDelay": "100",
            "serialAsciiResponseStartDelimiter": "0x3A",
            "unit_id": 2,
            "commandDelay": 1,
            "clientTimeout": 1000,
            "reconnectOnTimeout": True,
            "reconnectTimeout": 2000,
            "parallelUnitIdsAllowed": True,
            "showErrors": True,
            "showWarnings": True,
            "showLogs": True,
        },
        {
            "id": MQTT_BROKER,
            "type": "mqtt-broker",
            "name": "Home Assistant MQTT Broker",
            "broker": "homeassistant",
            "port": 1883,
            "clientid": "Node-RED",
            "autoConnect": True,
            "usetls": False,
            "protocolVersion": 4,
            "keepalive": 60,
            "cleansession": True,
            "autoUnsubscribe": True,
            "birthTopic": "",
            "birthQos": "0",
            "birthRetain": "false",
            "birthPayload": "",
            "birthMsg": {},
            "closeTopic": "",
            "closeQos": "0",
            "closeRetain": "false",
            "closePayload": "",
            "closeMsg": {},
            "willTopic": "",
            "willQos": "0",
            "willRetain": "false",
            "willPayload": "",
            "willMsg": {},
            "userProps": "",
            "sessionExpiry": "",
        },
        {"id": HOME_ASSISTANT, "type": "server", "name": "Home Assistant", "addon": True},
        {
            "id": "c545e0adbdfbe25f",
            "type": "global-config",
            "env": [],
            "modules": {
                "node-red-contrib-modbus": "5.60.2",
                "node-red-contrib-home-assistant-websocket": "0.80.3",
            },
        },
    ]

    # Complete manual wiring after creating the nodes so the helper stays concise.
    by_id = {node["id"]: node for node in nodes}
    for node_id in (
        "sdn_manual_charge_on",
        "sdn_manual_charge_off",
        "sdn_manual_discharge_on",
        "sdn_manual_discharge_off",
    ):
        by_id[node_id]["wires"] = [["sdn_mqtt_gate"]]
    for node_id in ("sdn_manual_charge5", "sdn_manual_discharge10", "sdn_manual_reset"):
        by_id[node_id]["wires"] = [["sdn_manual_pairs"]]
    for node_id in (
        "sdn_manual_active0",
        "sdn_manual_active1",
        "sdn_manual_limit_minus1",
        "sdn_manual_limit0",
        "sdn_manual_limit5000",
    ):
        by_id[node_id]["wires"] = [["sdn_write_encoder"]]

    # Mirror the normalized gate messages to an optional debug node as well.
    by_id["sdn_mqtt_gate"]["wires"] = [
        ["sdn_controller", "sdn_control_debug"],
        ["sdn_controller", "sdn_control_debug"],
    ]
    by_id["sdn_mqtt_gate"]["initialize"] = MQTT_GATE_INITIALIZE
    return nodes


def main():
    OUTPUT.write_text(
        json.dumps(build_flow(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
