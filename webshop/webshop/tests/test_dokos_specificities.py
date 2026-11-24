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

Shopping cart (webshop/webshop/shopping_cart/cart.py)
- multi-customer party resolution (_handle_multi_customer)     -> HERE (TestDokosCart)
- shipping rules delegated to ERPNext get_ecommerce_shipping_rules -> HERE (TestDokosCart)
- validate_shipping_rule / get_estimates_for_shipping          -> HERE (TestDokosCart)
- custom address form fields (get_custom_address_fields)       -> HERE (TestDokosCart)
- gift card owner passed to validate_coupon_code (apply_coupon_code) -> HERE (TestDokosCartGiftCard)
- website item index check by column (Dodock postgres)         -> webshop/webshop/doctype/website_item/test_website_item.py
- cart / order / wishlist front-end behaviour                  -> inline // @dokos in webshop/public/js, webshop/templates/pages
"""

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


class TestDokosCartGiftCard(FrappeTestCase):
	"""@dokos: a gift card belongs to one customer. The cart passes its customer to ERPNext's
	validate_coupon_code, which refuses the card to anyone else. Not mocked: a mocked
	validate_coupon_code hid that ERPNext refused the card to its own owner."""

	owner = "_Test Customer"
	gift_card_code = "GIFT12"
	promotional_code = "PROMO12"

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		company = "_Test Company"
		rule = frappe.get_doc(
			{
				"doctype": "Pricing Rule",
				"title": "_Test Gift Card Rule",
				"apply_on": "Transaction",
				"price_or_product_discount": "Price",
				"selling": 1,
				"coupon_code_based": 1,
				"company": company,
				"currency": frappe.get_cached_value("Company", company, "default_currency"),
				"rate_or_discount": "Discount Amount",
				"discount_amount": 12,
			}
		).insert(ignore_permissions=True)
		# The document name differs from the typed code, so the tests can tell which one the cart stores
		cls.gift_card = cls.make_coupon(
			"_Test Gift Card", cls.gift_card_code, "Gift Card", cls.owner, rule.name
		)
		cls.promotional = cls.make_coupon(
			"_Test Promotional", cls.promotional_code, "Promotional", None, rule.name
		)

	@staticmethod
	def make_coupon(coupon_name, coupon_code, coupon_type, customer, pricing_rule):
		return (
			frappe.get_doc(
				{
					"doctype": "Coupon Code",
					"coupon_name": coupon_name,
					"coupon_code": coupon_code,
					"coupon_type": coupon_type,
					"customer": customer,
					"pricing_rule": pricing_rule,
					"maximum_use": 1,
				}
			)
			.insert(ignore_permissions=True)
			.name
		)

	def apply_coupon(self, code, quotation_to, party_name):
		quotation = frappe._dict(quotation_to=quotation_to, party_name=party_name, flags=frappe._dict())
		quotation.save = lambda: None
		with patch.object(cart, "_get_cart_quotation", return_value=quotation):
			return cart.apply_coupon_code(code)

	def test_owner_can_use_their_gift_card(self):
		quotation = self.apply_coupon(self.gift_card_code, "Customer", self.owner)
		self.assertEqual(quotation.coupon_code, self.gift_card)

	def test_other_customer_is_refused(self):
		with self.assertRaisesRegex(frappe.ValidationError, "cannot be used by this customer"):
			self.apply_coupon(self.gift_card_code, "Customer", "_Test Customer 1")

	def test_lead_cart_is_refused(self):
		with self.assertRaisesRegex(frappe.ValidationError, "cannot be used by this customer"):
			self.apply_coupon(self.gift_card_code, "Lead", "_Test Lead")

	def test_promotional_coupon_has_no_owner(self):
		quotation = self.apply_coupon(self.promotional_code, "Lead", "_Test Lead")
		self.assertEqual(quotation.coupon_code, self.promotional)
