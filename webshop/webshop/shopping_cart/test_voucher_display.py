import frappe
from erpnext.controllers.taxes_and_totals import calculate_taxes_and_totals

from webshop.tests.utils import WebshopTestSuite

MEMBER_CODE = "VOUCHERDISPLAY12"
COUPON_DOCUMENT_NAME = "Voucher display coupon"
ORDER_TAXES_TEMPLATE = "webshop/templates/includes/order/order_taxes.html"


class TestVoucherDisplay(WebshopTestSuite):
	def setUp(self):
		pricing_rule = frappe.get_doc(
			{
				"doctype": "Pricing Rule",
				"title": "Voucher display rule",
				"apply_on": "Transaction",
				"price_or_product_discount": "Price",
				"coupon_code_based": 1,
				"selling": 1,
				"rate_or_discount": "Discount Amount",
				"discount_amount": 12,
				"apply_discount_on": "Grand Total",
				"currency": "EUR",
				"company": "_Test Company",
			}
		).insert(ignore_permissions=True)
		self.coupon = frappe.get_doc(
			{
				"doctype": "Coupon Code",
				"coupon_name": COUPON_DOCUMENT_NAME,
				"coupon_code": MEMBER_CODE,
				"coupon_type": "Promotional",
				"pricing_rule": pricing_rule.name,
				"maximum_use": 1,
			}
		).insert(ignore_permissions=True)

	def discounted_document(self, doctype, apply_discount_on="Grand Total"):
		"""470 net at 20 % VAT with 12 off the grand total: 460 net + 92 VAT = 552."""
		document = frappe.get_doc(
			{
				"doctype": doctype,
				"company": "_Test Company",
				"currency": "EUR",
				"conversion_rate": 1,
				"plc_conversion_rate": 1,
				"apply_discount_on": apply_discount_on,
				"discount_amount": 12,
				"coupon_code": self.coupon.name,
				"items": [{"item_code": "_Test Item", "qty": 1, "rate": 470, "price_list_rate": 470}],
				"taxes": [
					{
						"charge_type": "On Net Total",
						"account_head": "_Test Account VAT - _TC",
						"description": "VAT 20%",
						"rate": 20,
					}
				],
			}
		)
		calculate_taxes_and_totals(document)
		return document

	def render(self, template, document):
		return frappe.render_template(
			template,
			{
				"doc": document,
				"cart_settings": frappe._dict(
					enable_checkout=1, show_price_in_quotation=1, show_apply_coupon_code_in_website=1
				),
			},
		)

	def assert_amounts_add_up(self, html):
		self.assertIn("460.00", html)
		self.assertIn("92.00", html)
		self.assertIn("552.00", html)
		self.assertNotIn("94.00", html)

	def test_cart_summary_shows_booked_vat_and_member_code(self):
		html = self.render(
			"templates/includes/cart/cart_payment_summary.html", self.discounted_document("Quotation")
		)
		self.assert_amounts_add_up(html)
		self.assertIn(MEMBER_CODE, html)
		self.assertNotIn(self.coupon.name, html)
		self.assertIn("already deducted", html)

	def test_cart_coupon_chip_shows_member_code(self):
		html = self.render(
			"templates/includes/cart/cart_coupon_code.html", self.discounted_document("Quotation")
		)
		self.assertIn(MEMBER_CODE, html)
		self.assertNotIn(self.coupon.name, html)

	def test_portal_invoice_shows_booked_vat_and_discount_line(self):
		html = self.render(ORDER_TAXES_TEMPLATE, self.discounted_document("Sales Invoice"))
		self.assert_amounts_add_up(html)
		self.assertIn("already deducted", html)
		self.assertIn("12.00", html)

	def test_discount_on_net_total_is_labelled_excluding_tax(self):
		html = self.render(
			ORDER_TAXES_TEMPLATE, self.discounted_document("Sales Invoice", apply_discount_on="Net Total")
		)
		self.assertIn("Discount excl. tax (already deducted)", html)

	def test_discount_on_untaxed_document_is_labelled_excluding_tax(self):
		invoice = self.discounted_document("Sales Invoice")
		invoice.taxes = []
		calculate_taxes_and_totals(invoice)
		self.assertIn("Discount excl. tax (already deducted)", self.render(ORDER_TAXES_TEMPLATE, invoice))

	def test_cart_summary_keeps_coupon_description(self):
		self.coupon.db_set("description", "Welcome voucher")
		html = self.render(
			"templates/includes/cart/cart_payment_summary.html", self.discounted_document("Quotation")
		)
		self.assertIn("Welcome voucher", html)

	def test_cart_falls_back_to_document_name_when_coupon_is_deleted(self):
		quotation = self.discounted_document("Quotation")
		frappe.db.delete("Coupon Code", self.coupon.name)
		for template in ("cart_payment_summary", "cart_coupon_code"):
			html = self.render(f"templates/includes/cart/{template}.html", quotation)
			self.assertIn(COUPON_DOCUMENT_NAME, html)

	def test_cash_discount_is_not_labelled_as_already_deducted(self):
		invoice = self.discounted_document("Sales Invoice")
		invoice.is_cash_or_non_trade_discount = 1
		calculate_taxes_and_totals(invoice)
		html = self.render(ORDER_TAXES_TEMPLATE, invoice)
		self.assertIn("470.00", html)
		self.assertIn("94.00", html)
		self.assertIn("552.00", html)
		self.assertNotIn("already deducted", html)

	def test_portal_savings_include_voucher_discount(self):
		for doctype in ("Sales Order", "Quotation"):
			html = self.render(ORDER_TAXES_TEMPLATE, self.discounted_document(doctype))
			savings = html.split("Savings", 1)[1]
			self.assertIn("12.00", savings.split("Grand Total", 1)[0], doctype)
