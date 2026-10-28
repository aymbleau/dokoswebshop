import frappe

DOCTYPE = "Venue Registration Form"
WEB_FORM = "venue-registration-form"


def execute():
	"""Remove the deprecated venue registration web form and its doctype.

	Customers, contacts, addresses, users and sales orders created by the form are not touched.
	"""
	frappe.delete_doc("Web Form", WEB_FORM, ignore_missing=True, force=True)

	frappe.db.delete("Custom DocPerm", {"parent": DOCTYPE})
	frappe.db.delete("Property Setter", {"doc_type": DOCTYPE})
	frappe.db.delete("Custom Field", {"dt": DOCTYPE})
	frappe.delete_doc("DocType", DOCTYPE, ignore_missing=True, force=True)

	# delete_doc removes the DocType record, not its table.
	frappe.db.sql_ddl(f"DROP TABLE IF EXISTS `tab{DOCTYPE}`")
