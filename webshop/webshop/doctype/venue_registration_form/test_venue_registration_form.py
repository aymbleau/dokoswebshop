# Copyright (c) 2023, Dokos SAS and Contributors
# For license information, please see license.txt

import frappe

from webshop.tests.utils import WebshopTestSuite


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

