# Copyright (c) 2015, Frappe Technologies Pvt. Ltd. and Contributors
# License: GNU General Public License v3. See license.txt

from contextlib import contextmanager
from typing import Literal
from urllib.parse import quote

import frappe
import frappe.defaults
from erpnext.accounts.utils import get_account_name
from frappe import _, throw
from frappe.contacts.doctype.address.address import get_address_display, get_condensed_address
from frappe.contacts.doctype.contact.contact import get_contact_name
from frappe.utils import cint, cstr, flt, get_fullname
from frappe.utils.nestedset import get_root_of

from webshop.webshop.doctype.webshop_settings.webshop_settings import get_shopping_cart_settings
from webshop.webshop.utils.product import get_web_item_qty_in_stock


class WebsitePriceListMissingError(frappe.ValidationError):
	pass


@contextmanager
def system_permissions():
	"""Run cart writes with system permissions.

	The cart is edited by website users, who have no read access on Item, Account
	and the like. erpnext checks those while pricing and validating the Quotation,
	so only the party lookups may run as the website user.

	`frappe.set_user` can't be used here, as it also resets `form_dict`,
	`session.data` and `session.sid`. So swap the user along with the caches that
	are scoped to it, and put the previous ones back afterwards.
	"""
	user = frappe.session.user
	user_perms = frappe.local.user_perms
	new_doc_templates = frappe.local.new_doc_templates
	# @dokos: remembered for keep_shopper_as_owner; a nested call must not overwrite it with Administrator
	cart_shopper = frappe.flags.cart_shopper

	frappe.session.user = "Administrator"
	frappe.local.user_perms = None
	frappe.local.new_doc_templates = {}
	frappe.flags.cart_shopper = cart_shopper or user  # @dokos: see above
	try:
		yield
	finally:
		frappe.session.user = user
		frappe.local.user_perms = user_perms
		frappe.local.new_doc_templates = new_doc_templates
		frappe.flags.cart_shopper = cart_shopper  # @dokos: see above


# @dokos: system_permissions() would otherwise make Administrator the owner of every cart
# Quotation and Sales Order, and the bookings portal lists a member's orders by owner
def keep_shopper_as_owner(doc, method=None):
	if frappe.flags.cart_shopper:
		doc.owner = frappe.flags.cart_shopper


def set_cart_count(quotation=None):
	if cint(get_shopping_cart_settings().enabled):
		if not quotation:
			quotation = _get_cart_quotation()
		cart_count = cstr(cint(quotation.get("total_qty")))

		if hasattr(frappe.local, "cookie_manager"):
			frappe.local.cookie_manager.set_cookie("cart_count", cart_count)


@frappe.whitelist()
def get_cart_quotation(doc=None):
	party = get_party()

	if not doc:
		quotation = _get_cart_quotation(party)
		doc = quotation
		set_cart_count(quotation)

	addresses = get_address_docs(party=party)

	if not doc.customer_address and addresses:
		update_cart_address("billing", addresses[0].name, no_render=True)

	route = get_current_route()
	shipping_rules = get_shipping_rules(doc)
	decorated_doc = decorate_quotation_doc(doc)
	cart_settings = get_shopping_cart_settings()

	context = frappe._dict(
		{
			"route": route,
			"doc": decorated_doc,
			"shipping_addresses": get_shipping_addresses(party, doc),
			"billing_addresses": get_billing_addresses(party, doc),
			"cart_settings": cart_settings,
			"shipping_rules": shipping_rules,
			"link_title_doctypes": frappe.boot.get_link_title_doctypes(),
			"shipping_estimates": [],
			"cart_address_fields": [],
			"allow_checkout_with_shipping": can_checkout_with_shipping(
				route, doc, cart_settings, shipping_rules
			),
			"allow_checkout_without_shipping": can_checkout_without_shipping(
				route, decorated_doc, cart_settings
			),
			"allow_placing_order": is_allowed_to_place_order(route, decorated_doc, cart_settings),
		}
	)

	if route == "checkout":
		add_context_for_checkout(doc, context)

	if route == "cart":
		if any(item.is_free_item and item.resource_booking for item in doc.items):
			from bookings.bookings.doctype.booking_credit.booking_credit import get_balance
			from bookings.bookings.utils.customer import get_customer

			context["credits_balance"] = get_balance(get_customer())

	add_context_for_custom_blocks(doc, route, context)

	for hook in frappe.get_hooks("override_cart_quotation_context"):
		frappe.get_attr(hook)(context)

	return context


def can_checkout_with_shipping(route, doc, cart_settings, shipping_rules):
	"""
	Changes the text for the checkout button on cart page if there are
	shipping rules associated with this quotation and checkout is enabled.

	Button text is `Proceed to checkout / shipping`
	"""
	return route == "cart" and cart_settings.enable_checkout and shipping_rules


