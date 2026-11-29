#!/usr/bin/env python3
"""Regression tests for the floor heater operation status sync automation."""

import datetime
import pathlib
import types
import unittest

import jinja2
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
FILES = REPO_ROOT / "roles" / "homeassistant" / "files"
AUTOMATION_ID = "automation.living_room_sync_floor_heater_operation_status"
NORTH = "switch.living_room_floor_heater_north_operation_status"
SOUTH = "switch.living_room_floor_heater_south_operation_status"
TZ = datetime.timezone(datetime.timedelta(hours=9))


def at(seconds):
    """Return a fixed timestamp offset by seconds."""
    base = datetime.datetime(2026, 11, 30, 0, 17, 0, tzinfo=TZ)
    return base + datetime.timedelta(seconds=seconds)


class FloorHeaterSyncTest(unittest.TestCase):
    """A state trigger with "for" fires on a change that may predate a newer
    change to the other switch, so the sync must follow only the newer one."""

    def setUp(self):
        automations = yaml.safe_load(
            (FILES / "automations-living-room-climates.yaml").read_text()
        )
        matches = [a for a in automations if a["id"] == AUTOMATION_ID]
        self.assertEqual(len(matches), 1)
        self.automation = matches[0]
        self.environment = jinja2.Environment(undefined=jinja2.StrictUndefined)

    def passes(self, trigger_entity, last_changed):
        """Render the automation conditions for one trigger and states."""
        switches = {
            entity.split(".", 1)[1]: types.SimpleNamespace(last_changed=changed)
            for entity, changed in last_changed.items()
        }
        trigger = {
            "entity_id": trigger_entity,
            "to_state": types.SimpleNamespace(
                last_changed=last_changed[trigger_entity]
            ),
        }
        results = []
        for condition in self.automation["conditions"]:
            self.assertEqual(condition["condition"], "template")
            rendered = self.environment.from_string(condition["value_template"]).render(
                states=types.SimpleNamespace(switch=types.SimpleNamespace(**switches)),
                trigger=trigger,
            )
            results.append(rendered.strip() == "True")
        return all(results)

    def test_stale_north_on_does_not_undo_newer_south_off(self):
        # North turned on at 25 s, south turned off at 31 s; the north "on
        # for 10 s" trigger fires at 35 s and must not turn south back on.
        self.assertFalse(self.passes(NORTH, {NORTH: at(25), SOUTH: at(31)}))

    def test_newer_south_change_syncs_north(self):
        self.assertTrue(self.passes(SOUTH, {NORTH: at(25), SOUTH: at(31)}))

    def test_stale_south_change_does_not_sync_north(self):
        self.assertFalse(self.passes(SOUTH, {NORTH: at(31), SOUTH: at(25)}))

    def test_newer_north_change_syncs_south(self):
        self.assertTrue(self.passes(NORTH, {NORTH: at(31), SOUTH: at(25)}))


if __name__ == "__main__":
    unittest.main()
