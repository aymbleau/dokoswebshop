import frappe

# The first release whose cart ran its writes as Administrator, so no older document is touched
ADMINISTRATOR_CART_SINCE = "2026-09-15"


def execute():
	"""Give cart Quotations and Sales Orders back to the shopper who placed them.

	Since webshop ran cart writes as Administrator, every cart document was created with
	Administrator as owner, which hid them from members' order lists in the portal.
	`contact_email` is always the shopper on a cart document. `modified` is left untouched.
	"""
	user = frappe.qb.DocType("User")
	shoppers = (
		frappe.qb.from_(user)
		.select(user.name)
		.where((user.enabled == 1) & user.name.notin(["Administrator", "Guest"]))
	)

	for doctype in ("Quotation", "Sales Order"):
		doc = frappe.qb.DocType(doctype)
		(
			frappe.qb.update(doc)
			.set(doc.owner, doc.contact_email)
			.where(
				(doc.order_type == "Shopping Cart")
				& (doc.owner == "Administrator")
				& (doc.creation >= ADMINISTRATOR_CART_SINCE)
				& doc.contact_email.isin(shoppers)
			)
		).run()