def can_checkout_without_shipping(route, doc, cart_settings):
	"""
	Changes the text for the checkout button on cart page if there are no
	shipping rules associated with this quotation.
	If checkout is not enabled, this button is still shown and user can ask
	for a quotation.
	If the cart total is 0, user is still redirected to the last page
	to chose its billing/delivery address.

	Button text is `Proceed to checkout`
	"""
	return route == "cart" and not all(item.is_free_item for item in doc.items)


def is_allowed_to_place_order(route, doc, cart_settings):
	"""
	Changes the text for the checkout button on checkout page if checkout is enabled
	or all items are free items.

	If all items are free items the button text is `Validate your selection`
	Else, on the checkout page, if the cart is enabled, the button text is `Place Order`
	"""
	return (route == "checkout" and cart_settings.enable_checkout) or all(
		item.is_free_item for item in doc.items
	)


def add_context_for_custom_blocks(doc, route, context):
	custom_blocks = context["cart_settings"].get("custom_cart_blocks") or []
	custom_blocks_by_position: dict[str, list] = {}

	for block in custom_blocks:
		if route == "cart" and not block.get("show_on_cart"):
			continue
		if route == "checkout" and not block.get("show_on_checkout"):
			continue

		template = block.get("web_template")
		values = block.get("web_template_values") or {}
		values = frappe.parse_json(values)
		values["doc"] = doc

		instanced_block = {
			"position": block.get("position") or "Last",
			"show_on_cart": block.get("show_on_cart") or False,
			"show_on_checkout": block.get("show_on_checkout") or False,
			"css_class": block.get("css_class") or "",
			"template": template,
			"values": values,
			"add_top_padding": 0,
			"add_bottom_padding": 0,
			"add_container": 0,
		}

		block_position = str(instanced_block.get("position"))
		if block_position not in custom_blocks_by_position:
			custom_blocks_by_position[block_position] = []
		custom_blocks_by_position[block_position].append(instanced_block)

	context["custom_cart_blocks"] = custom_blocks_by_position


def add_context_for_checkout(doc, context):
	context["cart_address_fields"] = get_custom_address_fields(context["cart_settings"])
	context["charges_saved_payment_method"] = charges_saved_payment_method(doc)

	if shipping_rules := context["shipping_rules"]:
		context["shipping_estimates"] = get_estimates_for_shipping(doc, shipping_rules)

	if doc.shipping_rule:
		context["available_pickup_locations"] = [
			{
				"value": address_name,
				"label": get_condensed_address(frappe.get_doc("Address", address_name)),
				**({"selected": True} if address_name == doc.shipping_address_name else {}),
			}
			for address_name in frappe.get_all(
				"Pick-up Location",
				pluck="address_name",
				filters={
					"enabled": 1,
					"parent": doc.shipping_rule,
					"parenttype": "Shipping Rule",
				},
			)
		]


# @dokos: a subscription order charges the customer's saved payment method with no payment page,
# so the checkout has to say so before they place it
def charges_saved_payment_method(doc) -> bool:
	return bool(
		doc.quotation_to == "Customer"
		and flt(doc.grand_total) > 0
		and doc.recurrence_period
		and frappe.db.exists(
			"Payment Gateways References",
			{"parenttype": "Customer", "parent": doc.party_name, "payment_method_id": ["is", "set"]},
		)
	)


def get_current_route() -> Literal["cart", "checkout"]:
	"""Custom logic to infer the current route from the request @dokos"""
	route = ""
	if hasattr(frappe.local, "request"):
		route = frappe.local.request.path.strip("/ ")
		if route == "login":
			# frappe.call from the website
			route = ""
		if not route:
			route = frappe.local.request.environ.get("HTTP_REFERER")
			route = route.split("/")[-1] if route else None

	if route != "cart" and route != "checkout":
		route = "cart"
	return route


def get_filtered_addresses(
	address_type: "Literal['Shipping', 'Billing']",
	address_key: "Literal['shipping_address_name', 'customer_address']",
	party=None,
	doc=None,
):
	# Retrieve the addresses for the given party
	if not party:
		party = get_party()
	addresses = get_address_docs(party=party)

	# Append the selected address if it's not in the list already
	selected_address = None
	selected_address_name = doc.get(address_key) if doc else None
	if selected_address_name:
		selected_address = next((x for x in addresses if x.name == selected_address_name), None)
		if not selected_address:
			selected_address = frappe.get_doc("Address", selected_address_name)
			selected_address.display = get_address_display(selected_address.as_dict())
			addresses.append(selected_address)

	for a in addresses:
		if a == selected_address or (not a.disabled and a.address_type == address_type):
			yield {"name": a.name, "title": a.address_title, "display": a.display}


@frappe.whitelist()
def get_shipping_addresses(party=None, doc=None):
	return list(get_filtered_addresses("Shipping", "shipping_address_name", party, doc))


@frappe.whitelist()
def get_billing_addresses(party=None, doc=None):
	return list(get_filtered_addresses("Billing", "customer_address", party, doc))


