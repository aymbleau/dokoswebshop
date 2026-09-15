# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and Contributors
# License: GNU General Public License v3. See license.txt

from unittest.mock import patch

import frappe

from webshop.tests.utils import WebshopTestSuite


class TestAdminOrgIsolation(WebshopTestSuite):
	"""The Administrator account must never act as a shopping-cart party (bookings#185).

	Resolving the cart under the Administrator session used to mint a Customer named
	get_fullname("Administrator") and expose it to real users; a console/batch job resolving
	other users while a webshop_customer cookie was set then bound every member to it and
	misfiled their documents. get_party() now refuses Administrator and only consults the
	session's org switcher when it resolves the session user itself.
	"""

	USER = "admin-org-member@example.com"
	CUSTOMER = "_Test Admin Org Real"

	def setUp(self):
		frappe.set_user("Administrator")
		if not frappe.db.exists("User", self.USER):
			user = frappe.get_doc(
				{
					"doctype": "User",
					"user_type": "Website User",
					"email": self.USER,
					"first_name": self.USER.split("@")[0],
					"send_welcome_email": 0,
				}
			).insert(ignore_permissions=True)
			user.add_roles("Customer")

		if not frappe.db.exists("Customer", self.CUSTOMER):
			customer_group = frappe.db.get_value("Customer", "_Test Customer", "customer_group") or (
				frappe.db.get_value("Customer Group", {"is_group": 0}, "name")
			)
			territory = frappe.db.get_value("Customer", "_Test Customer", "territory") or (
				frappe.db.get_value("Territory", {"is_group": 0}, "name")
			)
			frappe.get_doc(
				{
					"doctype": "Customer",
					"customer_name": self.CUSTOMER,
					"customer_group": customer_group,
					"territory": territory,
					"portal_users": [{"user": self.USER}],
				}
			).insert(ignore_permissions=True)

	def tearDown(self):
		frappe.db.rollback()
		frappe.set_user("Administrator")

	def test_get_party_ignores_administrator(self):
		from webshop.webshop.shopping_cart.cart import get_party

		# Never mint or resolve a "Administrator" Customer for the system account.
		self.assertIsNone(get_party("Administrator"))

	def test_org_switcher_ignored_when_resolving_another_user(self):
		import webshop.webshop.shopping_cart.cart as cart

		# Session is Administrator; get_party resolves a member server-side (the console/batch
		# path). The session's org switcher must not be consulted for that member, otherwise a
		# stray webshop_customer cookie hijacks every member's party.
		with patch.object(cart, "_handle_multi_customer", return_value=None) as switcher:
			cart.get_party(self.USER)
		switcher.assert_not_called()
