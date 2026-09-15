import frappe


def execute():
	if not frappe.get_meta("Website Item").has_field("hide_calendar_from_guests"):
		return

	for resource in frappe.get_all("Website Item", filters={"hide_calendar_from_guests": 1}):
		frappe.db.set_value(
			"Website Item", resource.name, "calendar_display", "Only show calendar to logged in users"
		)
