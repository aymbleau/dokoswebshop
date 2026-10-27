# Copyright (c) 2023, Dokos SAS and Contributors
# For license information, please see license.txt

from unittest.mock import MagicMock, patch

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


class TestVenueRegistrationSubmit(WebshopTestSuite):
	"""The form is open to guests: submitting it must not take over an existing account."""

	EXISTING = "venue-existing-user@example.com"
	NEW = "venue-new-user@example.com"

	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		if not frappe.db.exists("User", self.EXISTING):
			user = frappe.new_doc("User")
			user.update({"email": self.EXISTING, "first_name": "Existing", "user_type": "Website User"})
			user.send_welcome_email = False
			user.insert(ignore_permissions=True)
		if frappe.db.exists("User", self.NEW):
			frappe.delete_doc("User", self.NEW, ignore_permissions=True, force=True)

	def test_guest_cannot_attach_an_existing_account(self):
		doc = self._make_registration(self.EXISTING)

		frappe.set_user("Guest")
		doc.create_user()
		frappe.set_user("Administrator")

		self.assertFalse(self._is_portal_user(doc.customer, self.EXISTING))

	def test_existing_account_is_linked_when_its_owner_submits(self):
		doc = self._make_registration(self.EXISTING)

		frappe.set_user(self.EXISTING)
		doc.create_user()
		frappe.set_user("Administrator")

		self.assertTrue(self._is_portal_user(doc.customer, self.EXISTING))
		self.assertEqual(frappe.db.get_value("Contact", doc.contact, "user"), self.EXISTING)

	def test_new_email_creates_the_account(self):
		doc = self._make_registration(self.NEW)

		with patch("frappe.core.doctype.user.user.User.send_welcome_mail_to_user"):
			doc.create_user()

		self.assertTrue(frappe.db.exists("User", self.NEW))
		self.assertTrue(self._is_portal_user(doc.customer, self.NEW))

	def test_sales_order_uses_the_website_item_code(self):
		"""get_cached_value returns the item code itself, not a document."""
		doc = frappe.new_doc("Venue Registration Form")
		doc.website_item = "_Test Website Item"
		doc.customer = "_Test Customer"
		sales_order = MagicMock()
		recurrence = MagicMock()
		recurrence.name = "Monthly"

		module = "webshop.webshop.doctype.venue_registration_form.venue_registration_form.frappe"
		with (
			patch(f"{module}.get_cached_value", return_value="_Test Item"),
			patch(f"{module}.db.get_value", return_value="Monthly"),
			patch(f"{module}.get_cached_doc", return_value=recurrence),
			patch(f"{module}.new_doc", return_value=sales_order),
			patch.object(doc, "db_set"),
		):
			doc.create_sales_order()

		sales_order.append.assert_called_once_with("items", {"qty": 1, "item_code": "_Test Item"})
		sales_order.submit.assert_called_once()

	def _make_registration(self, email):
		customer = frappe.new_doc("Customer")
		customer.update(
			{
				"customer_name": f"_Test Venue {email}",
				"customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}),
				"territory": frappe.db.get_value("Territory", {"is_group": 0}),
			}
		)
		customer.insert(ignore_permissions=True)

		contact = frappe.new_doc("Contact")
		contact.first_name = "Venue"
		contact.add_email(email, is_primary=True)
		contact.append("links", {"link_doctype": "Customer", "link_name": customer.name})
		contact.insert(ignore_permissions=True)

		doc = frappe.new_doc("Venue Registration Form")
		doc.customer = customer.name
		doc.contact = contact.name
		return doc

	def _is_portal_user(self, customer, user):
		return bool(
			frappe.db.exists("Portal User", {"parent": customer, "parenttype": "Customer", "user": user})
		)
