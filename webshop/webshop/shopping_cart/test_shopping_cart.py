# Copyright (c) 2015, Frappe Technologies Pvt. Ltd. and Contributors
# License: GNU General Public License v3. See license.txt

import unittest

import frappe
from erpnext.accounts.doctype.tax_rule.tax_rule import ConflictingTaxRule
from frappe.utils import add_months, cint, nowdate

from webshop.tests.utils import WebshopTestSuite
from webshop.webshop.doctype.website_item.website_item import make_website_item
from webshop.webshop.shopping_cart.cart import (
	_get_cart_quotation,
	get_cart_quotation,
	get_party,
	request_for_quotation,
	update_cart,
	update_cart_address,
)


class TestShoppingCart(WebshopTestSuite):
	"""
	Note:
	Shopping Cart == Quotation
	"""

	def setUp(self):
		frappe.set_user("Administrator")
		self.enable_shopping_cart()
		if not frappe.db.exists("Website Item", {"item_code": "_Test Item"}):
			make_website_item(frappe.get_cached_doc("Item", "_Test Item"))

		if not frappe.db.exists("Website Item", {"item_code": "_Test Item 2"}):
			make_website_item(frappe.get_cached_doc("Item", "_Test Item 2"))

		frappe.db.set_single_value("Booking Settings", "enable_multi_companies", 0)

	def tearDown(self):
		frappe.db.rollback()
		frappe.set_user("Administrator")
		self.disable_shopping_cart()

	@classmethod
	def tearDownClass(cls):
		frappe.db.delete("Tax Rule")

	def test_get_cart_new_user(self):
		self.login_as_customer("test_contact_two_customer@example.com", "_Test Contact 2 For _Test Customer")
		create_address_and_contact(
			address_title="_Test Address for Customer 2",
			first_name="_Test Contact for Customer 2",
			email="test_contact_two_customer@example.com",
			customer="_Test Customer 2",
		)
		# test if lead is created and quotation with new lead is fetched
		customer = frappe.get_doc("Customer", "_Test Customer 2")
		quotation = _get_cart_quotation(party=customer)
		self.assertEqual(quotation.quotation_to, "Customer")
		self.assertEqual(
			quotation.contact_person,
			frappe.db.get_value("Contact", dict(email_id="test_contact_two_customer@example.com")),
		)
		self.assertEqual(quotation.contact_email, frappe.session.user)

		return quotation

	def test_get_cart_customer(self, customer="_Test Customer 2"):
		def validate_quotation(customer_name):
			# test if quotation with customer is fetched
			party = frappe.get_doc("Customer", customer_name)
			quotation = _get_cart_quotation(party=party)
			self.assertEqual(quotation.quotation_to, "Customer")
			self.assertEqual(quotation.party_name, customer_name)
			self.assertEqual(quotation.contact_email, frappe.session.user)
			return quotation

		quotation = validate_quotation(customer)
		return quotation

	def test_add_to_cart(self):
		self.login_as_customer("test_contact_two_customer@example.com", "_Test Contact 2 For _Test Customer")
		create_address_and_contact(
			address_title="_Test Address for Customer 2",
			first_name="_Test Contact for Customer 2",
			email="test_contact_two_customer@example.com",
			customer="_Test Customer 2",
		)
		add_portal_user("_Test Customer 2", "test_contact_two_customer@example.com")
		# clear existing quotations
		self.clear_existing_quotations()

		# add first item
		update_cart("_Test Item", 1)

		quotation = self.test_get_cart_customer("_Test Customer 2")

		self.assertEqual(quotation.get("items")[0].item_code, "_Test Item")
		self.assertEqual(quotation.get("items")[0].qty, 1)
		self.assertEqual(quotation.get("items")[0].amount, 10)

		# add second item
		update_cart("_Test Item 2", 1)
		quotation = self.test_get_cart_customer("_Test Customer 2")
		self.assertEqual(quotation.get("items")[1].item_code, "_Test Item 2")
		self.assertEqual(quotation.get("items")[1].qty, 1)
		self.assertEqual(quotation.get("items")[1].amount, 20)

		self.assertEqual(len(quotation.get("items")), 2)

	def test_update_cart(self):
		# first, add to cart
		self.test_add_to_cart()

		# update first item
		update_cart("_Test Item", 5)
		quotation = self.test_get_cart_customer("_Test Customer 2")
		self.assertEqual(quotation.get("items")[0].item_code, "_Test Item")
		self.assertEqual(quotation.get("items")[0].qty, 5)
		self.assertEqual(quotation.get("items")[0].amount, 50)
		self.assertEqual(quotation.net_total, 70)
		self.assertEqual(len(quotation.get("items")), 2)

	def test_remove_from_cart(self):
		# first, add to cart
		self.test_add_to_cart()

		# remove first item
		update_cart("_Test Item", 0)
		quotation = self.test_get_cart_customer("_Test Customer 2")

		self.assertEqual(quotation.get("items")[0].item_code, "_Test Item 2")
		self.assertEqual(quotation.get("items")[0].qty, 1)
		self.assertEqual(quotation.get("items")[0].amount, 20)
		self.assertEqual(quotation.net_total, 20)
		self.assertEqual(len(quotation.get("items")), 1)

	def test_update_cart_address_without_address_name(self):
		"""Checkout posts no address name when the cart has no shipping address to copy from."""
		with self.assertRaises(frappe.ValidationError):
			update_cart_address(address_type="billing")

	@WebshopTestSuite.change_settings("Webshop Settings", {"save_quotations_as_draft": 1})
	def test_cart_without_checkout_and_draft_quotation(self):
		"Test impact of 'save_quotations_as_draft' checkbox."
		# The Administrator can no longer own a webshop party (see get_party), so a cart must be
		# built under a real portal customer.
		self.login_as_customer()
		frappe.local.shopping_cart_settings = None

		# add item to cart
		update_cart("_Test Item", 1)
		quote_name = request_for_quotation()  # Request for Quote
		quote_doctstatus = cint(frappe.db.get_value("Quotation", quote_name, "docstatus"))

		self.assertEqual(quote_doctstatus, 0)

		frappe.db.set_single_value("Webshop Settings", "save_quotations_as_draft", 0)
		frappe.local.shopping_cart_settings = None
		update_cart("_Test Item", 1)
		quote_name = request_for_quotation()  # Request for Quote
		quote_doctstatus = cint(frappe.db.get_value("Quotation", quote_name, "docstatus"))

		self.assertEqual(quote_doctstatus, 1)

	@unittest.skip("Flaky in CI")
	def test_tax_rule(self):
		self.create_tax_rule()

		self.login_as_customer("test_contact_two_customer@example.com", "_Test Contact 2 For _Test Customer")
		create_address_and_contact(
			address_title="_Test Address for Customer 2",
			first_name="_Test Contact for Customer 2",
			email="test_contact_two_customer@example.com",
			customer="_Test Customer 2",
		)

		quotation = self.create_quotation()

		from erpnext.accounts.party import set_taxes

		tax_rule_master = set_taxes(
			quotation.party_name,
			"Customer",
			quotation.transaction_date,
			quotation.company,
			customer_group=None,
			supplier_group=None,
			tax_category=quotation.tax_category,
			billing_address=quotation.customer_address,
			shipping_address=quotation.shipping_address_name,
			use_for_shopping_cart=1,
		)

		self.assertEqual(quotation.taxes_and_charges, tax_rule_master)
		self.assertEqual(quotation.total_taxes_and_charges, 1000.0)

		self.remove_test_quotation(quotation)

	@WebshopTestSuite.change_settings(
		"Webshop Settings",
		{
			"company": "_Test Company",
			"enabled": 1,
			"default_customer_group": "_Test Customer Group",
			"price_list": "_Test Price List India",
			"show_price": 1,
		},
	)
	def test_add_item_variant_without_web_item_to_cart(self):
		"Test adding Variants having no Website Items in cart via Template Web Item."
		from erpnext.controllers.item_variant import create_variant
		from erpnext.stock.doctype.item.test_item import make_item

		from webshop.webshop.doctype.website_item.website_item import make_website_item

		template_item = make_item(
			"Test-Tshirt-Temp",
			{
				"has_variants": 1,
				"variant_based_on": "Item Attribute",
				"attributes": [{"attribute": "Test Size"}, {"attribute": "Test Colour"}],
			},
		)
		if not frappe.db.exists("Item", "Test-Tshirt-Temp-S-R"):
			variant = create_variant("Test-Tshirt-Temp", {"Test Size": "Small", "Test Colour": "Red"})
			variant.save()

		if not frappe.db.exists("Website Item", {"item_code": "Test-Tshirt-Temp"}):
			make_website_item(template_item)  # publish template not variant

		# The Administrator can no longer own a webshop party (see get_party), so a cart must be
		# built under a real portal customer.
		self.login_as_customer()

		update_cart("Test-Tshirt-Temp-S-R", 1)

		cart = get_cart_quotation()  # test if cart page gets data without errors
		doc = cart.get("doc")

		self.assertEqual(doc.get("items")[0].item_name, "Test-Tshirt-Temp-S-R")

		# test if items are rendered without error
		frappe.render_template("templates/includes/cart/cart_items.html", cart)

	def test_recurring_item_carries_recurrence_period_into_order(self):
		"""A recurring item added from the storefront must reach the cart and the Sales Order
		with a valid recurrence period.

		Regression (dokos/webshop): the venue->bookings migration removed the block that defined
		``default_recurrence`` but left ``{{ default_recurrence }}`` in the add-to-cart button.
		``WebsiteItem.get_context`` no longer exposed a recurrence period, so recurring items
		reached the cart without one -- and on sites exposing ``is_recurring_item`` on the Website
		Item, with the raw ``{{ default_recurrence }}`` placeholder, failing link validation on
		``Quotation`` save.
		"""
		from erpnext.selling.doctype.quotation.quotation import _make_sales_order

		item, website_item = make_recurring_website_item()

		self.login_as_customer("test_contact_two_customer@example.com", "_Test Contact 2 For _Test Customer")
		create_address_and_contact(
			address_title="_Test Address for Customer 2",
			first_name="_Test Contact for Customer 2",
			email="test_contact_two_customer@example.com",
			customer="_Test Customer 2",
		)

		# The product page context must expose the item's recurrence period to the add-to-cart
		# button. Without the fix this key is absent, so the button posts nothing (or the raw
		# Jinja placeholder) as the recurrence period.
		frappe.utils.set_request(method="GET", path="/" + website_item.route)
		context = frappe._dict(route=website_item.route)
		website_item.get_context(context)
		self.assertEqual(context.default_recurrence, "Monthly")

		# The recurrence period survives the cart round-trip that originally raised
		# LinkValidationError...
		self.clear_existing_quotations()
		update_cart(item.name, 1, recurrence_period=context.default_recurrence)
		quotation = _get_cart_quotation()
		self.assertEqual(quotation.recurrence_period, "Monthly")

		# ...and propagates to the Sales Order created from the cart.
		quotation.flags.ignore_permissions = True
		quotation.submit()
		sales_order = frappe.get_doc(_make_sales_order(quotation.name, ignore_permissions=True))
		self.assertEqual(sales_order.recurrence_period, "Monthly")

	def test_checkout_says_the_saved_payment_method_will_be_charged(self):  # @dokos
		"""A subscription order is charged on the saved payment method, with no payment page."""
		item, _website_item = make_recurring_website_item()
		if not frappe.db.exists(
			"Item Price", {"price_list": "_Test Price List India", "item_code": item.name}
		):
			frappe.get_doc(
				{
					"doctype": "Item Price",
					"price_list": "_Test Price List India",
					"item_code": item.name,
					"price_list_rate": 20,
				}
			).insert()
		frappe.db.set_single_value("Webshop Settings", "enable_checkout", 1)
		frappe.utils.set_request(method="GET", path="/checkout")
		self.addCleanup(delattr, frappe.local, "request")

		self.login_as_customer("test_contact_two_customer@example.com", "_Test Contact 2 For _Test Customer")
		create_address_and_contact(
			address_title="_Test Address for Customer 2",
			first_name="_Test Contact for Customer 2",
			email="test_contact_two_customer@example.com",
			customer="_Test Customer 2",
		)
		self.clear_existing_quotations()
		update_cart(item.name, 1, recurrence_period="Monthly")
		notice = "Your saved payment method will be charged"

		self.assertIn("Place Order", render_place_order_button())
		self.assertNotIn(notice, render_place_order_button())

		save_payment_method(_get_cart_quotation().party_name)
		self.assertIn(notice, render_place_order_button())

	def test_charged_order_goes_to_payment_success_instead_of_the_payment_page(self):  # @dokos
		"""A retry from the payment page would charge the customer a second time."""
		from erpnext.accounts.doctype.payment_request.payment_request import make_payment_request
		from erpnext.selling.doctype.sales_order.test_sales_order import make_sales_order

		sales_order = frappe.get_doc("Sales Order", make_sales_order().name)
		payment_request = make_payment_request(
			dt="Sales Order",
			dn=sales_order.name,
			submit_doc=1,
			mute_email=1,
			return_doc=1,
			order_type="Shopping Cart",
		)
		cart_settings = frappe._dict(authorized_modes_of_payment=["Credit Card"])
		self.assertEqual(sales_order.get_redirect_url(cart_settings), payment_request.payment_url)

		# What the subscription's off-session Stripe charge records while the order is submitted
		gateway = make_payment_gateway("_Test Stripe Off Session", "Stripe Settings")
		payment_request.db_set({"transaction_reference": "pi_test_off_session", "payment_gateway": gateway})
		sales_order.subscription = "_Test Subscription"

		# Asked again later, as bookings does, the reference may only mean the payment page was opened
		self.assertEqual(sales_order.get_redirect_url(cart_settings), payment_request.payment_url)

		sales_order.flags.placed_from_cart = True
		self.assertEqual(
			sales_order.get_redirect_url(cart_settings),
			f"/payment-success?redirect_to=%2Forders%2F{sales_order.name}",
		)

		cart_settings.payment_success_url = "Invoices"
		self.assertEqual(
			sales_order.get_redirect_url(cart_settings), "/payment-success?redirect_to=%2Finvoices"
		)

		# Stancer stores the reference of a refused charge too
		frappe.db.set_value("Payment Gateway", gateway, "gateway_settings", "Stancer Settings")
		self.assertEqual(sales_order.get_redirect_url(cart_settings), payment_request.payment_url)

	def test_contact_link_does_not_grant_portal_access(self):
		"""A contact linked to a customer must not make the user one of its portal users."""
		user = "test_cart_foreign_link@example.com"
		self.login_as_customer(user, "_Test Foreign Link")
		create_contact_for_user(user, ["_Test Customer 1"])

		party = get_party()

		self.assertNotEqual(party.name, "_Test Customer 1")
		self.assertFalse(is_portal_user("_Test Customer 1", user))
		# The user gets their own customer instead
		self.assertTrue(is_portal_user(party.name, user))

	def test_contact_link_without_cart_gives_no_party(self):
		user = "test_cart_foreign_link_disabled@example.com"
		self.disable_shopping_cart()
		self.login_as_customer(user, "_Test Foreign Link Disabled")
		create_contact_for_user(user, ["_Test Customer 1"])

		with self.assertRaises(frappe.Redirect):
			get_party()

		frappe.local.flags.redirect_location = None
		self.assertFalse(is_portal_user("_Test Customer 1", user))

	def test_portal_user_keeps_their_customer(self):
		"""A user already in portal_users resolves to that customer, whatever the link order."""
		user = "test_cart_portal_user@example.com"
		self.login_as_customer(user, "_Test Portal User")
		create_contact_for_user(user, ["_Test Customer 1", "_Test Customer 2"])
		add_portal_user("_Test Customer 2", user)

		party = get_party()

		self.assertEqual(party.name, "_Test Customer 2")
		self.assertFalse(is_portal_user("_Test Customer 1", user))

	def test_new_user_gets_own_customer(self):
		user = "test_cart_new_customer@example.com"
		self.login_as_customer(user, "_Test New Customer")

		party = get_party()

		self.assertEqual(party.doctype, "Customer")
		self.assertTrue(is_portal_user(party.name, user))
		contact = frappe.db.get_value("Contact", {"email_id": user})
		self.assertTrue(
			frappe.db.exists(
				"Dynamic Link",
				{
					"parent": contact,
					"parenttype": "Contact",
					"link_doctype": "Customer",
					"link_name": party.name,
				},
			)
		)
		self.assertEqual(get_party().name, party.name)

	def create_tax_rule(self):
		tax_rule = frappe.get_test_records("Tax Rule")[0]
		try:
			frappe.get_doc(tax_rule).insert()
		except (frappe.DuplicateEntryError, ConflictingTaxRule):
			pass

	def create_quotation(self):
		quotation = frappe.new_doc("Quotation")

		values = {
			"doctype": "Quotation",
			"quotation_to": "Customer",
			"order_type": "Shopping Cart",
			"party_name": get_party(frappe.session.user).name,
			"docstatus": 0,
			"contact_email": frappe.session.user,
			"selling_price_list": "_Test Price List Rest of the World",
			"currency": "USD",
			"taxes_and_charges": "_Test Tax 1 - _TC",
			"conversion_rate": 1,
			"transaction_date": nowdate(),
			"valid_till": add_months(nowdate(), 1),
			"items": [{"item_code": "_Test Item", "qty": 1}],
			"taxes": frappe.get_doc("Sales Taxes and Charges Template", "_Test Tax 1 - _TC").taxes,
			"company": "_Test Company",
		}

		quotation.update(values)

		quotation.insert(ignore_permissions=True)

		return quotation

	def remove_test_quotation(self, quotation):
		frappe.set_user("Administrator")
		quotation.delete()

	# helper functions
	def enable_shopping_cart(self):
		settings = frappe.get_single("Webshop Settings")

		settings.update(
			{
				"enabled": 1,
				"company": "_Test Company",
				"default_customer_group": "_Test Customer Group",
				"quotation_series": "_T-Quotation-",
				"price_list": "_Test Price List India",
			}
		)

		# insert item price
		if not frappe.db.get_value(
			"Item Price", {"price_list": "_Test Price List India", "item_code": "_Test Item"}
		):
			frappe.get_doc(
				{
					"doctype": "Item Price",
					"price_list": "_Test Price List India",
					"item_code": "_Test Item",
					"price_list_rate": 10,
				}
			).insert()
			frappe.get_doc(
				{
					"doctype": "Item Price",
					"price_list": "_Test Price List India",
					"item_code": "_Test Item 2",
					"price_list_rate": 20,
				}
			).insert()

		settings.save()
		frappe.local.shopping_cart_settings = None

	def disable_shopping_cart(self):
		settings = frappe.get_single("Webshop Settings")
		settings.enabled = 0
		settings.save()
		frappe.local.shopping_cart_settings = None

	def login_as_new_user(self):
		self.create_user_if_not_exists("test_cart_user@example.com")
		frappe.set_user("test_cart_user@example.com")

	def login_as_customer(
		self, email="test_contact_customer@example.com", name="_Test Contact For _Test Customer"
	):
		self.create_user_if_not_exists(email, name)
		frappe.set_user(email)

	def clear_existing_quotations(self):
		quotations = frappe.get_all(
			"Quotation",
			filters={"party_name": get_party().name, "order_type": "Shopping Cart", "docstatus": 0},
			order_by="modified desc",
			pluck="name",
		)

		for quotation in quotations:
			frappe.delete_doc("Quotation", quotation, ignore_permissions=True, force=True)

	def create_user_if_not_exists(self, email, first_name=None):
		if frappe.db.exists("User", email):
			return

		user = frappe.get_doc(
			{
				"doctype": "User",
				"user_type": "Website User",
				"email": email,
				"send_welcome_email": 0,
				"first_name": first_name or email.split("@")[0],
			}
		).insert(ignore_permissions=True)

		user.add_roles("Customer")


