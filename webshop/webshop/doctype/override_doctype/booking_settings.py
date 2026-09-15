from typing import TYPE_CHECKING

import frappe

if TYPE_CHECKING:
	# @dokos: BookingSettings comes from the dokos bookings app (multi-company portal)
	from bookings.bookings.doctype.booking_settings.booking_settings import BookingSettings

MULTICOMPANY_COOKIE_NAME = "company"
MULTICOMPANY_FLAG_NAME = "multicompany_current_company"
MULTICOMPANY_CONTEXT_DROPDOWN = "multicompany_dropdown"
MULTICOMPANY_CONTEXT_CURRENT_COMPANY = "multicompany_current"


def update_website_context(context):
	if not frappe.db.exists("DocType", "Booking Settings"):
		return

	if not frappe.db.get_single_value("Booking Settings", "enable_multi_companies"):
		return

	booking_settings: "BookingSettings" = frappe.get_single("Booking Settings")

	if not booking_settings.enable_multi_companies:
		return

	# Get the company from the cookie, which is likely a valid company (or None)
	company = booking_settings.multicompany_get_current_company()  # str | None

	# Update context to include the list of all the allowed companies,
	context[MULTICOMPANY_CONTEXT_CURRENT_COMPANY] = company
	context[MULTICOMPANY_CONTEXT_DROPDOWN] = booking_settings.multicompany_get_dropdown(company)

	if context["top_bar_items"]:
		# Filter out top bar items that route to excluded item groups

		# If the cookie is invalid, then `company` will be None
		# which means that the JOIN will happen on BSC.company == None,
		# which is always false (as BSC.company is a mandatory field),
		# so all item group routes will be excluded in the end (correct behavior).

		ItemGroup = frappe.qb.DocType("Item Group")
		BSC = frappe.qb.DocType("Booking Selected Company")
		query = (
			frappe.qb.from_(ItemGroup)
			.select(ItemGroup.route, BSC.company.isnotnull().as_("allowed"))
			.left_join(BSC)
			.on(
				# basic join on child table
				(BSC.parenttype == "Item Group")
				& (BSC.parent == ItemGroup.name)
				# additional join condition:
				# if the company matches, include the row, else the row/company NULL (important!)
				& (BSC.company == company)
			)
			.where(ItemGroup.show_in_website == 1)
		)

		excluded_routes = set()
		for res in query.run(as_dict=True):
			# assert res["route"], "Expected `route` to be non-empty, in results of query in webshop.shopping_cart.utils.update_website_context"
			if not res["allowed"] and res["route"]:  # note: avoid to exclude "/" by mistake
				route = res["route"]
				if not route.startswith("/"):
					route = "/" + route  # normalize
				excluded_routes.add(route)

		fixed_top_bar_items = []
		for item in context["top_bar_items"]:
			url = item.url or ""
			if not url.startswith("/"):
				url = "/" + url  # normalize
			if url in excluded_routes:
				continue
			fixed_top_bar_items.append(item)
		context["top_bar_items"] = fixed_top_bar_items
