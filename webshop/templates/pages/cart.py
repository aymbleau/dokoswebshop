# Copyright (c) 2021, Frappe Technologies Pvt. Ltd. and Contributors
# License: GNU General Public License v3. See license.txt

no_cache = 1

import frappe

from webshop.webshop.shopping_cart.cart import get_cart_quotation


def get_context(context):
	context.no_cache = 1
	context.body_class = "product-page"
	context.update(get_cart_quotation())


@frappe.whitelist(allow_guest=True)
def get_availabilities_for_cart(item: str, start, end, uom: str | None = None):
	from bookings.bookings.doctype.resource_booking.resource_booking import get_availabilities

	resource = frappe.db.get_value(
		"Booking Resource",
		{"item": item},
		["published", "disabled", "calendar_display"],
		as_dict=True,
	)
	if not (resource and resource.published and not resource.disabled):
		return frappe.throw(frappe._("Unavailable"))

	# Check that the item is bookable and not hidden to Guest
	if (
		frappe.session.user == "Guest"
		and resource.calendar_display == "Only show calendar to logged in users"
	):
		return []
	return get_availabilities(item=item, start=start, end=end, uom=uom)