# @dokos: subscription fixtures for the recurring item and saved card tests
def make_recurring_website_item():
	from erpnext.stock.doctype.item.test_item import make_item

	# A clean test database has no Recurrence Period masters -- ERPNext's test bootstrap
	# never seeds them (only the setup wizard or the bookings suite does), so create the
	# one this test links, or item.save() below fails link validation in CI. Mirrors the
	# setUp of erpnext's own subscription test suite.
	if not frappe.db.exists("UOM", "Month"):
		frappe.get_doc({"doctype": "UOM", "uom_name": "Month"}).insert(ignore_permissions=True)
	if not frappe.db.exists("Recurrence Period", "Monthly"):
		frappe.get_doc(
			{
				"doctype": "Recurrence Period",
				"title": "Monthly",
				"billing_interval": "Month",
				"periodicity": "Month",
				"billing_interval_count": 1,
			}
		).insert(ignore_if_duplicate=True)

	if not frappe.db.exists("Item", "_Test Recurring Subscription"):
		make_item("_Test Recurring Subscription", {"is_stock_item": 0})
	item = frappe.get_doc("Item", "_Test Recurring Subscription")
	item.is_recurring_item = 1
	if not any(r.recurrence_period == "Monthly" for r in item.get("recurrence_periods") or []):
		item.append("recurrence_periods", {"recurrence_period": "Monthly"})
	item.save()

	if not frappe.db.exists("Website Item", {"item_code": item.name}):
		make_website_item(item)
	return item, frappe.get_doc("Website Item", {"item_code": item.name})