@frappe.whitelist()
def place_order(quotation_name=None):
	if quotation_name:
		quotation = frappe.get_doc("Quotation", quotation_name)
	else:
		quotation = _get_cart_quotation()

	cart_settings = get_shopping_cart_settings()  # ["company", "allow_items_not_in_stock"]

	quotation.company = cart_settings.company

	validate_shipping_rule(quotation, cart_settings, throw_exception=True)

	quotation.flags.ignore_permissions = True
	with system_permissions():
		quotation.submit()

	if quotation.quotation_to == "Lead" and quotation.party_name:
		# company used to create customer accounts
		frappe.defaults.set_user_default("company", quotation.company)

	if not (quotation.shipping_address_name or quotation.customer_address):
		frappe.throw(_("Set Shipping Address or Billing Address"))

	from erpnext.selling.doctype.quotation.quotation import _make_sales_order

	with system_permissions():
		sales_order = frappe.get_doc(_make_sales_order(quotation.name, ignore_permissions=True))
	sales_order.payment_schedule = []

	if not cint(cart_settings.allow_items_not_in_stock):
		for item in sales_order.get("items"):
			item.warehouse = frappe.db.get_value(
				"Website Item", {"item_code": item.item_code}, "website_warehouse"
			)
			is_stock_item = frappe.db.get_value("Item", item.item_code, "is_stock_item")

			if is_stock_item:
				item_stock = get_web_item_qty_in_stock(item.item_code, "website_warehouse")
				if not cint(item_stock.in_stock):
					throw(_("{0} Not in Stock").format(item.item_code))
				if item.qty > item_stock.stock_qty:
					throw(_("Only {0} in Stock for item {1}").format(item_stock.stock_qty, item.item_code))

	sales_order.flags.ignore_permissions = True
	with system_permissions():
		sales_order.insert()
		sales_order.submit()

	if hasattr(frappe.local, "cookie_manager"):
		frappe.local.cookie_manager.delete_cookie("cart_count")

	sales_order.flags.placed_from_cart = True  # @dokos
	return (
		sales_order.run_method("get_redirect_url", shopping_cart_settings=cart_settings)
		or f"/orders/{quote(sales_order.name)}"
	)


@frappe.whitelist()
def request_for_quotation():
	quotation = _get_cart_quotation()
	quotation.flags.ignore_permissions = True

	with system_permissions():
		if get_shopping_cart_settings().save_quotations_as_draft:
			quotation.save()
		else:
			quotation.submit()

	return quotation.name


@frappe.whitelist()
def update_cart(
	item_code,
	qty,
	additional_notes=None,
	with_items=False,
	uom=None,
	booking=None,
	event_registration=None,
	recurrence_period=None,
):
	quotation = _get_cart_quotation()

	request_args = {
		"item_code": item_code,
		"qty": qty,
		"additional_notes": additional_notes,
		"with_items": with_items,
		"uom": uom,
		"booking": booking,
		"event_registration": event_registration,
		"recurrence_period": recurrence_period,
	}

	empty_card = False
	qty = flt(qty)

	if qty == 0:
		if booking:
			quotation_items = quotation.get("items", filters={"resource_booking": ["!=", booking]})
			was_in_cart = bool(quotation.get("items", filters={"resource_booking": booking}))
			if not was_in_cart:
				vals = frappe.db.get_value("Resource Booking", booking, ["status", "user"])
				if vals == ("In cart", frappe.session.user):
					frappe.delete_doc("Resource Booking", booking, ignore_permissions=True, force=True)
		elif event_registration:
			quotation_items = quotation.get(
				"items", filters={"event_registration": ["!=", event_registration]}
			)
		else:
			quotation_items = quotation.get("items", filters={"item_code": ["!=", item_code]})
			quotation_items += quotation.get(
				"items", filters={"item_code": ["=", item_code], "resource_booking": ["!=", None]}
			)

		for hook in frappe.get_hooks("on_cart_item_removal"):
			frappe.get_attr(hook)(quotation, quotation_items, request_args)

		if quotation_items:
			quotation.set("items", quotation_items)
		else:
			empty_card = True

	else:
		filters = {}
		_keys = {
			"item_code": item_code,
			"uom": uom,
			"resource_booking": booking,
			"event_registration": event_registration,
		}
		for key in _keys:
			if _keys[key]:
				filters.update({key: _keys[key]})

		warehouse = frappe.get_cached_value("Website Item", {"item_code": item_code}, "website_warehouse")

		quotation_items = quotation.get("items", filters)
		if not quotation_items:
			quotation.append(
				"items",
				{
					"doctype": "Quotation Item",
					"item_code": item_code,
					"qty": qty,
					"additional_notes": additional_notes,
					"uom": uom,
					"resource_booking": booking,
					"warehouse": warehouse,
				},
			)
		else:
			quotation_items[0].qty = qty
			quotation_items[0].additional_notes = additional_notes
			quotation_items[0].warehouse = warehouse
			if uom:
				quotation_items[0].uom = uom

		for hook in frappe.get_hooks("on_cart_item_update"):
			frappe.get_attr(hook)(quotation, quotation_items, request_args)

		if recurrence_period and recurrence_period != "None":
			quotation.recurrence_period = recurrence_period

	apply_cart_settings(quotation=quotation)

	quotation.flags.ignore_permissions = True
	quotation.payment_schedule = []
	with system_permissions():
		if not empty_card:
			quotation.save()
		else:
			quotation.delete()
			quotation = None

	set_cart_count(quotation)

	if cint(with_items):
		return render_quotation(get_cart_quotation(quotation))
	else:
		return {"name": quotation.name} if quotation else {}


