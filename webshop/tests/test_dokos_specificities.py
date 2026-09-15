# Copyright (c) 2026, Dokos SAS and Contributors
# License: GNU General Public License v3. See license.txt
"""Regression guard for Dokos-specific (``@dokos`` / ``@lne``) customizations in webshop.

This module asserts the *behaviour* of fork customizations directly, so a future
upstream port or refactor cannot drop them again without a red test.

Coverage catalog — every identified specificity and where it is guarded.
"HERE" = a test in this module; otherwise the existing test file that exercises it,
or "inline // @dokos in <path>" for JS/Vue/HTML behaviour that has no Python test.

Website Item
- typing imports (Union, bookings BookingSettings) kept in website_item.py;
  an "unused imports" port stripped them and broke module import   -> HERE (TestDokosWebsiteItemModule)
- booking settings allow skipping the cart                          -> website_item/test_website_item.py
"""

import importlib

from frappe.tests.utils import FrappeTestCase


class TestDokosWebsiteItemModule(FrappeTestCase):
	"""@dokos: website_item.py must import cleanly with its fork typing imports (upstream PR#390 port)."""

	def test_website_item_module_imports(self):
		from webshop.webshop.doctype.website_item import website_item

		module = importlib.reload(website_item)
		# Python >= 3.14 evaluates annotations lazily: force it, as older Pythons do at import
		annotations = module.make_website_item.__annotations__
		self.assertIn("return", annotations)
