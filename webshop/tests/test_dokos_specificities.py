# Copyright (c) 2026, Dokos SAS and Contributors
# License: GNU General Public License v3. See license.txt
"""Regression guard for Dokos-specific (``@dokos`` / ``@lne``) customizations in webshop.

This module asserts the *behaviour* of fork customizations directly, so a future
upstream port or refactor cannot drop them again without a red test.

Coverage catalog — every identified specificity and where it is guarded.
"HERE" = a test in this module; otherwise the existing test file that exercises it,
or "inline // @dokos in <path>" for JS/Vue/HTML behaviour that has no Python test.

Database portability
- Indexes are checked by column (``frappe.db.get_column_index``), never by name:
  Dodock's postgres backend qualifies index names with the table
  (``<table>_<field>_index``), so a bare ``has_index(table, "route_index")``
  only matches on MariaDB (ft-pr-370)                      -> HERE (TestDokosIndexChecksByColumn)

Webshop Settings
- Territory-based tax master / shipping rule lookups were removed: carts use
  Tax Rule (``use_for_shopping_cart``) and ``cart.get_shipping_rules``. Upstream's
  ``get_tax_master`` / ``get_shipping_rules`` call ``get_name_from_territory``,
  which no longer exists, and were resurrected by a conflict resolution
  (ft-commit-5da8bd0ea38213)                               -> HERE (TestDokosWebshopSettingsNoTerritoryLookups)

Type annotations
- Dokos annotations evaluated at import time (``make_website_item`` return type,
  ``convert_to_website_item_in_item_card_group_template`` helpers) must not rely on
  ``typing`` names that upstream "drop unused imports" ports remove
  (ft-commit-57fe06881731ea)                               -> HERE (TestDokosModulesImport)
"""

import ast
import importlib
import inspect
from pathlib import Path

import frappe
from frappe.tests.utils import FrappeTestCase

WEBSHOP_ROOT = Path(frappe.get_app_path("webshop"))


class TestDokosIndexChecksByColumn(FrappeTestCase):
	"""@dokos: webshop index checks must be db-agnostic (Dodock names postgres indexes per table)."""

	def test_website_item_indexes_exist_by_column(self):
		from webshop.webshop.doctype.website_item.website_item import on_doctype_update

		on_doctype_update()
		missing = [
			column
			for column in ("route", "item_group", "brand")
			if not frappe.db.get_column_index("tabWebsite Item", column)
		]
		self.assertFalse(missing, f"Expected db index on these columns: {', '.join(missing)}")

	def test_no_index_lookup_by_name(self):
		this_file = Path(__file__).resolve()
		offenders = []
		for path in WEBSHOP_ROOT.rglob("*.py"):
			if path.resolve() == this_file:
				continue
			tree = ast.parse(path.read_text(), filename=str(path))
			offenders.extend(
				f"{path.relative_to(WEBSHOP_ROOT)}:{node.lineno}"
				for node in ast.walk(tree)
				if isinstance(node, ast.Call)
				and isinstance(node.func, ast.Attribute)
				and node.func.attr == "has_index"
			)
		self.assertFalse(
			offenders,
			"db.has_index() matches a default index name, which differs on Dodock postgres "
			f"(table-qualified); use frappe.db.get_column_index() instead: {offenders}",
		)


class TestDokosWebshopSettingsNoTerritoryLookups(FrappeTestCase):
	"""@dokos: Webshop Settings has no territory-based tax/shipping lookup (fields and helper removed)."""

	def test_no_upstream_territory_methods(self):
		from webshop.webshop.doctype.webshop_settings.webshop_settings import WebshopSettings

		resurrected = [
			method
			for method in ("get_tax_master", "get_shipping_rules", "get_name_from_territory")
			if hasattr(WebshopSettings, method)
		]
		self.assertFalse(
			resurrected,
			"Dokos resolves cart taxes via Tax Rule and shipping rules via cart.get_shipping_rules; "
			f"these upstream territory lookups reference removed fields: {resurrected}",
		)


class TestDokosModulesImport(FrappeTestCase):
	"""@dokos: modules whose annotations diverge from upstream must still import (no dangling typing names)."""

	def test_modules_import(self):
		modules = ["webshop.webshop.doctype.website_item.website_item"] + [
			f"webshop.patches.{path.stem}"
			for path in (WEBSHOP_ROOT / "patches").glob("*.py")
			if path.stem != "__init__"
		]
		failures = []
		for module in modules:
			try:
				# Python < 3.14 evaluates annotations at import; 3.14 defers them (PEP 649),
				# so read them explicitly to surface dangling names on every version.
				for obj in vars(importlib.import_module(module)).values():
					if inspect.isfunction(obj) and obj.__module__ == module:
						inspect.get_annotations(obj)
			except NameError as e:
				failures.append(f"{module}: {e}")
		self.assertFalse(failures, f"Modules have unresolvable annotations: {failures}")