def render_quotation(context=None):
	if not context:
		context = get_cart_quotation()

	out = {
		"summary": frappe.render_template("templates/includes/cart/cart_summary.html", context),
		"available_pickup_locations": context.get("available_pickup_locations"),
		"_render": True,
	}

	route = context.get("route")

	if route == "cart":
		out["items"] = frappe.render_template("templates/includes/cart/cart_items.html", context)
		out["total"] = frappe.render_template("templates/includes/cart/cart_items_total.html", context)

	if route == "checkout":
		out["cart_address"] = frappe.render_template("templates/includes/cart/cart_address.html", context)

	return out


@frappe.whitelist()
def add_new_address(doc):
	address = frappe.new_doc("Address")
	address.update(frappe.parse_json(doc))
	address.link_address()

	# Ensure the new address belongs to the current cart party. link_address() only
	# auto-links via the owner's Contact, which can be missing/incomplete for a brand-new
	# portal user, leaving the address unlinked and failing PartyValidator at checkout.
	party = get_party()
	if party and not address.has_link(party.doctype, party.name):
		address.append("links", {"link_doctype": party.doctype, "link_name": party.name})

	address.save(ignore_permissions=True)

	return address


@frappe.whitelist()
def get_customer_address():
	# This method is true if an address is already available or false if no address has been entered by the customer yet
	quotation = _get_cart_quotation()
	return quotation.get("customer_address")


@frappe.whitelist(allow_guest=True)
def create_lead_for_item_inquiry(lead, subject, message, item=None):
	lead = frappe.parse_json(lead)
	lead_doc = frappe.new_doc("Lead")
	for fieldname in ("lead_name", "company_name", "email_id", "phone"):
		lead_doc.set(fieldname, lead.get(fieldname))

	lead_doc.set("lead_owner", "")

	if not frappe.db.exists("Lead Source", "Product Inquiry"):
		frappe.get_doc({"doctype": "Lead Source", "source_name": "Product Inquiry"}).insert(
			ignore_permissions=True
		)

	lead_doc.set("source", "Product Inquiry")

	try:
		lead_doc.save(ignore_permissions=True)
	except frappe.exceptions.DuplicateEntryError:
		frappe.clear_messages()
		lead_doc = frappe.get_doc("Lead", {"email_id": lead["email_id"]})

	item_code_and_name = ""
	if item:
		item_name = frappe.db.get_value("Item", item, "item_name")
		item_code_and_name = f"<h6>{_('Item')}: {item_name or ''} ({item})</h6>"

	lead_doc.add_comment(
		"Comment",
		text=f"""
		<div>
			<h5>{subject}</h5>
			{item_code_and_name}
			<p>{message}</p>
		</div>
	""",
	)

	return lead_doc


@frappe.whitelist()
def get_terms_and_conditions(terms_name):
	return frappe.db.get_value("Terms and Conditions", terms_name, "terms")


@frappe.whitelist()
def update_cart_address(
	address_type,
	address_name=None,
	billing_address_is_same_as_shipping_address: str = "0",
	no_render=False,
):
	if not address_name:
		frappe.throw(_("Please select a {0} address.").format(_(cstr(address_type).title())))

	billing_address_is_same_as_shipping_address = cint(billing_address_is_same_as_shipping_address)

	quotation = _get_cart_quotation()
	address_doc = frappe.get_doc("Address", address_name).as_dict()
	address_display = get_address_display(address_doc)

	shipping_addresses = get_shipping_addresses()
	billing_addresses = get_billing_addresses()

	if address_type.lower() == "billing":
		quotation.customer_address = address_name
		quotation.address_display = address_display
		quotation.shipping_address_name = quotation.shipping_address_name or address_name
		address_doc = next((doc for doc in shipping_addresses if doc["name"] == address_name), None)
	elif address_type.lower() == "shipping":
		quotation.shipping_address_name = address_name
		quotation.shipping_address = address_display
		quotation.customer_address = quotation.customer_address or address_name
		address_doc = next((doc for doc in billing_addresses if doc["name"] == address_name), None)

	if billing_address_is_same_as_shipping_address:
		quotation.customer_address = quotation.shipping_address_name = address_name
		quotation.address_display = quotation.shipping_address = address_display

	if not validate_shipping_rule(quotation, throw_exception=False):
		quotation.shipping_rule = None

	apply_cart_settings(quotation=quotation)

	quotation.flags.ignore_permissions = True
	with system_permissions():
		quotation.save()

	if not no_render:
		return render_quotation(get_cart_quotation(quotation))


