import frappe

from frappe.utils import flt

from erpnext.selling.doctype.sales_order.sales_order import SalesOrder

from webshop.webshop.doctype.override_doctype.mode_of_payment import get_authorized_modes_of_payment

class WebshopSalesOrder(SalesOrder):
	def get_redirect_url(self, shopping_cart_settings):
		if (
			shopping_cart_settings.authorized_modes_of_payment
			and not shopping_cart_settings.no_payment_gateway
			and (flt(self.rounded_total or self.grand_total) - flt(self.advance_paid))
			> 0.0
		):
			from erpnext.accounts.doctype.payment_request.payment_request import make_payment_request
			if existing_pr := frappe.db.exists("Payment Request", dict(reference_doctype=self.doctype, reference_name=self.name, docstatus=1)):
				pr = frappe.get_doc("Payment Request", existing_pr)
			else:
				pr = make_payment_request(
					dn=self.name,
					dt=self.doctype,
					submit_doc=1,
					order_type="Shopping Cart",
					return_doc=1,
				)

			# A first-time buyer has no saved mode of payment, so the request has no gateway nor link.
			# The payment page lets them pick an online mode, and skips the choice when there is one.
			if not (pr.payment_url or pr.mode_of_payment) and get_authorized_modes_of_payment(self.company):
				pr.set_payment_url()
			return pr.payment_url
