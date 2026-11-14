---
name: routing
description: Read before autorouting a board or judging whether it is finished.
---
# Routing and finishing

1. Routing needs a placed board: `generate_pcb` first, and `run_drc` should show no
   errors other than unconnected items.
2. `autoroute(passes, ground_pour)` runs Freerouting. On two-layer boards pass
   `ground_pour="GND"` to pour ground on the bottom layer, which leaves the router
   fewer nets to route. If it reports `router_unavailable`, tell the user what to
   install (the Freerouting installer, or Java 25 and freerouting.jar) instead of retrying.
3. Read the DRC that follows: `unconnected` should be 0. If not, the usual causes are
   parts too close together, a board too small, or tracks too wide for the pitch of
   a fine-pitch IC. Change placement or net classes, regenerate, route again.
4. When DRC is clean, `export("gerbers")`, `export("drill")`, `export("pos")` and
   `export("bom")` write fabrication files to `outputs/`.

Autorouted boards are a draft. Say so: critical nets (switching regulators, USB, RF,
crystals) deserve the user's review or hand routing in KiCad.
