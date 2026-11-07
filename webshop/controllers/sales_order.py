from urllib.parse import quote, urlencode

import frappe
from erpnext.selling.doctype.sales_order.sales_order import SalesOrder
from frappe.utils import flt

from webshop.webshop.doctype.override_doctype.mode_of_payment import get_authorized_modes_of_payment


class WebshopSalesOrder(SalesOrder):
	def get_redirect_url(self, shopping_cart_settings):
		if (
			shopping_cart_settings.authorized_modes_of_payment
			and not shopping_cart_settings.no_payment_gateway
			and (flt(self.rounded_total or self.grand_total) - flt(self.advance_paid)) > 0.0
		):
			from erpnext.accounts.doctype.payment_request.payment_request import make_payment_request

			if existing_pr := frappe.db.exists(
				"Payment Request", dict(reference_doctype=self.doctype, reference_name=self.name, docstatus=1)
			):
				pr = frappe.get_doc("Payment Request", existing_pr)
				if self.was_charged_while_placed(pr):
					return self.get_payment_success_url(shopping_cart_settings)
			else:
				pr = make_payment_request(
					dn=self.name,
					dt=self.doctype,
					submit_doc=1,
					order_type="Shopping Cart",
					return_doc=1,
				)

			# First-time buyers need a payment page to choose an online mode of payment.
			if not (pr.payment_url or pr.mode_of_payment) and get_authorized_modes_of_payment(self.company):
				pr.set_payment_url()
			return pr.payment_url

	def was_charged_while_placed(self, payment_request):
		"""A subscription charges the saved payment method while the cart order is submitted.

		Sending that customer to the payment page would ask them to pay a second time. Only right
		after placing the order does a reference prove the charge: later, opening the payment page
		also stores one. And only Stripe raises on a declined charge; Stancer stores a refused one.
		"""
		return bool(
			self.flags.placed_from_cart
			and self.subscription
			and payment_request.transaction_reference
			and frappe.db.get_value("Payment Gateway", payment_request.payment_gateway, "gateway_settings")
			== "Stripe Settings"
		)

	def get_payment_success_url(self, shopping_cart_settings):
		# Same pages as erpnext's PaymentRequest.on_payment_authorized sends a paying customer to
		if success_page := shopping_cart_settings.get("payment_success_url"):
			redirect_to = {"Orders": "/orders", "Invoices": "/invoices", "My Account": "/me"}.get(
				success_page, "/me"
			)
		else:
			redirect_to = f"/orders/{quote(self.name)}"
		return f"/payment-success?{urlencode({'redirect_to': redirect_to})}"
