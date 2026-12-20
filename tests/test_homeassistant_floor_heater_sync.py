#!/usr/bin/env python3
"""Regression tests for the floor heater operation status sync automation."""

import pathlib
import unittest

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
# Trigger id -> (switch the sync changes, state that switch must hold).
SYNC_TARGETS = {
    "living_room_off": (NORTH, "on"),
    "living_room_on": (NORTH, "off"),
    "study_off": (SOUTH, "on"),
    "study_on": (SOUTH, "off"),
}


class FloorHeaterSyncTest(unittest.TestCase):
    """The heat source sometimes reverses a zone on its own about 30 seconds
    after a command, so the sync must copy a change only onto a switch whose
    state has held for 5 minutes."""

    def setUp(self):
        automations = yaml.safe_load(
            (FILES / "automations-living-room-climates.yaml").read_text()
        )
        matches = [a for a in automations if a["id"] == AUTOMATION_ID]
        self.assertEqual(len(matches), 1)
        self.automation = matches[0]

    def branches(self):
        """Map each trigger id to its choose branch's conditions."""
        (choose,) = self.automation["actions"]
        result = {}
        for option in choose["choose"]:
            (trigger,) = [
                c for c in option["conditions"] if c["condition"] == "trigger"
            ]
            result[trigger["id"]] = option["conditions"]
        return result

    def test_every_trigger_has_a_branch(self):
        self.assertEqual(set(self.branches()), set(SYNC_TARGETS))

    def test_branch_requires_target_state_held_for_five_minutes(self):
        for trigger_id, conditions in self.branches().items():
            with self.subTest(trigger=trigger_id):
                entity, state = SYNC_TARGETS[trigger_id]
                (condition,) = [c for c in conditions if c["condition"] == "state"]
                self.assertEqual(condition["entity_id"], entity)
                self.assertEqual(condition["state"], state)
                self.assertEqual(condition["for"], {"minutes": 5})

    def test_no_other_conditions_bypass_the_hold(self):
        # Holding the target for 5 minutes already makes the 10-second
        # trigger the newer change; no top-level condition is needed.
        self.assertFalse(self.automation.get("conditions"))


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
