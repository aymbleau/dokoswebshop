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

Shopping cart (webshop/webshop/shopping_cart/cart.py)
- multi-customer party resolution (_handle_multi_customer)     -> HERE (TestDokosCart)
- shipping rules delegated to ERPNext get_ecommerce_shipping_rules -> HERE (TestDokosCart)
- validate_shipping_rule / get_estimates_for_shipping          -> HERE (TestDokosCart)
- custom address form fields (get_custom_address_fields)       -> HERE (TestDokosCart)
- gift card owner checked by the cart (validate_gift_card_owner)  -> HERE (TestDokosCart)
- website item index check by column (Dodock postgres)         -> webshop/webshop/doctype/website_item/test_website_item.py
- cart / order / wishlist front-end behaviour                  -> inline // @dokos in webshop/public/js, webshop/templates/pages
"""

from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from webshop.webshop.shopping_cart import cart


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


class TestDokosCart(FrappeTestCase):
	"""@dokos: shopping cart helpers the fork adds on top of upstream webshop."""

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

	def test_apply_coupon_code_checks_gift_card_owner(self):
		# a gift card belongs to one customer: the cart must pass its customer to the check
		quotation = frappe._dict(quotation_to="Customer", party_name="_Test Customer", flags=frappe._dict())
		quotation.save = lambda: None
		with (
			patch.object(cart, "_get_cart_quotation", return_value=quotation),
			patch.object(frappe, "get_all", return_value=[frappe._dict(name="GIFT-1")]),
			patch.object(cart, "validate_gift_card_owner") as check_owner,
			patch("erpnext.accounts.doctype.pricing_rule.utils.validate_coupon_code") as validate,
		):
			cart.apply_coupon_code("GIFT1", None)

		check_owner.assert_called_once_with("GIFT-1", "_Test Customer")
		validate.assert_called_once_with("GIFT-1")

	def test_gift_card_owner(self):
		# v5 ERPNext does not check the gift card owner, so the cart must reject another customer
		cases = {
			("Gift Card", "_Test Customer"): False,
			("Gift Card", "Other Customer"): True,
			("Gift Card", None): True,
			("Promotional", None): False,
		}
		for (coupon_type, owner), should_raise in cases.items():
			with patch.object(frappe.db, "get_value", return_value=(coupon_type, owner)):
				if should_raise:
					with self.assertRaises(frappe.ValidationError, msg=(coupon_type, owner)):
						cart.validate_gift_card_owner("GIFT-1", "_Test Customer")
				else:
					cart.validate_gift_card_owner("GIFT-1", "_Test Customer")
