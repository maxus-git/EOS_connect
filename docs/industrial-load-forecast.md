# ESA industrial load forecast and SmartDog MQTT control

This variant makes EOS Connect ESA Compare the source of the SmartDog charge and
discharge permissions. Node-RED remains the only component writing the SmartDog
Modbus registers. Do not run the old and new Node-RED tabs concurrently, and do not
allow another EOS Connect instance to publish under `eos_connect/#`.

## Import the new Node-RED flow

Import `deployment/node-red-smart-dog-neu.json` into the existing Node-RED instance.
The **Smart Dog NEU** tab is disabled by default and references these existing
configuration nodes from the supplied backup:

- **ECO Data Kraftwerksregler** (`192.168.6.80:502`, unit ID 2)
- **Home Assistant MQTT Broker**
- **Home Assistant**

The import contains no broker password, Home Assistant token, SmartDog API key, or
other credential. If the configuration-node IDs differ in the target instance,
select the corresponding existing connection in each affected node before enabling
the tab.

The flow replaces 21 simultaneous Modbus Getter nodes with one Flex Sequencer. It
polls nine contiguous register ranges every two seconds and decodes the same 21
values. A short or malformed block is rejected as a whole. If the device rejects a
combined range, split only that range at the existing field boundary in the
sequencer; do not add independent Getter nodes.

All battery power values are converted from kW to W immediately after decoding. This
also changes `input_number.node_red_battery_power` to W. Configure that helper for at
least the expected negative and positive battery power range (for this installation,
at least `-340000` to `340000`). Keep `input_number.node_red_load_power` large enough
for industrial peaks (at least `1000000`).

All writes pass through one whitelist encoder and one Modbus Flex Write node. Only
registers 40004, 40014, 41046, 41048, 41050, and 41052 are accepted. The manual direct
write nodes at the bottom of the tab bypass the energy controller intentionally and
must only be used during supervised commissioning.

## MQTT control and fail-safe behavior

The flow subscribes at QoS 1 to exactly:

- `eos_connect/control/eos_ac_charge_demand`
- `eos_connect/control/eos_discharge_allowed`
- `eos_connect/status`

An AC demand greater than zero enables the charge controller; zero, a negative value,
or an invalid value disables it. `True` enables discharge; `False` or an invalid value
blocks discharge. On flow start, before both retained control values and an `online`
status have arrived, charging and discharging are blocked. An `offline` or invalid
status immediately writes the safe state:

- 41046 = 0 and 41048 = 0 (discharge blocked)
- 41050 = 0 and 41052 = 100 (charge controller off)

The flow also observes the connection state of all three MQTT input nodes. A broker
disconnect is treated as `offline`; reconnecting to the broker alone never enables a
permission, because a fresh retained EOS `online` state and both valid setpoints are
still required.

EOS Connect retains all three safety-relevant states. It republishes initialized
retained values after every broker connection, publishes `online` after a successful
connection, and publishes `offline` before a graceful shutdown. This restores the
current state after Node-RED, Home Assistant/MQTT broker, or EOS Connect restarts.

The existing 755 kW grid-import controller still uses a five-second minimum send
interval, a five-kilowatt hysteresis, a ten-kilowatt setpoint tolerance, and immediate
safety reduction above the grid limit. Its measurements and calculations now use W
throughout.

## Home Assistant telemetry

The successful Modbus values update the existing helpers and also publish native MQTT
sensor states every ten seconds:

| Entity | State topic | Unit |
| --- | --- | --- |
| `sensor.energy_load_power` | `esa_energy/load_power/state` | W |
| `sensor.energy_battery_soc` | `esa_energy/battery_soc/state` | % |
| `sensor.energy_battery_power` | `esa_energy/battery_power/state` | W |

Discovery messages are retained. Measurement states are deliberately not retained,
and Home Assistant marks them unavailable after 60 seconds without an update. Add the
sensors to the existing recorder configuration if history is required:

```yaml
recorder:
  include:
    entities:
      - sensor.energy_load_power
      - sensor.energy_battery_soc
      - sensor.energy_battery_power
```

If `recorder:` already exists, merge only the entity entries; do not create a second
top-level section. Verify that 100, 400, and 700 kW load arrive as 100000, 400000, and
700000 W. A genuine stopped load remains `0`; a Modbus failure makes the sensor
unavailable within 60 seconds.

Register 40026 is treated as plant consumption, not battery power. Before production
use, compare it during charging and discharging with `grid import - grid export + PV +
battery discharge - battery charge`. Correct an ambiguous SmartDog/ASKI mapping at the
source rather than compensating for its sign in EOS Connect.

## Configure ESA Compare and cut over

Install or update the local add-on, open `http://HOME_ASSISTANT:18081`, enter a fresh
Home Assistant long-lived access token and MQTT credentials, then import
`deployment/esa-comparison-settings.json` in merge mode. The profile uses Home
Assistant at `http://homeassistant:8123`, MQTT at `homeassistant:1883`, the MQTT SOC
sensor, the display-only inverter, 15-minute optimizer slots, and a three-minute
refresh. The MQTT password remains local and is intentionally absent from the file.

Perform the cutover in this order:

1. Keep **Smart Dog NEU** disabled and the existing SmartDog flow active.
2. Disable MQTT in the old EOS Connect instance so only ESA Compare owns
   `eos_connect/#`.
3. Enable MQTT in ESA Compare and wait for a completed optimization run.
4. Verify retained `status=online`, AC charge demand, and discharge permission with an
   MQTT client or the Node-RED sidebar.
5. In one Node-RED deploy, disable **SmartDog ECO data** and enable **Smart Dog NEU**.
6. Confirm readback: charge-off gives 41050=0 and 41052=100; discharge-off gives
   41048=0. Then test positive demand and allowed discharge under supervision.

The load forecast retains its existing behavior: a five-minute recent mean blends
into the 24-hour background mean from one to six hours ahead, after which the
background mean is used. Missing, negative, unavailable, unknown, NaN, and nonnumeric
spans contribute no duration; measured zero is valid. A 400 kW fallback is used when
neither mean has valid history.

## Rollback

In one Node-RED deploy, disable **Smart Dog NEU** and re-enable the old SmartDog tab.
Then disable MQTT in ESA Compare and, if required, re-enable it in the previous EOS
Connect instance. Confirm the old controller's safe register state before leaving the
installation. Do not delete the old flow until the new controller has passed the
restart, offline, telemetry, and Modbus readback tests.
