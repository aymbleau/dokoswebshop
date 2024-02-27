from typing import TYPE_CHECKING

import frappe
from frappe.utils import add_to_date, cint, getdate

from webshop.webshop.shopping_cart.cart import update_cart

if TYPE_CHECKING:
	from webshop.webshop.doctype.website_item.website_item import WebsiteItem


@frappe.whitelist()
def book_new_slot(
	web_item: str,
	start: str,
	end: str,
	uom: str,
	with_credits=False,
	skip_cart=0,
	all_day=0,
	count=1,
	quantity=1,
	add_to_cart=False,
	**kwargs
):
	count = cint(count) or 1
	quantity = cint(quantity) or 1

	try:
		website_item: "WebsiteItem" = frappe.get_doc("Website Item", web_item)  # type: ignore

		if not website_item.published:
			frappe.throw(frappe._("Not Published"))

		status = "In cart"
		if skip_cart:
			# Frontend wants to skip cart
			if website_item.can_skip_cart():
				# ...and is allowed to.
				status = "Confirmed"
				add_to_cart = False

		params = {
			"doctype": "Item Booking",
			"item": website_item.item_code,
			"starts_on": start,
			"ends_on": end,
			"user": frappe.session.user,
			"status": status,
			"all_day": all_day,
			"uom": uom,
			"sync_with_google_calendar": frappe.db.get_single_value(
				"Venue Settings", "sync_with_google_calendar"
			),
			"deduct_booking_credits": with_credits,
		}

		doc = frappe.get_doc(params)
		doc.insert(ignore_permissions=True)

		if add_to_cart:
			update_cart(website_item.item_code, count * quantity, uom=uom, booking=doc.name)
		return doc.name
	except Exception:
		if frappe.conf.developer_mode:
			raise

		frappe.log_error()
		frappe.throw(frappe._("New item booking error"))


# @frappe.whitelist()
# def is_slot_available(web_item: str, start: str, end: str, all_day=0, **kwargs):
# 	website_item: "WebsiteItem" = frappe.get_doc("Website Item", web_item)  # type: ignore

# 	if not website_item.published:
# 		frappe.throw(frappe._("Not Published"))

# 	ib: "ItemBooking" = frappe.new_doc("Item Booking")  # type: ignore
# 	ib.item = website_item.item_code
# 	ib.starts_on = start
# 	ib.ends_on = end
# 	ib.all_day = all_day

# 	try:
# 		ib.check_overlaps()
# 	except frappe.ValidationError:
# 		return False
# 	return True


@frappe.whitelist()
def book_long_slot(
	web_item: str,
	start_date: str,
	uom: str,
	count: int = 1,
	quantity: int = 1,
	add_to_cart=False,
):
	count = cint(count) or 1
	quantity = cint(quantity) or 1

	if uom != frappe.db.get_single_value("Venue Settings", "month_uom"):
		frappe.throw(frappe._("Invalid UOM"))

	# Ensure start of period
	start = getdate(start_date)
	if not start:
		frappe.throw(frappe._("Invalid Start Date"))

	start = start.replace(day=1)
	end = add_to_date(start, months=count)
	end = add_to_date(end, days=-1)

	return book_new_slot(
		web_item=web_item,
		start=start.isoformat(),
		end=end.isoformat(),
		uom=uom,
		count=count,
		quantity=quantity,
		add_to_cart=add_to_cart,
		all_day=1,
	)
