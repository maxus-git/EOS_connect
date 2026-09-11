# EOS Connect ESA Compare

This local Home Assistant app is the ESA comparison and MQTT control instance for the
industrial installation. It listens on host port `18081`. Only one EOS Connect
instance may publish under `eos_connect/#` during active control.

Import `deployment/node-red-smart-dog-neu.json` into the existing Node-RED instance.
The imported **Smart Dog NEU** tab is disabled and deliberately references the
existing **ECO Data Kraftwerksregler**, **Home Assistant MQTT Broker**, and **Home
Assistant** configuration nodes. Do not enable it while the old SmartDog tab is still
writing Modbus registers.

Open the EOS Connect UI, enter fresh Home Assistant and MQTT credentials, and import
`deployment/esa-comparison-settings.json` in merge mode. Disable MQTT in the old EOS
Connect instance first. Wait until ESA Compare has published fresh retained control
values, then disable the old Node-RED tab and enable **Smart Dog NEU** in one deploy.

The full measurement checks, safety behavior, commissioning procedure, and rollback
steps are documented in `docs/industrial-load-forecast.md`.
