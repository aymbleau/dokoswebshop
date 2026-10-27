# Copyright (c) 2023, Dokos SAS and Contributors
# For license information, please see license.txt

import frappe

from webshop.tests.utils import WebshopTestSuite
from webshop.webshop.doctype.venue_registration_form.venue_registration_form import get_webform_context


class TestVenueRegistrationForm(WebshopTestSuite):
	def test_add_portal_user_on_own_customer(self):
		"""The registrant's customer must list them as portal user explicitly."""
		customer = frappe.new_doc("Customer")
		customer.customer_name = "_Test Venue Registrant"
		customer.flags.ignore_mandatory = True
		customer.insert(ignore_permissions=True)

		doc = frappe.new_doc("Venue Registration Form")
		doc.customer = customer.name
		doc.add_portal_user("Administrator")
		doc.add_portal_user("Administrator")

		customer.reload()
		self.assertEqual(len(customer.get("portal_users", {"user": "Administrator"})), 1)


class TestVenueRegistrationFormPrefill(WebshopTestSuite):
	"""The web form pre-fills only from a customer the user is a portal user of."""

	def tearDown(self):
		frappe.set_user("Administrator")

	def test_contact_link_to_foreign_customer_gives_no_prefill(self):
		customer = _create_customer_with_address("_Test Venue Foreign", "1 Foreign Street")
		user = _create_user("venue_foreign_link@example.com", "Foreign", "Link")
		_create_contact(user, "Foreign", "Link", customer)

		values = _get_prefill(user)

		self.assertNotEqual(values.get("address_line1"), "1 Foreign Street")
		self.assertEqual(values.first_name, "Foreign")
		self.assertEqual(values.email, user)

	def test_portal_user_gets_their_customer_data(self):
		customer = _create_customer_with_address("_Test Venue Own", "2 Own Street")
		user = _create_user("venue_portal_user@example.com", "Portal", "User")
		_create_contact(user, "Portal", "User", customer)
		_add_portal_user(customer, user)

		values = _get_prefill(user)

		self.assertEqual(values.address_line1, "2 Own Street")
		self.assertEqual(values.first_name, "Portal")
		self.assertEqual(values.email, user)

	def test_user_without_customer_gets_own_data(self):
		user = _create_user("venue_no_customer@example.com", "No", "Customer")
		_create_contact(user, "No", "Customer")

		values = _get_prefill(user)

		self.assertEqual(values.first_name, "No")
		self.assertEqual(values.last_name, "Customer")
		self.assertEqual(values.email, user)
		self.assertFalse(values.get("address_line1"))


def _get_prefill(user):
	frappe.set_user(user)
	context = frappe._dict(doc_type="Venue Registration Form", reference_doc=frappe._dict())
	get_webform_context(context)
	frappe.set_user("Administrator")
	return context.reference_doc


def _create_user(email, first_name, last_name):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": first_name,
				"last_name": last_name,
				"user_type": "Website User",
				"send_welcome_email": 0,
			}
		).insert(ignore_permissions=True)
	return email


def _create_contact(email, first_name, last_name, customer=None):
	contact = frappe.new_doc("Contact")
	contact.first_name = first_name
	contact.last_name = last_name
	contact.add_email(email, is_primary=True)
	if customer:
		contact.append("links", {"link_doctype": "Customer", "link_name": customer})
	contact.insert(ignore_permissions=True)
	return contact


def _create_customer_with_address(customer_name, address_line1):
	customer = frappe.new_doc("Customer")
	customer.customer_name = customer_name
	customer.customer_group = "_Test Customer Group"
	customer.flags.ignore_mandatory = True
	customer.insert(ignore_permissions=True)

	address = frappe.new_doc("Address")
	address.address_title = customer_name
	address.address_line1 = address_line1
	address.city = "Paris"
	address.country = "France"
	address.is_primary_address = 1
	address.append("links", {"link_doctype": "Customer", "link_name": customer.name})
	address.insert(ignore_permissions=True)
	return customer.name


def _add_portal_user(customer, user):
	doc = frappe.get_doc("Customer", customer)
	doc.append("portal_users", {"user": user})
	doc.flags.ignore_permissions = True
	doc.save()
