# Copyright (c) 2026, Dokos SAS and Contributors
# License: GNU General Public License v3. See license.txt
"""Regression guard for Dokos-specific (``@dokos`` / ``@lne``) customizations in webshop.

This module asserts the *behaviour* of fork customizations directly, so a future
upstream port or refactor cannot drop them again without a red test.

Coverage catalog — every identified specificity and where it is guarded.
"HERE" = a test in this module; otherwise the existing test file that exercises it,
or "inline // @dokos in <path>" for JS/Vue/HTML behaviour that has no Python test.

Hooks
- Sales Order overridden by WebshopSalesOrder                  -> HERE (TestDokosHooks)
- no upstream Payment Request override (payments owns it)      -> HERE (TestDokosHooks)
- authorized_modes_of_payment hook                             -> HERE (TestDokosHooks)
- payment_reference_doctypes hook (Venue Registration Form)    -> HERE (TestDokosHooks)

Shopping cart (webshop/webshop/shopping_cart/cart.py)
- system_permissions() elevates to Administrator and restores  -> HERE (TestDokosCart)
  (supersedes the fork's earlier ignore_account_permission() flag manager, 3822853ce8)
- every erpnext-facing cart write runs inside system_permissions() -> HERE (TestDokosCartPort)
- `Literal` / `quote` imports the fork's annotations need      -> HERE (TestDokosCartPort)
- apply_cart_settings rejects a disabled cart                  -> HERE (TestDokosCartPort)
- apply_cart_settings applies the tax template before totals   -> HERE (TestDokosCartPort)
- place_order converts a submission error into a support reference -> HERE (TestDokosCartPort)
- update_cart_address builds the render context only when rendering -> HERE (TestDokosCartPort)
- multi-customer party resolution (_handle_multi_customer)     -> HERE (TestDokosCart)
- shipping rules delegated to ERPNext get_ecommerce_shipping_rules -> HERE (TestDokosCart)
- validate_shipping_rule / get_estimates_for_shipping          -> HERE (TestDokosCart)
- custom address form fields (get_custom_address_fields)       -> HERE (TestDokosCart)
- website item index check by column (Dodock postgres)         -> webshop/webshop/doctype/website_item/test_website_item.py
- cart / order / wishlist front-end behaviour                  -> inline // @dokos in webshop/public/js, webshop/templates/pages
"""

import ast
import inspect
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from webshop.webshop.shopping_cart import cart


def _cart_func(name):
	"""Return the AST of ``cart.<name>``, for guards about statement ordering/nesting."""
	tree = ast.parse(inspect.getsource(cart))
	for node in ast.walk(tree):
		if isinstance(node, ast.FunctionDef) and node.name == name:
			return node
	raise AssertionError(f"{name}() no longer exists in cart.py")


def _unparse(nodes):
	return "\n".join(ast.unparse(node) for node in nodes)


class TestDokosHooks(FrappeTestCase):
	"""@dokos: webshop hooks wiring the fork's sales order and payment integration."""

	def test_sales_order_override(self):
		self.assertIn(
			"webshop.controllers.sales_order.WebshopSalesOrder",
			frappe.get_hooks("override_doctype_class", app_name="webshop").get("Sales Order", []),
		)

	def test_no_payment_request_override(self):
		self.assertNotIn("Payment Request", frappe.get_hooks("override_doctype_class", app_name="webshop"))

	def test_payment_hooks(self):
		self.assertTrue(frappe.get_hooks("authorized_modes_of_payment", app_name="webshop"))
		self.assertIn(
			"Venue Registration Form",
			frappe.get_hooks("payment_reference_doctypes", app_name="webshop"),
		)


