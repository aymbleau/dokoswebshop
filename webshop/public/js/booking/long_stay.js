export class BookingLongStay {
	/**
	 * @param {Object} opts
	 * @param {HTMLElement} opts.wrapper
	 * @param {BookingDialog} opts.booking_dialog
	 */
	constructor(opts) {
		this.wrapper = opts.wrapper;
		this.booking_dialog = opts.booking_dialog;
		Object.assign(this, opts);
		this.build();
	}

	build() {
		const layout = new frappe.ui.Dialog({
			parent: this.wrapper,
			title: __("Long Stay"),
			size: "large",
			fields: [
				{
					fieldtype: "HTML",
					fieldname: "html",
				},
				{ fieldtype: "Column Break" },
				{
					fieldtype: "HTML",
					fieldname: "intro_html",
				},
				{
					fieldtype: "Data",
					fieldname: "start_date",
					label: __("Start Date"),
					read_only: 1,
					reqd: 1,
				},
				{
					fieldtype: "Data",
					fieldname: "end_date",
					label: __("End Date"),
					read_only: 1,
					reqd: 1,
				},
				{
					fieldtype: "Button",
					fieldname: "book_btn",
					label: __("Book Now", null, "Booking Stay"),
					click: async () => {
						button.disabled = true;

						const start_date = layout.get_value("start_date");
						try {
							await frappe.call({
								method: "webshop.webshop.shopping_cart.booking.book_long_slot",
								args: {
									...this.booking_dialog.get_booking_params(),
									start_date: start_date,
								},
							});
						} catch (e) {
							frappe.msgprint({
								title: __("Error"),
								message: e.message,
								indicator: "red",
							});
						} finally {
							this.refresh();
							button.disabled = false;
							window.location.href = "/cart";
						}
					},
				},
			],
		});
		this.layout = layout;

		const count = this.booking_dialog.count || 1;

		/** @type {HTMLElement} */
		const intro = layout.fields_dict.intro_html.wrapper;
		const introText = __(
			"Book {0} {1}",
			[String(count), (__(this.booking_dialog.uom) || "").toLocaleLowerCase()],
			"Booking Stay"
		);
		intro.classList.add("font-weight-bold", "font-size-lg", "mb-3");
		intro.textContent = introText;

		/** @type {HTMLButtonElement} */
		const button = layout.fields_dict.book_btn.input;
		button.classList.remove("btn-default", "btn-xs");
		button.classList.add("btn-primary", "btn-md");

		const outField = layout.fields_dict.start_date.input;

		const $wrapper = $(layout.fields_dict.html.wrapper);
		$wrapper.css({
			display: "grid",
			"place-items": "center",
		});
		$wrapper.datepicker({
			language: frappe.boot.lang,
			autoClose: true,
			todayButton: true,
			dateFormat: "yyyy-mm-dd",

			altField: outField,
			altFieldDateFormat: "yyyy-mm-dd",

			minDate: new Date(),
			firstDay: frappe.datetime.get_first_day_of_the_week_index(),

			view: "months",
			minView: "months",

			onSelect: (date) => {
				button.disabled = false;

				let last_day = frappe.datetime.add_months(date, count);
				last_day = frappe.datetime.add_days(last_day, -1);

				layout.set_value("start_date", date);
				layout.set_value("end_date", last_day);
			},
		});
		this.datepicker = $wrapper.data("datepicker");

		// layout.make();
		layout.refresh();
	}

	refresh() {
		this.layout?.refresh();
	}

	destroy() {
		this.wrapper.innerHTML = "";
	}
}
