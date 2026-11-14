---
name: schematic-capture
description: Read before adding components and connecting nets, and before generating the schematic.
---
# Building the circuit

Parts come from KiCad's libraries; refer to them by library id ("Device:R").

1. Find the symbol: `search_symbols("LDO 3.3V SOT-23")`. Check it with `symbol_info`:
   its pins (number, name, type), units, and default footprint.
2. Choose the footprint: the symbol's default when it has one (ICs usually do);
   for passives search, e.g. `search_footprints("0805 capacitor")` ->
   "Capacitor_SMD:C_0805_2012Metric". `footprint_info` shows its pads. The pad numbers
   must cover the symbol's pin numbers; musubi refuses mismatches.
3. `add_component(symbol, value, footprint)`. Leave `ref` out to get the next free one
   (R1, R2, ...). Put the reason in `description`.
4. Connect with `connect(net, pins)`. Pins are "REF.NUMBER" or "REF.NAME"
   ("U1.VCC" joins every pin named VCC). Name nets for what they carry: GND, +3V3,
   VBUS, I2C_SDA, LED1_K. A pin on one net only: connecting it to a second net is
   refused, so disconnect first when you mean to move it.
5. Unused pins: `mark_no_connect` them, or ERC will warn.
6. Use `submit` to send many of these at once (all or none): faster, and the user
   sees one change. Check `problems` in each reply.
7. `generate_schematic` writes the .kicad_sch and runs ERC. Fix errors at the design
   level (wrong pin, missing connection), then generate again. Power inputs with no
   driving output get a PWR_FLAG automatically.

Usual mistakes: decoupling capacitors forgotten (one 100 nF per IC supply pin, plus
bulk); LED polarity (current flows A -> K); pull-ups on I2C and on open-drain resets;
regulators' input and output capacitors as the datasheet asks.