def guess_territory():
	territory = None
	geoip_country = frappe.session.get("session_country")
	if geoip_country:
		territory = frappe.db.get_value("Territory", geoip_country)

	return territory or get_root_of("Territory")


def decorate_quotation_doc(doc):
	for d in doc.get("items", []):
		item_code = d.item_code
		fields = ["web_item_name", "thumbnail", "website_image", "description", "route"]

		# Variant Item
		if not frappe.db.exists("Website Item", {"item_code": item_code}):
			variant_data = frappe.db.get_values(
				"Item",
				filters={"item_code": item_code},
				fieldname=["variant_of", "item_name", "image"],
				as_dict=True,
			)[0]
			item_code = variant_data.variant_of
			fields = fields[1:]
			d.web_item_name = variant_data.item_name

			if variant_data.image:  # get image from variant or template web item
				d.thumbnail = variant_data.image
				fields = fields[2:]

		d.update(frappe.db.get_value("Website Item", {"item_code": item_code}, fields, as_dict=True))
		website_warehouse = frappe.get_cached_value(
			"Website Item", {"item_code": item_code}, "website_warehouse"
		)
		d.warehouse = website_warehouse

	return doc


def _get_cart_quotation(party=None):
	"""Return the open Quotation of type "Shopping Cart" or make a new one"""
	if not party:
		party = get_party()

	cart_settings = get_shopping_cart_settings()

	quotation = frappe.get_all(
		"Quotation",
		fields=["name"],
		filters={
			"party_name": party.name,
			"contact_email": frappe.session.user,
			"order_type": "Shopping Cart",
			"company": cart_settings.company,  # E Commerce Settings -> overrides eventually (Booking Settings)
			"docstatus": 0,
		},
		order_by="modified desc",
		limit_page_length=1,
	)

	if quotation:
		qdoc = frappe.get_doc("Quotation", quotation[0].name)
	else:
		company = cart_settings.company
		qdoc = frappe.get_doc(
			{
				"doctype": "Quotation",
				"naming_series": cart_settings.quotation_series or "QTN-CART-",
				"quotation_to": party.doctype,
				"company": company,
				"order_type": "Shopping Cart",
				"status": "Draft",
				"docstatus": 0,
				"__islocal": 1,
				"party_name": party.name,
				"tc_name": frappe.db.get_value("Company", company, "default_selling_terms"),
			}
		)

		qdoc.contact_person = frappe.db.get_value("Contact", {"email_id": frappe.session.user})
		qdoc.contact_email = frappe.session.user

		qdoc.flags.ignore_permissions = True
		with system_permissions():
			qdoc.run_method("set_missing_values")
		apply_cart_settings(party, qdoc)

	return qdoc


def update_party(fullname, company_name=None, mobile_no=None, phone=None):
	party = get_party()

	party.customer_name = company_name or fullname
	party.customer_type = "Company" if company_name else "Individual"

	contact_name = frappe.db.get_value("Contact", {"email_id": frappe.session.user})
	contact = frappe.get_doc("Contact", contact_name)
	contact.first_name = fullname if party.customer_type == "Company" else contact.first_name
	contact.last_name = None if party.customer_type == "Company" else contact.last_name
	contact.customer_name = party.customer_name
	contact.mobile_no = mobile_no
	contact.phone = phone
	contact.flags.ignore_permissions = True
	contact.save()

	party_doc = frappe.get_doc(party.as_dict())
	party_doc.flags.ignore_permissions = True
	party_doc.save()

	qdoc = _get_cart_quotation(party)
	if not qdoc.get("__islocal"):
		qdoc.customer_name = company_name or fullname
		qdoc.flags.ignore_permissions = True
		with system_permissions():
			qdoc.run_method("set_missing_lead_customer_details")
			qdoc.save()


def apply_cart_settings(party=None, quotation=None):
	if not party:
		party = get_party()
	if not quotation:
		quotation = _get_cart_quotation(party)

	cart_settings = get_shopping_cart_settings()

	with system_permissions():
		set_price_list_and_rate(quotation, cart_settings)

		quotation.run_method("calculate_taxes_and_totals")

		set_taxes(quotation, cart_settings)

		_apply_shipping_rule(party, quotation, cart_settings)


