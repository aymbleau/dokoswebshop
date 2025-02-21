from contextlib import contextmanager
import datetime
from urllib.parse import unquote

import frappe
from frappe.model.document import Document

def _get_venue_settings_controller():
	with venue_settings_import_guard():
		from erpnext.venue.doctype.venue_settings.venue_settings import VenueSettings

	return VenueSettings

from webshop.webshop.doctype.override_doctype.setup_custom_fields import (  # noqa: E402
	multicompany_create_custom_fields,
	multicompany_delete_custom_fields,
)

@contextmanager
def venue_settings_import_guard():
	try:
		yield
	except ImportError:
		return Document


class WebshopVenueSettings(_get_venue_settings_controller()):
	## Hooks
	def validate(self):
		# check that all selected companies are unique in the cart_settings_overrides,
		# even if disabled to avoid mistakes
		unique_companies = set()
		for override in self.cart_settings_overrides:
			if override.company in unique_companies:
				frappe.throw(
					frappe._("Company {0} is used more than once in the cart settings overrides").format(
						override.company
					)
				)
			unique_companies.add(override.company)

		if self.enable_multi_companies and not unique_companies:
			frappe.throw(frappe._("You must select at least one company in the cart settings overrides"))

	def clear_cache(self):
		frappe.cache.delete_value("venue_settings_enable_multi_companies")
		return super().clear_cache()

	def on_update(self):
		old_doc = self.get_doc_before_save()
		did_change = False
		if old_doc:
			did_change = old_doc.enable_multi_companies != self.enable_multi_companies
		else:
			did_change = True
		if did_change:
			if self.enable_multi_companies:
				multicompany_create_custom_fields(self)
			else:
				multicompany_delete_custom_fields(self)

		self.configure_uom_conversions()

	## Type hints for fields
	enable_multi_companies: bool
	cart_settings_overrides: dict

	## Helpers
	def multicompany_is_company_allowed(self, company):
		if not self.enable_multi_companies:
			return True  # all companies are allowed if the feature is disabled

		for override in self.cart_settings_overrides:
			if override.company == company:
				# return override.enabled
				return True

		return False

	def multicompany_get_allowed_companies(self) -> list:
		return [override.company for override in self.cart_settings_overrides]

	def multicompany_get_dropdown(self, selected_company: str | None = None) -> list:
		selected_company = selected_company or self.multicompany_get_current_company()
		return [
			{
				"label": override.get("_label") or override.company,
				"value": override.company,
				"selected": override.company == selected_company,
			}
			for override in self.cart_settings_overrides
		]

	def multicompany_get_current_company(self):
		if self.enable_multi_companies:
			if company := multicompany_read_cookie(self):
				if self.multicompany_is_company_allowed(company):
					return company

	def multicompany_get_item_filter(self):
		NOT_ALLOWED = ["Venue Selected Company", "company", "=", ""]
		if self.enable_multi_companies:
			if company := self.multicompany_get_current_company():
				return ["Venue Selected Company", "company", "=", company]
			return NOT_ALLOWED
		return None

	def multicompany_get_item_filter_for_company(self, for_company=None):
		NOT_ALLOWED = ["Venue Selected Company", "company", "=", ""]
		if self.enable_multi_companies:
			if self.multicompany_is_company_allowed(for_company):
				return ["Venue Selected Company", "company", "=", for_company]
			return NOT_ALLOWED
		return None


MULTICOMPANY_COOKIE_NAME = "company"
MULTICOMPANY_FLAG_NAME = "multicompany_current_company"
MULTICOMPANY_CONTEXT_DROPDOWN = "multicompany_dropdown"
MULTICOMPANY_CONTEXT_CURRENT_COMPANY = "multicompany_current"


def multicompany_read_cookie(venue_settings=None):
	return multicompany_read_and_update_cookie(venue_settings)


def multicompany_read_and_update_cookie(venue_settings: VenueSettings | None = None):
	cached = frappe.flags.get(MULTICOMPANY_FLAG_NAME, 0)
	if cached != 0:
		return cached

	venue_settings: VenueSettings = venue_settings or frappe.get_single("Venue Settings")

	if not venue_settings.enable_multi_companies:
		multicompany_clear_cookie()  # clear the cookie + set cache
		return None

	# Read the selected company from the query string parameters
	# to overwrite the cookie "company" (MULTICOMPANY_COOKIE_NAME)
	# if valid.
	from_query = frappe.form_dict.get("selected_company", None)
	if from_query:
		is_valid = venue_settings.multicompany_is_company_allowed(from_query)
		if is_valid:
			multicompany_write_cookie(from_query)  # overwrite the cookie
			return from_query
		else:
			frappe.local.flags.redirect_location = "/"
			raise frappe.Redirect
	elif from_query == "":
		# front-end wants to clear of the cookie
		multicompany_clear_cookie()  # clear the cookie + set cache
		return None

	try:
		from_cookie = frappe.request.cookies.get(MULTICOMPANY_COOKIE_NAME, None)
		from_cookie = unquote(from_cookie) if from_cookie else None
		if venue_settings.multicompany_is_company_allowed(from_cookie):
			multicompany_write_cookie(from_cookie)  # refresh the cookie
			return from_cookie
	except RuntimeError:
		# frappe.request is not available in some contexts
		multicompany_clear_cookie()  # clear the cookie
		return None

	multicompany_clear_cookie()  # fallback: clear the cookie
	return None


def multicompany_write_cookie(value):
	frappe.flags[MULTICOMPANY_FLAG_NAME] = value
	if hasattr(frappe.local, "cookie_manager"):
		expires = datetime.datetime.now() + datetime.timedelta(days=14)
		frappe.local.cookie_manager.set_cookie(MULTICOMPANY_COOKIE_NAME, value, expires=expires)


def multicompany_clear_cookie():
	frappe.flags[MULTICOMPANY_FLAG_NAME] = None
	if hasattr(frappe.local, "cookie_manager"):
		frappe.local.cookie_manager.delete_cookie(MULTICOMPANY_COOKIE_NAME)


def update_website_context(context):
	if not frappe.db.get_single_value("Venue Settings", "enable_multi_companies"):
		return

	venue_settings: VenueSettings = frappe.get_single("Venue Settings")

	if not venue_settings.enable_multi_companies:
		return

	# Get the company from the cookie, which is likely a valid company (or None)
	company = venue_settings.multicompany_get_current_company()  # str | None

	# Update context to include the list of all the allowed companies,
	context[MULTICOMPANY_CONTEXT_CURRENT_COMPANY] = company
	context[MULTICOMPANY_CONTEXT_DROPDOWN] = venue_settings.multicompany_get_dropdown(company)

	if context["top_bar_items"]:
		# Filter out top bar items that route to excluded item groups

		# If the cookie is invalid, then `company` will be None
		# which means that the JOIN will happen on VSC.company == None,
		# which is always false (as VSC.company is a mandatory field),
		# so all item group routes will be excluded in the end (correct behavior).

		ItemGroup = frappe.qb.DocType("Item Group")
		VSC = frappe.qb.DocType("Venue Selected Company")
		query = (
			frappe.qb.from_(ItemGroup)
			.select(ItemGroup.route, VSC.company.isnotnull().as_("allowed"))
			.left_join(VSC)
			.on(
				# basic join on child table
				(VSC.parenttype == "Item Group")
				& (VSC.parent == ItemGroup.name)
				# additional join condition:
				# if the company matches, include the row, else the row/company NULL (important!)
				& (VSC.company == company)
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