def render_place_order_button():
	return frappe.render_template("templates/includes/cart/place_order.html", get_cart_quotation())


def make_payment_gateway(name, gateway_settings):
	# Inserted as a bare row: the settings document it points to plays no part in the check
	if not frappe.db.exists("Payment Gateway", name):
		frappe.get_doc(
			{
				"doctype": "Payment Gateway",
				"name": name,
				"gateway": name,
				"gateway_settings": gateway_settings,
			}
		).db_insert()
	return name


def save_payment_method(customer):
	# Inserted as a bare row: the gateway link it would need plays no part in the check
	frappe.get_doc(
		{
			"doctype": "Payment Gateways References",
			"parenttype": "Customer",
			"parentfield": "payment_gateways_references",
			"parent": customer,
			"customer_id": "cus_test_saved_card",
			"payment_method_id": "pm_test_saved_card",
		}
	).db_insert()


def create_address_and_contact(**kwargs):
	if not frappe.db.get_value("Address", {"address_title": kwargs.get("address_title")}):
		frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": kwargs.get("address_title"),
				"address_type": kwargs.get("address_type") or "Office",
				"address_line1": kwargs.get("address_line1") or "Station Road",
				"city": kwargs.get("city") or "_Test City",
				"state": kwargs.get("state") or "Test State",
				"country": kwargs.get("country") or "India",
				"links": [
					{"link_doctype": "Customer", "link_name": kwargs.get("customer") or "_Test Customer"}
				],
			}
		).insert()

	if not frappe.db.get_value("Contact", {"first_name": kwargs.get("first_name")}):
		contact = frappe.get_doc(
			{
				"doctype": "Contact",
				"first_name": kwargs.get("first_name"),
				"links": [
					{"link_doctype": "Customer", "link_name": kwargs.get("customer") or "_Test Customer"}
				],
			}
		)
		contact.add_email(kwargs.get("email") or "test_contact_customer@example.com", is_primary=True)
		contact.add_phone(kwargs.get("phone") or "+91 0000000000", is_primary_phone=True)
		contact.insert()


def create_contact_for_user(email, customers):
	contact = frappe.new_doc("Contact")
	contact.first_name = email.split("@")[0]
	for customer in customers:
		contact.append("links", {"link_doctype": "Customer", "link_name": customer})
	contact.add_email(email, is_primary=True)
	contact.insert(ignore_permissions=True)
	return contact


def add_portal_user(customer, user):
	if is_portal_user(customer, user):
		return
	doc = frappe.get_doc("Customer", customer)
	doc.append("portal_users", {"user": user})
	doc.flags.ignore_permissions = True
	doc.save()


def is_portal_user(customer, user):
	return bool(frappe.db.exists("Portal User", {"parent": customer, "parenttype": "Customer", "user": user}))


test_dependencies = [
	"Sales Taxes and Charges Template",
	"Price List",
	"Shipping Rule",
	"Currency Exchange",
	"Customer Group",
	"Lead",
	"Customer",
	"Contact",
	"Address",
	"Item",
	"Tax Rule",
]
