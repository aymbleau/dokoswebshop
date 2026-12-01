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
- order redirect to the payment page without a saved mode      -> HERE (TestDokosSalesOrderRedirect)

Checkout payment settings (upstream PR #416)
- modes of payment replace the gateway / account fields        -> HERE (TestDokosCheckoutPaymentSettings)
- checkout validation (validate_checkout)                      -> HERE (TestDokosCheckoutPaymentSettings)
- debtors account in the price list currency                   -> HERE (TestDokosCheckoutPaymentSettings)
- loyalty payment link reuses the open Payment Request         -> HERE (TestDokosCheckoutPaymentSettings)
  and inline // @dokos in webshop/templates/pages/order.js

Shopping cart (webshop/webshop/shopping_cart/cart.py)
- ignore_account_permission scoped frappe flag                 -> HERE (TestDokosCart)
- multi-customer party resolution (_handle_multi_customer)     -> HERE (TestDokosCart)
- shipping rules delegated to ERPNext get_ecommerce_shipping_rules -> HERE (TestDokosCart)
- validate_shipping_rule / get_estimates_for_shipping          -> HERE (TestDokosCart)
- custom address form fields (get_custom_address_fields)       -> HERE (TestDokosCart)
- gift card owner passed to validate_coupon_code (apply_coupon_code) -> HERE (TestDokosCart)
- website item index check by column (Dodock postgres)         -> webshop/webshop/doctype/website_item/test_website_item.py
- cart / order / wishlist front-end behaviour                  -> inline // @dokos in webshop/public/js, webshop/templates/pages
"""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import get_url

from webshop.tests.utils import WebshopTestSuite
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


class TestDokosSalesOrderRedirect(WebshopTestSuite):
	"""@dokos: a first-time buyer has no saved mode of payment, so their Payment Request has no
	gateway. The checkout must still send them to the payment page, not back to the order."""

	customer = "_Test Customer"
	shopper = "_test_first_buyer@example.com"
	cart_settings = frappe._dict(
		authorized_modes_of_payment=[{"mode_of_payment": "Card"}], no_payment_gateway=0
	)

	def setUp(self):
		from erpnext.selling.doctype.sales_order.test_sales_order import make_sales_order

		frappe.set_user("Administrator")
		self.make_shopper()
		frappe.db.set_value("Customer", self.customer, "mode_of_payment", None)
		self.sales_order = make_sales_order(customer=self.customer)
		self.sales_order.db_set("order_type", "Shopping Cart")

	def tearDown(self):
		frappe.set_user("Administrator")

	def make_shopper(self):
		if not frappe.db.exists("User", self.shopper):
			user = frappe.get_doc(
				{
					"doctype": "User",
					"email": self.shopper,
					"first_name": "First Buyer",
					"send_welcome_email": 0,
				}
			).insert(ignore_permissions=True)
			user.add_roles("Customer")

		customer = frappe.get_doc("Customer", self.customer)
		if not customer.get("portal_users", {"user": self.shopper}):
			customer.append("portal_users", {"user": self.shopper})
			customer.save(ignore_permissions=True)

	def checkout_redirect(self, online_modes=({"name": "Card"},)):
		frappe.set_user(self.shopper)
		with patch(
			"webshop.controllers.sales_order.get_authorized_modes_of_payment", return_value=list(online_modes)
		):
			return self.sales_order.get_redirect_url(self.cart_settings)

	def payment_page_url(self):
		payment_request = frappe.get_last_doc("Payment Request", {"reference_name": self.sales_order.name})
		return get_url(f"/payments?link={payment_request.payment_key}")

	def test_first_order_goes_to_payment_page(self):
		self.assertEqual(self.checkout_redirect(), self.payment_page_url())

	def test_shop_without_online_mode_keeps_order_page(self):
		self.assertIsNone(self.checkout_redirect(online_modes=()))

	def test_saved_offline_mode_keeps_order_page(self):
		frappe.db.set_value("Customer", self.customer, "mode_of_payment", "Cash")
		self.assertIsNone(self.checkout_redirect())

	def test_existing_request_without_link_goes_to_payment_page(self):
		from erpnext.accounts.doctype.payment_request.payment_request import make_payment_request

		# As the "Pay" button of the order page does, on behalf of the shopper
		frappe.set_user(self.shopper)
		payment_request = make_payment_request(
			dt=self.sales_order.doctype,
			dn=self.sales_order.name,
			submit_doc=1,
			order_type="Shopping Cart",
			return_doc=1,
		)
		self.assertFalse(payment_request.payment_url)

		self.assertEqual(self.checkout_redirect(), self.payment_page_url())


class TestDokosCheckoutPaymentSettings(FrappeTestCase):
	"""@dokos: the checkout is paid through `authorized_modes_of_payment` (or `no_payment_gateway`).
	Upstream picks a single payment gateway and account in Webshop Settings instead."""

	def make_settings(self, **values):
		settings = frappe.new_doc("Webshop Settings")
		settings.update({"enable_checkout": 1, "no_payment_gateway": 0, **values})
		return settings

	def test_settings_fields(self):
		doctype = frappe.get_file_json(
			frappe.get_app_path("webshop", "webshop", "doctype", "webshop_settings", "webshop_settings.json")
		)
		fieldnames = {field["fieldname"] for field in doctype["fields"]}
		self.assertLessEqual({"authorized_modes_of_payment", "no_payment_gateway"}, fieldnames)
		self.assertFalse(fieldnames & {"payment_gateway", "payment_account", "payment_gateway_account"})

	def test_checkout_needs_a_mode_of_payment(self):
		settings = self.make_settings()
		settings.validate_checkout()
		self.assertFalse(settings.enable_checkout)

	def test_checkout_with_modes_of_payment(self):
		settings = self.make_settings(authorized_modes_of_payment=[{"mode_of_payment": "Cash"}])
		settings.validate_checkout()
		self.assertTrue(settings.enable_checkout)

	def test_checkout_without_payment_gateway(self):
		settings = self.make_settings(no_payment_gateway=1)
		settings.validate_checkout()
		self.assertTrue(settings.enable_checkout)

	def test_debtors_account_uses_price_list_currency(self):
		settings = frappe._dict(no_payment_gateway=1, price_list="_Test Price List", company="_Test Company")
		with (
			patch.object(frappe.db, "get_value", return_value="EUR") as get_value,
			patch.object(cart, "get_account_name", return_value="Debtors EUR") as get_account_name,
		):
			self.assertEqual(cart.get_debtors_account(settings), "Debtors EUR")

		get_value.assert_called_once_with("Price List", "_Test Price List", "currency")
		self.assertEqual(get_account_name.call_args.kwargs["account_currency"], "EUR")

	def test_loyalty_link_reuses_payment_request(self):
		source = Path(frappe.get_app_path("webshop", "templates", "pages", "order.js")).read_text()
		self.assertIn("payment_request.get_or_make_payment_request?", source)

	def test_fork_patches_are_registered(self):
		patches = Path(frappe.get_app_path("webshop", "patches.txt")).read_text()
		for name in (
			"migrate_webshop_payment_gateway_to_modes_of_payments",
			"set_no_copy_for_published_in_website",
			"calendar_display_select",
			"remove_venue_registration_form",
		):
			self.assertIn(f"webshop.patches.{name}", patches)


class TestDokosCart(FrappeTestCase):
	"""@dokos: shopping cart helpers the fork adds on top of upstream webshop."""

	def test_ignore_account_permission_is_scoped(self):
		previous = frappe.flags.ignore_account_permission
		with cart.ignore_account_permission():
			self.assertTrue(frappe.flags.ignore_account_permission)
		self.assertEqual(frappe.flags.ignore_account_permission, previous)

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
			patch("erpnext.accounts.doctype.pricing_rule.utils.validate_coupon_code") as validate,
		):
			cart.apply_coupon_code("GIFT1", None)

		validate.assert_called_once_with("GIFT-1", "_Test Customer")