class TestDokosCart(FrappeTestCase):
	"""@dokos: shopping cart helpers the fork adds on top of upstream webshop."""

	def test_system_permissions_elevates_and_restores(self):
		previous = frappe.session.user
		with cart.system_permissions():
			self.assertEqual(frappe.session.user, "Administrator")
		self.assertEqual(frappe.session.user, previous)

	def test_system_permissions_restores_after_an_error(self):
		previous = frappe.session.user
		with self.assertRaises(ValueError), cart.system_permissions():
			raise ValueError("boom")
		self.assertEqual(frappe.session.user, previous)

	def test_fork_helpers_exist(self):
		for name in (
			"_handle_multi_customer",
			"validate_shipping_rule",
			"get_estimates_for_shipping",
			"rerender_cart",
		):
			self.assertTrue(callable(getattr(cart, name, None)), name)

	def test_custom_address_fields_empty_without_form(self):
		self.assertEqual(cart.get_custom_address_fields(SimpleNamespace(custom_address_form=None)), [])

	def test_shipping_rules_delegate_to_erpnext(self):
		sentinel = object()
		with patch(
			"erpnext.accounts.doctype.shipping_rule.shipping_rule.get_ecommerce_shipping_rules",
			return_value=sentinel,
		):
			self.assertIs(cart.get_shipping_rules(SimpleNamespace()), sentinel)


class TestDokosCartPort(FrappeTestCase):
	"""@dokos: fork behaviour an upstream cart port has already dropped once.

	The port of frappe/webshop@80588995 (MR !448) replaced the fork's flag-based
	permission workarounds with ``system_permissions()`` — a fair trade — but its conflict
	resolution also reverted the fork's ``Literal``/``quote`` imports (aa37568fc3), dropped
	the disabled-cart guard and the order-submission error handling (4bfd0470e9), and
	adopted upstream's tax ordering and unconditional context rebuild.
	"""

	CART_WRITES = (
		"place_order",
		"request_for_quotation",
		"update_cart",
		"update_cart_address",
		"update_party",
		"apply_cart_settings",
		"apply_shipping_rule",
		"apply_coupon_code",
		"remove_coupon_code",
	)

	def test_typing_and_url_helpers_stay_imported(self):
		# Removing either turns the fork's own annotations / redirect URL into a NameError.
		for name in ("Literal", "quote"):
			self.assertTrue(hasattr(cart, name), f"cart.py must keep importing {name}")

	def test_cart_writes_run_with_system_permissions(self):
		for name in self.CART_WRITES:
			self.assertIn(
				"with system_permissions():",
				ast.unparse(_cart_func(name)),
				f"{name}() must run its erpnext-facing writes with system permissions",
			)

	def test_disabled_cart_is_rejected(self):
		# party/quotation are passed so the check is reached without a live cart session.
		with patch.object(cart, "get_shopping_cart_settings", return_value=frappe._dict(enabled=0)):
			self.assertRaises(
				frappe.ValidationError,
				cart.apply_cart_settings,
				party=frappe._dict(doctype="Customer", name="_Test Customer"),
				quotation=frappe._dict(),
			)

	def test_tax_template_is_applied_before_totals(self):
		body = ast.dump(_cart_func("apply_cart_settings"))
		self.assertLess(
			body.index("set_taxes"),
			body.index("calculate_taxes_and_totals"),
			"set_taxes() must run before calculate_taxes_and_totals(), or totals go out stale",
		)

	def test_order_submission_errors_become_a_support_reference(self):
		wrapped = [
			node
			for node in ast.walk(_cart_func("place_order"))
			if isinstance(node, ast.Try) and "sales_order.insert()" in _unparse(node.body)
		]
		self.assertTrue(wrapped, "sales_order.insert()/submit() must be wrapped in try/except")

		handlers = _unparse(wrapped[0].handlers)
		for expected in ("frappe.db.rollback()", "sales_order.log_error()", "frappe.throw"):
			self.assertIn(expected, handlers, f"the shopper-facing handler must call {expected}")

	def test_cart_context_is_built_only_when_rendering(self):
		node = _cart_func("update_cart_address")
		self.assertEqual(
			ast.unparse(node).count("get_cart_quotation(quotation)"),
			1,
			"update_cart_address() must not rebuild the cart context twice",
		)

		guarded = [
			branch
			for branch in ast.walk(node)
			if isinstance(branch, ast.If) and "no_render" in ast.unparse(branch.test)
		]
		self.assertTrue(guarded, "update_cart_address() must keep its no_render guard")
		self.assertIn("get_cart_quotation(quotation)", _unparse(guarded[0].body))