def set_price_list_and_rate(quotation, cart_settings):
	"""set price list based on billing territory"""

	_set_price_list(cart_settings, quotation)

	# reset values
	quotation.price_list_currency = quotation.currency = quotation.plc_conversion_rate = (
		quotation.conversion_rate
	) = None
	for item in quotation.get("items"):
		item.price_list_rate = item.discount_percentage = item.rate = item.amount = None

	# refetch values
	quotation.run_method("set_price_list_and_item_details")

	if hasattr(frappe.local, "cookie_manager"):
		# set it in cookies for using in product page
		frappe.local.cookie_manager.set_cookie("selling_price_list", quotation.selling_price_list)


def _set_price_list(cart_settings, quotation=None):
	"""Set price list based on customer or shopping cart default"""
	from erpnext.accounts.party import get_default_price_list

	if quotation:
		party_name = quotation.get("party_name")
	else:
		# get_party() returns None when there is no resolvable party (e.g. the Administrator
		# session, which must never own a webshop party — see get_party). Display paths such as
		# product listing and price fetching still need to run, so fall back to the cart default.
		party = get_party()
		party_name = party.name if party else None
	selling_price_list = None

	# check if default customer price list exists
	if party_name and frappe.db.exists("Customer", party_name):
		selling_price_list = get_default_price_list(frappe.get_doc("Customer", party_name))

	# check default price list in shopping cart
	if not selling_price_list:
		selling_price_list = cart_settings.price_list

	if quotation:
		quotation.selling_price_list = selling_price_list

	return selling_price_list


def set_taxes(quotation, cart_settings):
	"""set taxes based on billing territory"""
	from erpnext.accounts.party import set_taxes

	customer_group = frappe.db.get_value("Customer", quotation.party_name, "customer_group")

	quotation.taxes_and_charges = set_taxes(
		quotation.party_name,
		"Customer",
		None,
		quotation.company,
		customer_group=customer_group,
		supplier_group=None,
		tax_category=quotation.tax_category,
		billing_address=quotation.customer_address,
		shipping_address=quotation.shipping_address_name,
		use_for_shopping_cart=1,
		doctype="Quotation",
	)

	# clear table
	quotation.set("taxes", [])

	# append taxes
	quotation.append_taxes_from_master()
	quotation.append_taxes_from_item_tax_template()


def get_party(user=None):
	"""Return the Customer (or Supplier) the user acts for on the portal.

	Only `portal_users` grants access. A contact link is a CRM relation and is never
	enough on its own: it may come from an import, a merge or a wrong manual entry.
	"""
	if not user:
		user = frappe.session.user

	# A booking organization must never represent the Administrator account: resolving the cart
	# under the Administrator session used to mint a Customer named get_fullname("Administrator")
	# and expose it to real users (see bookings#185).
	if user == "Administrator":
		return None

	contact_name = get_contact_name(user)

	if contact_name:
		contact = frappe.get_doc("Contact", contact_name)
	else:
		contact = frappe.new_doc("Contact")
		first_name, last_name = frappe.db.get_value("User", user, ["first_name", "last_name"])
		contact.update({"first_name": first_name, "last_name": last_name})
		contact.insert(ignore_permissions=True)
	cart_settings = get_shopping_cart_settings()

	# debtors_account = "" # @dokos
	# if cart_settings.enable_checkout: # @dokos
	# 	debtors_account = get_debtors_account(cart_settings) # @dokos

	if party := _get_portal_party(user, contact):
		return party

	if not frappe.db.exists("Portal User", {"user": user}):
		if not cart_settings.enabled:
			frappe.local.flags.redirect_location = "/contact"
			raise frappe.Redirect
		customer = frappe.new_doc("Customer")
		fullname = get_fullname(user)
		customer.update(
			{
				"customer_name": fullname,
				"customer_type": "Individual",
				"customer_group": cart_settings.default_customer_group,
				"territory": get_root_of("Territory"),
			}
		)

		customer.append("portal_users", {"user": user})

		if "Customer" not in frappe.get_roles():
			u = frappe.get_doc("User", user)
			u.append_roles("Customer")
			u.save(ignore_permissions=True)

		# Use default company debtor account
		# if debtors_account: #@dokos
		# 	customer.update({"accounts": [{"company": cart_settings.company, "account": debtors_account}]}) #@dokos

		customer.flags.ignore_mandatory = True
		customer.insert(ignore_permissions=True)
		if contact:
			contact.reload()  # Avoid timestamp mismatch error
			# Keep the other addresses of a contact that already existed.
			if not contact.get("email_ids", {"email_id": user}):
				contact.append("email_ids", {"email_id": user, "is_primary": 1})
			contact.append("links", dict(link_doctype="Customer", link_name=customer.name))
			contact.flags.ignore_mandatory = True
			contact.save(ignore_permissions=True)

		return customer


