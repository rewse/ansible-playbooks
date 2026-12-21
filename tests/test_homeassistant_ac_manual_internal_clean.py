#!/usr/bin/env python3
"""Regression tests for the AC manual internal clean prepare and recover pair."""

import pathlib
import unittest

import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
FILES = REPO_ROOT / "roles" / "homeassistant" / "files"
ROOMS = {
    "dad_s_room": "automations-dad-s-room-climates.yaml",
    "living_room": "automations-living-room-climates.yaml",
    "mom_s_room": "automations-mom-s-room-climates.yaml",
}


def action_entities(actions, action):
    entities = []
    for step in actions:
        if step.get("action") == action:
            entities.extend(step["target"]["entity_id"])
    return entities


class AcManualInternalCleanTest(unittest.TestCase):
    """The recover automation must turn back on every automation the prepare
    script turns off. The internal clean automation is the exception: the
    plan automation turns it on once the AC runs cool or dry."""

    def setUp(self):
        self.scripts = yaml.safe_load((FILES / "scripts.yaml").read_text())

    def test_recover_turns_on_what_prepare_turns_off(self):
        for room, file_name in ROOMS.items():
            with self.subTest(room=room):
                script = self.scripts[f"{room}_prepare_for_ac_manual_internal_clean"]
                turned_off = action_entities(script["sequence"], "automation.turn_off")
                automations = {
                    a["id"]: a for a in yaml.safe_load((FILES / file_name).read_text())
                }
                recover = automations[
                    f"automation.{room}_recover_from_ac_manual_internal_clean"
                ]
                turned_on = action_entities(recover["actions"], "automation.turn_on")
                internal_clean = f"automation.{room}_turn_on_ac_internal_clean"
                self.assertIn(internal_clean, turned_off)
                self.assertCountEqual(
                    turned_on,
                    [e for e in turned_off if e != internal_clean],
                )
                for entity_id in turned_off:
                    self.assertIn(entity_id, automations)


if __name__ == "__main__":
    unittest.main()
