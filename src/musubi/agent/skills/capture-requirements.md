---
name: capture-requirements
description: Read at the start of a new design, to turn the user's request into goals, requirements and a parts plan.
---
# Capturing what the user wants

1. Read `outline`. If `goals` is empty, this is a new design.
2. Ask only what blocks you. Typical gaps: supply voltage and source, current,
   interfaces and connectors, board size limits, assembly (hand-solder means 0805 or
   larger, through-hole is fine), cost or part preferences. Assume sensible defaults
   for the rest and say what you assumed.
3. Record the result with `set_goals`:
   - `goals`: what the board does, one outcome each ("Regulate 9-12 V input to 5 V at 500 mA").
   - `requirements`: limits and rules ("Board no larger than 40 x 30 mm", "0805 passives").
4. Write the plan as notes (`add_note`): the functional blocks (power, MCU, I/O, ...),
   the key parts you intend to use and why. Decisions belong in notes so the next
   session (or the user) knows why a part was chosen.
5. Then build the circuit: read the `schematic-capture` skill.

Do not invent part numbers or ratings; find parts with `search_symbols` and say when a
choice needs the user's check (e.g. a regulator's dropout at their input voltage).
