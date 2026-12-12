#!/usr/bin/env python3
"""Regression tests for the ANA card annual spend sensor."""

import pathlib
import shutil
import subprocess
import tempfile
import unittest
import urllib.parse

import jinja2
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
ROLE = REPO_ROOT / "roles" / "homeassistant"
PACKAGE = ROLE / "files" / "ana_card.yaml"

SCHEMA = """
CREATE TABLE accounts (guid text PRIMARY KEY, name text, account_type text);
CREATE TABLE transactions (guid text PRIMARY KEY, post_date timestamp);
CREATE TABLE splits (
  guid text PRIMARY KEY, tx_guid text, account_guid text,
  value_num bigint, value_denom bigint,
  quantity_num bigint, quantity_denom bigint
);
INSERT INTO accounts VALUES
  ('card', 'card', 'CREDIT'),
  ('other_card', 'other_card', 'CREDIT'),
  ('food', 'food', 'EXPENSE'),
  ('fees', 'fees', 'EXPENSE'),
  ('interest', 'interest', 'EXPENSE'),
  ('ana_pay', 'ana_pay', 'ASSET'),
  ('prepaid', 'prepaid', 'ASSET'),
  ('bank', 'bank', 'BANK'),
  ('cash', 'cash', 'CASH'),
  ('cashback', 'cashback', 'INCOME'),
  ('points', 'points', 'STOCK');
"""

DEFAULTS = {
    "card_account": "card",
    "excluded_accounts": "fees,interest,ana_pay",
    "today": "2027-03-01",
}


def load_package():
    """Return ana_card.yaml with its !secret tags read as plain strings."""
    return yaml.safe_load(PACKAGE.read_text().replace("!secret ", ""))


def template_config():
    (config,) = load_package()["template"]
    return config


def query_step():
    return next(
        step
        for step in template_config()["actions"]
        if step.get("action") == "sql.query"
    )


def render_query(**values):
    """Render the package's SQL the way Home Assistant renders the action."""
    return jinja2.Template(query_step()["data"]["query"]).render(
        **{**DEFAULTS, **values}
    )


def entity(domain, unique_id):
    return next(e for e in template_config()[domain] if e["unique_id"] == unique_id)


class AnaCardQueryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("initdb"):
            raise unittest.SkipTest("PostgreSQL server binaries are not installed")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.data = pathlib.Path(cls.tmp.name) / "data"
        cls.socket = cls.tmp.name
        subprocess.run(
            ["initdb", "-A", "trust", "-U", "postgres", "-D", str(cls.data)],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [
                "pg_ctl",
                "-D",
                str(cls.data),
                "-w",
                "-l",
                str(cls.data / "log"),
                "-o",
                f"-k {cls.socket} -c listen_addresses=''",
                "start",
            ],
            check=True,
            capture_output=True,
        )

    @classmethod
    def tearDownClass(cls):
        subprocess.run(
            ["pg_ctl", "-D", str(cls.data), "-m", "fast", "stop"],
            check=True,
            capture_output=True,
        )
        cls.tmp.cleanup()

    def psql(self, sql):
        result = subprocess.run(
            [
                "psql",
                "-X",
                "-q",
                "-v",
                "ON_ERROR_STOP=1",
                "-At",
                "-F",
                "|",
                "-h",
                self.socket,
                "-U",
                "postgres",
                "-d",
                "postgres",
            ],
            input=sql,
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout

    def setUp(self):
        self.psql("DROP TABLE IF EXISTS accounts, transactions, splits;" + SCHEMA)
        self.tx_count = 0

    def add(self, date, *splits):
        """Add a transaction of (account, value[, quantity]) splits.

        Card charges are negative. A split without a quantity has the value as
        its quantity, as in a transaction in the account's own currency.
        """
        self.tx_count += 1
        tx = f"t{self.tx_count}"
        rows = ", ".join(
            f"('{tx}s{i}', '{tx}', '{split[0]}', {split[1]}, 1, {split[-1]}, 1)"
            for i, split in enumerate(splits)
        )
        self.psql(
            f"INSERT INTO transactions VALUES ('{tx}', '{date} 10:59:00');"
            f"INSERT INTO splits VALUES {rows};"
        )

    def purchase(self, date, account, amount, card="card"):
        self.add(date, (card, -amount), (account, amount))

    def rows(self, **values):
        return [
            dict(
                zip(
                    ["start_date", "end_date", "total", "latest_date", "card_name"],
                    line.split("|"),
                )
            )
            for line in self.psql(render_query(**values) + ";").splitlines()
        ]

    def total(self, **values):
        (row,) = self.rows(**values)
        return float(row["total"])

    def test_purchase_counted(self):
        self.purchase("2027-01-10", "food", 10000)
        (row,) = self.rows()
        self.assertEqual(float(row["total"]), 10000)
        self.assertEqual(row["latest_date"], "2027-01-10")
        self.assertEqual(row["start_date"], "2026-12-16")
        self.assertEqual(row["end_date"], "2027-12-15")
        self.assertEqual(row["card_name"], "card")

    def test_prepaid_charge_counted(self):
        self.purchase("2027-01-10", "prepaid", 3000)
        self.assertEqual(self.total(), 3000)

    def test_excluded_counterparts_not_counted(self):
        self.purchase("2027-01-10", "fees", 16500)
        self.purchase("2027-01-11", "interest", 263)
        self.purchase("2027-01-12", "ana_pay", 5000)
        self.assertEqual(self.total(), 0)

    def test_non_purchase_counterparts_not_counted(self):
        self.add("2027-01-10", ("card", 50000), ("bank", -50000))
        self.add("2027-01-11", ("card", 300), ("cashback", -300))
        self.purchase("2027-01-12", "cash", 20000)
        self.purchase("2027-01-13", "points", 1000)
        self.assertEqual(self.total(), 0)

    def test_refund_subtracted(self):
        self.purchase("2027-01-10", "food", 10000)
        self.add("2027-01-20", ("card", 4000), ("food", -4000))
        self.assertEqual(self.total(), 6000)

    def test_split_purchase_counted_once(self):
        self.add("2027-01-10", ("card", -10000), ("food", 6000), ("prepaid", 4000))
        self.assertEqual(self.total(), 10000)

    def test_mixed_payment_counts_only_card_amount(self):
        self.add("2027-01-10", ("card", -8000), ("points", -2000), ("food", 10000))
        self.assertEqual(self.total(), 8000)

    def test_mixed_payment_refund_subtracts_only_card_amount(self):
        self.add("2027-01-10", ("card", -8000), ("points", -2000), ("food", 10000))
        self.add("2027-01-20", ("card", 8000), ("points", 2000), ("food", -10000))
        self.assertEqual(self.total(), 0)

    def test_foreign_currency_purchase_counts_the_card_yen_amount(self):
        # A purchase recorded in USD: values are dollars, and the card split's
        # quantity is the yen it billed.
        self.add("2027-01-10", ("card", -100, -15000), ("food", 100, 100))
        self.assertEqual(self.total(), 15000)

    def test_foreign_currency_refund_subtracts_the_card_yen_amount(self):
        self.add("2027-01-10", ("card", -100, -15000), ("food", 100, 100))
        self.add("2027-01-20", ("card", 40, 6000), ("food", -40, -40))
        self.assertEqual(self.total(), 9000)

    def test_foreign_currency_conversion_is_exact(self):
        # 10 / 3 has no exact decimal; the yen amount must still come out whole.
        self.add("2027-01-10", ("card", -3, -10), ("food", 3, 3))
        (row,) = self.rows()
        self.assertEqual(row["total"].rstrip("0").rstrip("."), "10")

    def test_other_card_not_counted(self):
        self.purchase("2027-01-10", "food", 9999, card="other_card")
        self.assertEqual(self.total(), 0)

    def test_period_boundaries(self):
        self.purchase("2026-12-15", "food", 1000)
        self.purchase("2027-12-16", "food", 1000)
        self.purchase("2026-12-16", "food", 100)
        self.purchase("2027-12-15", "food", 100)
        self.assertEqual(self.total(today="2027-12-15"), 200)

    def test_next_period_starts_on_december_16(self):
        self.purchase("2027-12-15", "food", 1000)
        (row,) = self.rows(today="2027-12-16")
        self.assertEqual(row["start_date"], "2027-12-16")
        self.assertEqual(float(row["total"]), 0)

    def test_no_transactions_returns_zero(self):
        (row,) = self.rows()
        self.assertEqual(float(row["total"]), 0)
        self.assertEqual(row["latest_date"], "")

    def test_current_period_before_december_16(self):
        self.purchase("2025-12-15", "food", 5000)
        self.purchase("2026-12-01", "food", 1000)
        (row,) = self.rows(today="2026-12-12")
        self.assertEqual(row["start_date"], "2025-12-16")
        self.assertEqual(row["end_date"], "2026-12-15")
        self.assertEqual(float(row["total"]), 1000)


class AnaCardPackageTest(unittest.TestCase):
    def test_refreshes_daily_and_at_start(self):
        triggers = template_config()["triggers"]
        self.assertEqual(len(triggers), 2)
        (daily,) = [t for t in triggers if t["trigger"] == "time"]
        self.assertRegex(daily["at"], r"^[0-9]{2}:[0-9]{2}:[0-9]{2}$")
        (start,) = [t for t in triggers if t["trigger"] == "homeassistant"]
        self.assertEqual(start["event"], "start")

    def test_package_loads_the_sql_integration(self):
        # sql.query is registered only when the SQL integration is set up, and
        # an empty sql: list sets it up without defining polled sensors.
        self.assertEqual(load_package()["sql"], [])

    def test_query_reads_gnucash_not_the_recorder(self):
        self.assertEqual(query_step()["data"]["db_url"], "gnucash_db_url")
        self.assertEqual(query_step()["response_variable"], "spend")

    def test_entities_unavailable_without_a_period(self):
        for domain, unique_id in (
            ("sensor", "sensor.ana_card_annual_spend"),
            ("binary_sensor", "binary_sensor.ana_card_annual_spend_near_goal"),
        ):
            with self.subTest(entity=unique_id):
                availability = jinja2.Template(
                    entity(domain, unique_id)["availability"]
                )
                self.assertEqual(availability.render(spend={"result": []}), "False")
                self.assertEqual(
                    availability.render(spend={"result": [{"total": 0.0}]}), "True"
                )

    def test_templates_render_without_a_period(self):
        strict = jinja2.Environment(undefined=jinja2.StrictUndefined)
        sensor = entity("sensor", "sensor.ana_card_annual_spend")
        near_goal = entity(
            "binary_sensor", "binary_sensor.ana_card_annual_spend_near_goal"
        )
        templates = [
            sensor["state"],
            near_goal["state"],
            *sensor["attributes"].values(),
        ]
        for source in templates:
            with self.subTest(template=source):
                strict.from_string(source).render(spend={"result": []})

    def test_sensor_state_is_total(self):
        state = jinja2.Template(
            entity("sensor", "sensor.ana_card_annual_spend")["state"]
        )
        self.assertEqual(state.render(spend={"result": [{"total": 1234.0}]}), "1234.0")

    def test_near_goal_turns_on_at_2_9_million(self):
        state = jinja2.Template(
            entity("binary_sensor", "binary_sensor.ana_card_annual_spend_near_goal")[
                "state"
            ]
        )
        self.assertEqual(
            state.render(spend={"result": [{"total": 2899999.0}]}), "False"
        )
        self.assertEqual(state.render(spend={"result": [{"total": 2900000.0}]}), "True")


class AnaCardWiringTest(unittest.TestCase):
    def test_package_is_loaded(self):
        configuration = (ROLE / "templates" / "configuration.yaml.j2").read_text()
        config = yaml.safe_load(
            configuration.replace("!include_dir_merge_named ", "")
            .replace("!include_dir_merge_list ", "")
            .replace("!include ", "")
            .replace("!secret ", "")
            .replace("{{ ansible_managed | comment }}", "")
        )
        self.assertEqual(
            config["homeassistant"]["packages"], {"ana_card": "ana_card.yaml"}
        )

    def test_package_is_copied(self):
        files = yaml.safe_load((ROLE / "vars" / "main.yml").read_text())[
            "homeassistant_config_files"
        ]
        self.assertIn("ana_card.yaml", files)
        self.assertEqual(files, sorted(files))

    def test_secrets_define_every_key_the_package_reads(self):
        secrets = (ROLE / "templates" / "secrets.yaml.j2").read_text()
        keys = {line.split(":", 1)[0] for line in secrets.splitlines() if ":" in line}
        package = PACKAGE.read_text()
        for key in (
            "gnucash_ana_card_account",
            "gnucash_ana_card_excluded_accounts",
            "gnucash_db_url",
        ):
            with self.subTest(key=key):
                self.assertIn(f"!secret {key}", package)
                self.assertIn(key, keys)

    def test_db_url_survives_special_characters_in_the_password(self):
        password = "a/b@c:d'e%f#g?h&i j"
        env = jinja2.Environment(variable_start_string="[%", variable_end_string="%]")
        line = next(
            line
            for line in (ROLE / "templates" / "secrets.yaml.j2")
            .read_text()
            .splitlines()
            if line.startswith("gnucash_db_url:")
        )
        rendered = env.from_string(line).render(
            homeassistant_gnucash={
                "password": password,
                "tls_host": "db.example.com",
                "username": "reader",
            },
        )
        url = urllib.parse.urlsplit(yaml.safe_load(rendered)["gnucash_db_url"])
        self.assertEqual(urllib.parse.unquote(url.password), password)
        self.assertEqual(url.hostname, "db.example.com")
        self.assertEqual(url.path, "/gnucash")
        self.assertEqual(
            urllib.parse.parse_qs(url.query),
            {
                "sslmode": ["verify-full"],
                "sslrootcert": ["/config/rds-global-bundle.pem"],
            },
        )

    def test_account_guids_are_plain_hex(self):
        # The GUIDs are pasted into the SQL, so anything but hex would be
        # injected into the query.
        gnucash = yaml.safe_load((ROLE / "vars" / "main.yml").read_text())[
            "homeassistant_gnucash"
        ]
        for guid in [gnucash["ana_card_account"], *gnucash["excluded_accounts"]]:
            with self.subTest(guid=guid):
                self.assertRegex(guid, r"^[0-9a-f]{32}$")


class AnaCardNotificationTest(unittest.TestCase):
    def automation(self):
        automations = yaml.safe_load(
            (ROLE / "files" / "automations-info.yaml").read_text()
        )
        (automation,) = [
            a for a in automations if a["id"] == "automation.info_ana_card_annual_spend"
        ]
        return automation

    def test_notifies_once_on_crossing(self):
        # Only off to on: a restored state or a recovery from unavailable must
        # not notify again.
        (trigger,) = self.automation()["triggers"]
        self.assertEqual(trigger["trigger"], "state")
        self.assertEqual(
            trigger["entity_id"], "binary_sensor.ana_card_annual_spend_near_goal"
        )
        self.assertEqual(trigger["from"], "off")
        self.assertEqual(trigger["to"], "on")

    def test_message_tells_the_total_and_its_date(self):
        (notify,) = [
            step
            for step in self.automation()["actions"]
            if step.get("action") == "notify.tats_devices"
        ]
        states = {"sensor.ana_card_annual_spend": "2912345.0"}
        attributes = {("sensor.ana_card_annual_spend", "Latest Date"): "2027-09-30"}
        message = (
            jinja2.Environment(undefined=jinja2.StrictUndefined)
            .from_string(notify["data"]["message"])
            .render(
                states=lambda entity_id: states[entity_id],
                state_attr=lambda entity_id, name: attributes[(entity_id, name)],
            )
        )
        self.assertIn("2,912,345", message)
        self.assertIn("2027-09-30", message)
        self.assertEqual(notify["data"]["data"]["url"], "/lovelace/others")


if __name__ == "__main__":
    unittest.main()
