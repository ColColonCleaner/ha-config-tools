"""The converter: it makes a UI helper from a Home Assistant YAML entity.

A YAML entity is a sensor or another entity that a configuration YAML file
defines, so the UI cannot edit it. The converter plans the helper that takes its
place, checks the plan against the helper's form, and makes the helper with the same
entity ID and the same settings. It never writes a YAML file, never reloads and never
restarts.

The modules mapping, loader, plan and storage import nothing from Home Assistant. The
module engine holds the steps, and it reaches Home Assistant only through an object
that the module api provides.
"""
