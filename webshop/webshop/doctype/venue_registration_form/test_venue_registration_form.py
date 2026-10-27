# Copyright (c) 2023, Dokos SAS and Contributors
# For license information, please see license.txt

import frappe

from webshop.tests.utils import WebshopTestSuite
from webshop.webshop.doctype.venue_registration_form.venue_registration_form import (
	VenueRegistrationForm,
)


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


class TestVenueRegistrationPaymentProtocol(WebshopTestSuite):
	"""Webshop participates in the v2 payment flow through the registered protocol, not duck typing."""

	def test_registered_as_a_payment_reference_doctype(self):
		from payments.reference_document import is_registered_reference

		self.assertTrue(is_registered_reference("Venue Registration Form"))

		handler = frappe.get_hooks("payment_reference_doctypes")["Venue Registration Form"]
		if isinstance(handler, list):
			handler = handler[-1]
		# The registered path must actually import to the class payments will call.
		self.assertIs(frappe.get_attr(handler), VenueRegistrationForm)

	def test_implements_the_protocol(self):
		from payments.reference_document import PaymentReferenceDocument

		for method in ("get_tx_data", "on_payment_paid", "on_payment_failed", "on_payment_refunded"):
			self.assertTrue(hasattr(VenueRegistrationForm, method), f"missing {method}")
		self.assertTrue(issubclass(VenueRegistrationForm, PaymentReferenceDocument))

	def test_get_tx_data_is_a_mandate_setup(self):
		"""A registration authorises a payment method; the subscription bills later."""
		doc = frappe.new_doc("Venue Registration Form")
		doc.email = "payer@example.com"
		tx = doc.get_tx_data()

		self.assertEqual(tx.amount, 0)
		self.assertEqual(tx.reference_doctype, "Venue Registration Form")
		self.assertEqual(tx.payer_contact["email"], "payer@example.com")

	def test_on_payment_failed_makes_failure_visible(self):
		"""Before this, a registration whose payment-method setup failed sat in 'Initiated' forever,
		indistinguishable from one still in progress."""
		doc = frappe.new_doc("Venue Registration Form")
		doc.first_name = "Fail"
		doc.last_name = "Case"
		doc.email = "fail@example.com"
		doc.status = "Initiated"
		doc.insert(ignore_permissions=True, ignore_mandatory=True)

		doc.on_payment_failed(frappe._dict())
		doc.reload()
		self.assertEqual(doc.status, "Failed")