def _get_portal_party(user, contact):
	"""Return the party the user is a portal user of, preferring the session selection,
	then the parties linked to their contact, then any customer."""
	# The org switcher belongs to the session: never apply it to another user.
	if user == frappe.session.user and (forced_customer := _get_forced_customer()):
		return frappe.get_doc(*forced_customer)

	for link in contact.get("links") or []:
		if link.link_doctype in ("Customer", "Supplier") and _is_portal_user(
			user, link.link_doctype, link.link_name
		):
			return frappe.get_doc(link.link_doctype, link.link_name)

	customer = frappe.db.get_value("Portal User", {"user": user, "parenttype": "Customer"}, "parent")
	if customer and frappe.db.exists("Customer", customer):
		return frappe.get_doc("Customer", customer)


def _get_forced_customer():
	try:
		return _handle_multi_customer()  # @dokos
	except Exception:
		# No request context (console, background job): nothing was selected.
		return None


def _is_portal_user(user, party_doctype, party):
	return bool(frappe.db.exists("Portal User", {"parent": party, "parenttype": party_doctype, "user": user}))


def get_debtors_account(cart_settings):
	if not cart_settings.no_payment_gateway and not cart_settings.authorized_modes_of_payment:
		frappe.throw(_("Payment Gateway Account not set"), _("Mandatory"))

	payment_gateway_account_currency = frappe.db.get_value("Price List", cart_settings.price_list, "currency")

	account_name = _("Debtors ({0})").format(payment_gateway_account_currency)

	debtors_account_name = get_account_name(
		account_type="Receivable",
		root_type="Asset",
		is_group=0,
		account_currency=payment_gateway_account_currency,
		company=cart_settings.company,
	)

	if not debtors_account_name:
		# For a given currency and company, if no account was found,
		# then try to create it.

		parent_account = get_account_name(
			root_type="Asset",
			is_group=1,
			account_currency=payment_gateway_account_currency,
			company=cart_settings.company,
		)

		if not parent_account:
			frappe.throw(
				frappe._("Missing group for debtors account for company '{0}' and currency '{1}'").format(
					cart_settings.company, payment_gateway_account_currency
				)
			)

		debtors_account = frappe.get_doc(
			{
				"doctype": "Account",
				"account_type": "Receivable",
				"root_type": "Asset",
				"is_group": 0,
				"parent_account": parent_account,
				"account_name": account_name,
				"currency": payment_gateway_account_currency,
				"company": cart_settings.company,
			}
		).insert(ignore_permissions=True)

		return debtors_account.name

	else:
		return debtors_account_name


def get_address_docs(doctype=None, txt=None, filters=None, limit_start=0, limit_page_length=20, party=None):
	if not party:
		party = get_party()

	if not party:
		return []

	address_names = frappe.db.get_all(
		"Dynamic Link",
		fields=("parent"),
		filters=dict(parenttype="Address", link_doctype=party.doctype, link_name=party.name),
	)

	out = []

	for a in address_names:
		address = frappe.get_doc("Address", a.parent)
		address.display = get_address_display(address.as_dict())
		out.append(address)

	return out


@frappe.whitelist()
def apply_shipping_rule(shipping_rule):
	quotation = _get_cart_quotation()

	quotation.shipping_rule = shipping_rule
	ensure_addresses_are_valid(quotation)
	apply_cart_settings(quotation=quotation)

	quotation.flags.ignore_permissions = True
	with system_permissions():
		quotation.save()

	return render_quotation(get_cart_quotation(quotation))


def _apply_shipping_rule(party=None, quotation=None, cart_settings=None):
	if quotation.shipping_rule:
		quotation.run_method("apply_shipping_rule")
		quotation.run_method("calculate_taxes_and_totals")


def ensure_addresses_are_valid(quotation):
	"""Ensure that addresses are in the list of addresses for the customer"""
	shipping_addresses = [x["name"] for x in get_shipping_addresses()]
	if (
		shipping_addresses
		and quotation.shipping_address_name
		and quotation.shipping_address_name not in shipping_addresses
	):
		quotation.shipping_address_name = shipping_addresses[0]
	billing_addresses = [x["name"] for x in get_billing_addresses()]
	if (
		billing_addresses
		and quotation.customer_address
		and quotation.customer_address not in billing_addresses
	):
		quotation.customer_address = billing_addresses[0]


def get_shipping_rules(quotation=None):
	if not quotation:
		quotation = _get_cart_quotation()

	from erpnext.accounts.doctype.shipping_rule.shipping_rule import get_ecommerce_shipping_rules

	return get_ecommerce_shipping_rules(quotation)


def get_address_territory(address_name):
	"""Tries to match city, state and country of address to existing territory"""
	territory = None

	if address_name:
		address_fields = frappe.db.get_value("Address", address_name, ["city", "state", "country"])
		for value in address_fields:
			territory = frappe.db.get_value("Territory", value)
			if territory:
				break

	return territory


def show_terms(doc):
	return doc.tc_name


