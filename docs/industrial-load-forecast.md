# ESA industrial load forecast and passive comparison add-on

This variant keeps the existing Node-RED Modbus control in charge. EOS Connect uses
the display-only `default` inverter interface and MQTT control is disabled in the
comparison profile, so optimizer results cannot write battery or grid setpoints.

## Load measurement in Home Assistant

Import `deployment/node-red-energy-load-power.json` into the existing **SmartDog ECO
data** tab. Connect the output of the existing `S32` function behind **Gesamtverbrauch
/ W (40026)** to **Energy Load Power MQTT (10 s)**. Keep the existing connection to
`input_number.node_red_load_power`.

The imported function accepts finite values greater than or equal to zero only. It is
fed solely by successful Modbus getter output, publishes at most every ten seconds,
and Home Assistant marks the entity unavailable after 60 seconds without a state.
MQTT discovery creates `sensor.energy_load_power` with unit W, device class `power`,
and state class `measurement`. The discovery message is retained; measurement states
are deliberately not retained.

If the legacy helper remains in use elsewhere, set its maximum to at least 1,000,000 W.
It is no longer the EOS load source because helper clamping and stale values would hide
real industrial peaks or a Modbus failure.

Add the sensor to the existing Home Assistant recorder configuration and restart Home
Assistant:

```yaml
recorder:
  include:
    entities:
      - sensor.energy_load_power
```

If `recorder:` already exists, merge only the entity entry; do not create a second
top-level section. Verify in Developer Tools that 100, 400, and 700 kW arrive as
100000, 400000, and 700000 W. A genuine stopped load must remain `0`; disconnecting
Modbus must make the sensor unavailable within 60 seconds.

Register 40026 is treated as plant consumption, not battery power. Before production
use, compare it while charging and discharging with the power balance
`grid import - grid export + PV + battery discharge - battery charge`. If 40026 follows
battery charging instead of that balance, correct the SmartDog/ASKI mapping before
enabling the forecast; do not compensate an ambiguous sign inside EOS Connect.

## Install the local comparison add-on

The repository root is a Home Assistant local add-on. On the Home Assistant host,
clone this branch into `/addons/eos_connect_esa_compare`, refresh the local add-on
store, and install **EOS Connect ESA Compare**. It is marked experimental, boots only
when started manually, and exposes container port 8081 as host port 18081. The existing
EOS Connect instance can therefore remain on 8081.

Open `http://HOME_ASSISTANT:18081`, complete the setup wizard, then import
`deployment/esa-comparison-settings.json` in merge mode. Enter a fresh Home Assistant
long-lived access token in the UI; credentials are intentionally absent from the file.
The profile selects:

- 15-minute optimizer slots and a three-minute refresh
- `recent_blend` with 5-minute and 24-hour time-weighted means
- a clearly logged 400 kW fallback when neither mean has valid history
- 340 kW fixed battery charge/discharge power
- a separate 755 kW grid-import ceiling
- the display-only inverter and disabled EOS MQTT output

For the first hour the 5-minute mean is held. From one to six hours ahead it blends
linearly into the 24-hour mean; from six hours onward the background mean is held.
Missing, negative, unavailable, unknown, NaN, and non-numeric spans contribute no
duration. A measured zero is valid. Both means come from one recorder history request.

## Acceptance and rollback

Run in comparison mode until request JSON, result JSON, dashboard energy, and the
existing Node-RED measurements agree. Confirm that the first in-progress 15-minute
slot is reduced once only on repeated three-minute runs. Test fixed and dynamic battery
limits separately before changing `battery.charging_curve_enabled`.

Rollback is intentionally simple: stop or uninstall **EOS Connect ESA Compare**, remove
or disable the three imported Node-RED nodes, and keep the original Node-RED controller
and EOS Connect add-on running. The original add-on database and the original
`eos_connect_backup_2026-09-10.json` are not modified by this comparison setup.
