# Copyright (c) 2023, Dokos SAS and contributors
# For license information, please see license.txt

import frappe
from frappe.contacts.doctype.address.address import get_preferred_address
from frappe.model.document import Document
from frappe.model.mapper import get_mapped_doc

# from frappe.utils import nowdate


class VenueRegistrationForm(Document):
	def on_submit(self):
		self.create_customer()
		self.create_contact()
		self.create_address()
		self.create_sales_order()
		self.create_user()

	def create_user(self):
		contact = frappe.get_doc("Contact", self.contact)
		if not contact.email_id:
			return

		if existing_user := frappe.db.get_value("User", {"email": contact.email_id}):
			# The form is open to guests: link an existing account only when its owner submits it.
			if existing_user != frappe.session.user:
				return
			user_name = existing_user
		else:
			frappe.flags.mute_messages = True
			try:
				user = frappe.get_doc(
					{
						"doctype": "User",
						"first_name": contact.first_name,
						"last_name": contact.last_name,
						"email": contact.email_id,
						"user_type": "Website User",
						"send_welcome_email": 1,
					}
				).insert(ignore_permissions=True)
			finally:
				frappe.flags.mute_messages = False
			user_name = user.name

		frappe.db.set_value("Contact", self.contact, "user", user_name)
		self.add_portal_user(user_name)

	def add_portal_user(self, user):
		# The webshop no longer infers portal access from contact links.
		customer = frappe.get_doc("Customer", self.customer)
		if not customer.get("portal_users", {"user": user}):
			customer.append("portal_users", {"user": user})
			customer.flags.ignore_permissions = True
			customer.flags.ignore_mandatory = True
			customer.save()

	def create_contact(self):
		if self.contact:
			return

		def postprocess(source, target):
			target.append("email_ids", {"email_id": self.email, "is_primary": 1})

			if self.get("phone") or self.get("is_primary_phone"):
				target.append(
					"phone_nos",
					{"phone": self.get("phone") or self.get("is_primary_phone"), "is_primary_phone": 1},
				)

			if self.get("is_primary_mobile_no"):
				target.append(
					"phone_nos", {"phone": self.get("is_primary_mobile_no"), "is_primary_mobile_no": 1}
				)

			target.append("links", {"link_doctype": "Customer", "link_name": self.customer})

		mapped_doc = get_mapped_doc(
			self.doctype,
			self.name,
			{
				self.doctype: {
					"doctype": "Contact",
					"field_no_map": ["status"],
				},
			},
			postprocess=postprocess,
			ignore_permissions=True,
		)

		mapped_doc.flags.ignore_permissions = True
		mapped_doc.insert()

		self.db_set("contact", mapped_doc.name)

	def create_address(self):
		if self.address:
			return

		def set_missing_values(source, target):
			target.append("links", {"link_doctype": "Customer", "link_name": self.customer})
			target.is_primary_address = 1

		mapped_doc = get_mapped_doc(
			self.doctype,
			self.name,
			{
				self.doctype: {
					"doctype": "Address",
					"field_no_map": ["status"],
				},
			},
			postprocess=set_missing_values,
			ignore_permissions=True,
		)

		mapped_doc.flags.ignore_permissions = True
		mapped_doc.insert()

		self.db_set("address", mapped_doc.name)

	def create_customer(self):
		if self.customer:
			return

		def set_missing_values(source, target):
			target.customer_type = "Company" if self.get("customer_name") else "Individual"
			target.customer_name = self.get("customer_name") or f"{self.first_name} {self.last_name}"
			target.customer_group = frappe.db.get_default("Customer Group")
			target.territory = frappe.db.get_default("Territory")

		mapped_doc = get_mapped_doc(
			self.doctype,
			self.name,
			{
				self.doctype: {
					"doctype": "Customer",
					"field_no_map": ["status"],
				},
			},
			None,
			set_missing_values,
			ignore_permissions=True,
		)

		mapped_doc.flags.ignore_permissions = True
		mapped_doc.insert()

		self.db_set("customer", mapped_doc.name)

	def create_sales_order(self):
		if self.website_item:
			item_code = frappe.get_cached_value("Website Item", self.website_item, "item_code")
			if recurrence := frappe.db.get_value(
				"Item Recurrence Periods",
				{"parent": self.website_item, "parenttype": "Website Item"},
				"recurrence_period",
			):
				recurrence_doc = frappe.get_cached_doc("Recurrence Period", recurrence)
				sales_order = frappe.new_doc("Sales Order")
				sales_order.customer = self.customer
				sales_order.delivery_date = recurrence_doc.get_start_date()
				sales_order.recurrence_period = recurrence_doc.name
				sales_order.skip_delivery_note = True
				sales_order.append(
					"items",
					{
						"qty": 1,
						"item_code": item_code,
					},
				)

				sales_order.run_method("set_missing_values")
				sales_order.run_method("set_taxes")
				sales_order.run_method("calculate_taxes_and_totals")
				sales_order.insert()
				sales_order.submit()

				self.db_set("sales_order", sales_order.name)

	def set_as_completed_and_submit(self):
		self.status = "Completed"
		self.flags.ignore_permissions = True
		self.submit()

	def on_payment_authorized(self, status=None, reference_no=None):
		if reference_no:
			self.db_set("payment_reference", reference_no)

		if status in ["Authorized", "Completed", "Paid", "Payment Method Registered"]:
			if self.docstatus == 0:
				self.set_as_completed_and_submit()

		elif status == "Pending" and self.status != "Completed":
			self.status = "Pending"
			self.flags.ignore_permissions = True
			self.save()

	def on_webform_save(self, webform):
		if self.flags.in_payment_webform:
			self.db_set("status", "Initiated")
			self.create_customer()
			self.save()  # This document will be fetched again in the payment gateway
		else:
			self.set_as_completed_and_submit()


def get_webform_context(context):
	if frappe.session.user == "Guest":
		return

	existing_values = frappe._dict(email=frappe.session.user)
	if contact := frappe.db.get_value("Contact", dict(email_id=frappe.session.user), "name"):
		contact_doc = frappe.get_doc("Contact", contact)
		if customer := _get_portal_customer(contact_doc):
			existing_values.update(customer.as_dict())
			if address := get_preferred_address("Customer", customer.name):
				address_doc = frappe.get_doc("Address", address)
				existing_values.update(address_doc.as_dict())

		existing_values.update(contact_doc.as_dict())

	meta = frappe.get_meta(context.doc_type)
	for field in meta.fields:
		if field.fieldname in existing_values:
			context.reference_doc[field.fieldname] = existing_values[field.fieldname]


def _get_portal_customer(contact):
	"""Return the Customer the session user is a portal user of, if any.

	A contact link alone is not enough: it can come from an import, a merge or a wrong
	manual entry, and would show another customer's data in the form.
	This never creates a customer, unlike `get_party()`.
	"""
	from webshop.webshop.shopping_cart.cart import _get_portal_party

	party = _get_portal_party(frappe.session.user, contact)
	if party and party.doctype == "Customer":
		return party


@frappe.whitelist(allow_guest=True)
def get_recurring_website_items():
	return frappe.get_all(
		"Website Item",
		filters={"published": 1, "is_recurring_item": 1},
		fields=["name", "short_description", "website_image", "web_item_name"],
	)