@frappe.whitelist(allow_guest=True)  # nosemgrep
def apply_coupon_code(applied_code: str, applied_referral_sales_partner: str | None = None):
	quotation = True

	if not applied_code:
		frappe.throw(_("Please enter a coupon code"))

	coupon_list = frappe.get_all("Coupon Code", filters={"coupon_code": applied_code})
	if not coupon_list:
		frappe.throw(_("Please enter a valid coupon code"))

	coupon_name = coupon_list[0].name

	from erpnext.accounts.doctype.pricing_rule.utils import validate_coupon_code

	quotation = _get_cart_quotation()
	# @dokos: a gift card belongs to one customer, check it against the cart's customer
	customer = quotation.party_name if quotation.quotation_to == "Customer" else None
	validate_coupon_code(coupon_name, customer)
	quotation.ignore_pricing_rule = 0
	quotation.coupon_code = coupon_name
	quotation.flags.ignore_permissions = True
	with system_permissions():
		quotation.save()

	if applied_referral_sales_partner:
		sales_partner_list = frappe.get_all(
			"Sales Partner", filters={"referral_code": applied_referral_sales_partner}
		)
		if sales_partner_list:
			sales_partner_name = sales_partner_list[0].name
			quotation.referral_sales_partner = sales_partner_name
			quotation.flags.ignore_permissions = True
			with system_permissions():
				quotation.save()

	return quotation


def get_estimates_for_shipping(quotation, shipping_rules: list[str]):
	"""Returns shipping estimates for given shipping rules"""

	from frappe.utils.data import fmt_money

	estimates = {}

	for shipping_rule in shipping_rules:
		shipping_amount = shipping_rule.get_shipping_amount(quotation)

		if shipping_amount == "not applicable":
			shipping_amount = "not applicable"
		elif shipping_amount == 0:
			shipping_amount = _("Free")
		elif isinstance(shipping_amount, (int, float)):
			shipping_amount = fmt_money(flt(shipping_amount), currency=quotation.currency)
		else:
			shipping_amount = None

		estimates[shipping_rule.name] = shipping_amount

	return estimates


def validate_shipping_rule(quotation, cart_settings=None, throw_exception=True) -> bool:
	shipping_rules = get_shipping_rules(quotation)

	if shipping_rules or quotation.shipping_rule:
		if not quotation.shipping_rule:
			if throw_exception:
				frappe.throw(_("Please select a shipping method"))
			return False

		shipping_rules_names = {shipping_rule.name for shipping_rule in shipping_rules}
		if not shipping_rules or quotation.shipping_rule not in shipping_rules_names:
			if throw_exception:
				apply_shipping_rule(None)
				frappe.db.commit()
				frappe.throw(_("The shipping method is no longer applicable"))
			return False

	return True


@frappe.whitelist()
def rerender_cart():
	return render_quotation()


@frappe.whitelist()
def get_custom_address_fields(cart_settings):
	"""Returns custom fields for the address form"""

	if not cart_settings.custom_address_form:
		return []

	fields = []
	for field in cart_settings.custom_address_form:
		if field.fieldtype == "Link":
			field.fieldtype = "Autocomplete"
			title_field = frappe.db.get_value("DocType", "Country", "title_field", cache=True)
			search = ["name as value", f"{title_field} as label"] if title_field else ["name as value"]
			field.options = []
			for d in frappe.get_list("Country", fields=search):
				if title_field:
					field.options.append({"value": d.value, "label": d.label})
				else:
					field.options.append(d.value)

			field.options = frappe.as_json(field.options)

		fields.append(field)

	return fields


def _handle_multi_customer():
	from urllib.parse import unquote

	party_doctype: str | None = None
	party: str | None = None

	if frappe.flags.shopping_cart_party:
		party_doctype, party = frappe.flags.shopping_cart_party
	elif customer := frappe.get_request_header("X-Webshop-Customer", ""):
		customer = unquote(customer)
		party_doctype, party = ("Customer", customer)
	elif customer := frappe.form_dict.get("webshop_customer"):
		party_doctype, party = "Customer", str(customer)
	elif customer := frappe.request.cookies.get("webshop_customer"):
		party_doctype, party = "Customer", unquote(customer)

	if not party_doctype or not party:
		return None

	if party_doctype == "Customer":
		frappe.local.cookie_manager.set_cookie("webshop_customer", party)

	if frappe.db.exists(
		"Portal User", {"parent": party, "parenttype": party_doctype, "user": frappe.session.user}
	):
		return (party_doctype, party)


@frappe.whitelist(allow_guest=True)
def remove_coupon_code():
	quotation = _get_cart_quotation()
	quotation.coupon_code = ""
	quotation.referral_sales_partner = ""
	quotation.flags.ignore_permissions = True

	# reset discount amount if coupon code is removed (on desk it is done in client side)
	# as we are enabling ignore_pricing_rule, so we also need to manually reset discount percentage
	quotation.discount_amount = 0
	quotation.additional_discount_percentage = 0
	quotation.ignore_pricing_rule = 1

	with system_permissions():
		quotation.save()

	return quotation
