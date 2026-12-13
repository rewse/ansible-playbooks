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
SOUTH = "switch.living_room_floor_heater_south"
SOUTH_GROUP = "switch.living_room_floor_heater_south"
SOUTH_MEMBERS = [
    "switch.living_room_floor_heater_south_primary_operation_status",
    "switch.living_room_floor_heater_south_secondary_operation_status",
]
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


class FloorHeaterSouthGroupTest(unittest.TestCase):
    """The south floor uses two ECHONET zones; HA controls them as one group."""

    def setUp(self):
        switches = yaml.safe_load((FILES / "switches.yaml").read_text())
        matches = [s for s in switches if s.get("unique_id") == SOUTH_GROUP]
        self.assertEqual(len(matches), 1)
        self.group = matches[0]

    def test_south_group_contains_both_zones(self):
        self.assertEqual(self.group["platform"], "group")
        self.assertEqual(self.group["name"], "Floor Heater South")
        self.assertEqual(self.group["entities"], SOUTH_MEMBERS)

    def test_south_group_is_on_when_any_member_is_on(self):
        # The south floor heats while either zone is on.
        self.assertNotIn("all", self.group)

    def test_switches_file_is_included(self):
        configuration = (
            REPO_ROOT
            / "roles"
            / "homeassistant"
            / "templates"
            / "configuration.yaml.j2"
        ).read_text()
        self.assertIn("switch: !include switches.yaml", configuration)
        role_vars = yaml.safe_load(
            (REPO_ROOT / "roles" / "homeassistant" / "vars" / "main.yml").read_text()
        )
        self.assertIn("switches.yaml", role_vars["homeassistant_config_files"])


OLD_SOUTH = "switch.living_room_floor_heater_south_operation_status"


class HomeAssistantLoader(yaml.SafeLoader):
    """Load Home Assistant YAML, keeping !secret values as their names."""


def construct_secret(loader: yaml.SafeLoader, node: yaml.ScalarNode) -> str:
    """Return the name of a !secret reference."""
    return loader.construct_scalar(node)


HomeAssistantLoader.add_constructor("!secret", construct_secret)


class FloorHeaterSouthReferenceTest(unittest.TestCase):
    def test_no_file_refers_to_a_single_south_zone(self):
        for path in sorted(FILES.glob("*.yaml")):
            if path.name == "switches.yaml":
                continue
            with self.subTest(file=path.name):
                text = path.read_text()
                self.assertNotIn(OLD_SOUTH, text)
                self.assertNotIn("south_primary_operation_status", text)
                self.assertNotIn("south_secondary_operation_status", text)

    def test_alexa_exposes_south_group_with_name(self):
        alexa = yaml.load(
            (FILES / "alexa.yaml").read_text(), Loader=HomeAssistantLoader
        )
        smart_home = alexa["smart_home"]
        self.assertIn(SOUTH_GROUP, smart_home["filter"]["include_entities"])
        self.assertEqual(
            smart_home["entity_config"][SOUTH_GROUP]["name"], "リビングの床暖房"
        )


if __name__ == "__main__":
    unittest.main()
