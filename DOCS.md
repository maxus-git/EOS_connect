# EOS Connect ESA Compare

This local Home Assistant app is the passive comparison instance for the ESA
industrial installation. It listens on host port `18081`; the existing EOS Connect
instance and the existing Node-RED control remain authoritative.

Before starting the comparison, import
`deployment/node-red-energy-load-power.json` into Node-RED and connect the successful
output of the existing register-40026 function to the imported 10-second MQTT node.
Keep the original helper connection in place.

Open the EOS Connect UI, enter a new Home Assistant long-lived access token, and
import `deployment/esa-comparison-settings.json` in merge mode. Leave the inverter
type at `default` and EOS MQTT disabled. These two settings prevent this instance
from writing battery or grid setpoints.

The full measurement checks, forecast behavior, acceptance criteria, and rollback
steps are documented in `docs/industrial-load-forecast.md` in this repository.
