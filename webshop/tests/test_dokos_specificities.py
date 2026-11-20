# Copyright (c) 2026, Dokos SAS and Contributors
# License: GNU General Public License v3. See license.txt
"""Regression guard for Dokos-specific (``@dokos`` / ``@lne``) customizations in webshop.

This module asserts the *behaviour* of fork customizations directly, so a future
upstream port or refactor cannot drop them again without a red test.

Coverage catalog — every identified specificity and where it is guarded.
"HERE" = a test in this module; otherwise the existing test file that exercises it,
or "inline // @dokos in <path>" for JS/Vue/HTML behaviour that has no Python test.

Website Item
- typing imports (Union, bookings BookingSettings) kept in website_item.py;
  an "unused imports" port stripped them and broke module import   -> HERE (TestDokosWebsiteItemModule)
- booking settings allow skipping the cart                          -> website_item/test_website_item.py

Shopping cart
- place_order() resolves every name it uses: _make_sales_order, quote and
  Literal were dropped by the "create sales transactions as Admin" port
  (bdeaafec4d), leaving checkout raising NameError                    -> HERE (TestDokosCartModule)

Hooks wiring
- Quotation / Sales Order are overridden by the fork controllers     -> HERE (TestDokosHooks)
- Payment Request is NOT overridden by webshop (the fork redirects
  after payment from WebshopSalesOrder.get_redirect_url instead)     -> HERE (TestDokosHooks)
- ``booking_settings.update_website_context`` (multi-company portal)  -> HERE (TestDokosHooks)
- ``on_session_creation`` carries no upstream ``update_debtors_account`` -> HERE (TestDokosHooks)

Installer
- ``add_custom_fields()`` actually creates the webshop custom fields  -> HERE (TestDokosInstaller)
- ``v3_patches`` exists and ``run_patches()`` always runs it          -> HERE (TestDokosInstaller)
- ``__version__`` is the fork's, not upstream's "0.0.1" placeholder   -> HERE (TestDokosInstaller)

Item Review
- Ratings are stored on a 0-1 scale: the average is ``Avg(rating)``,
  not upstream's ``Avg(rating * 5)``, and is scaled for display by
  ``scale_and_round_star_rating`` (half a star rounds up to 1)        -> HERE
  (TestDokosItemReviewRatingScale)
- Rating fixtures are written on the 0-1 scale                        -> item_review/test_item_review.py

Lint / build configuration
- ``.eslintrc`` carries the fork's globals (erpnext, posthog, ...) and
  is not shadowed by a second ``.eslintrc.json``                      -> HERE (TestDokosLintConfig)
- ``webshop/templates/pages/checkout.js`` is jinja-templated and stays
  excluded from the prettier and eslint hooks                         -> HERE (TestDokosLintConfig)
- ``[tool.bench.frappe-dependencies]`` payments bound admits Dokos
  payments (3.x), not upstream's 0.x: Dokos Cloud rejects the build
  otherwise ("Incompatible app version found")                        -> HERE (TestDokosPyprojectDependencies)
- that bound stays on the Dokos payments major and does not widen to
  upstream's payments numbering (16.x), as upstream PR #419 does       -> HERE (TestDokosPyprojectDependencies)
"""

import ast
import importlib
import inspect
import tomllib
from pathlib import Path

import frappe
from frappe.tests.utils import FrappeTestCase
from packaging.specifiers import SpecifierSet

APP_ROOT = Path(frappe.get_app_path("webshop"))
REPO_ROOT = APP_ROOT.parent


def _calls_in(func) -> set:
	"""Return the names of every plain function called in ``func``'s body."""
	tree = ast.parse(inspect.getsource(func).lstrip())
	return {
		node.func.id
		for node in ast.walk(tree)
		if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
	}


class TestDokosWebsiteItemModule(FrappeTestCase):
	"""@dokos: website_item.py must import cleanly with its fork typing imports (upstream PR#390 port)."""

	def test_website_item_module_imports(self):
		from webshop.webshop.doctype.website_item import website_item

		module = importlib.reload(website_item)
		# Python >= 3.14 evaluates annotations lazily: force it, as older Pythons do at import
		annotations = module.make_website_item.__annotations__
		self.assertIn("return", annotations)


class TestDokosCartModule(FrappeTestCase):
	"""@dokos: every name the cart's checkout path uses must actually resolve."""

	def test_place_order_names_resolve(self):
		import builtins

		from webshop.webshop.shopping_cart import cart

		tree = ast.parse(inspect.getsource(cart.place_order).lstrip())
		func = tree.body[0]

		# names bound inside place_order itself: parameters, assignments, function-local imports
		local = {arg.arg for arg in func.args.args + func.args.kwonlyargs}
		for node in ast.walk(func):
			if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
				local.add(node.id)
			elif isinstance(node, ast.ImportFrom | ast.Import):
				local.update(alias.asname or alias.name.split(".")[0] for alias in node.names)

		used = {
			node.id
			for node in ast.walk(func)
			if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
		}
		# @frappe.whitelist() wraps the function, so __globals__ is frappe's, not cart's:
		# resolve against the module namespace instead.
		module_names = vars(cart)
		unresolved = sorted(
			name for name in used - local if name not in module_names and not hasattr(builtins, name)
		)
		self.assertFalse(
			unresolved,
			f"place_order() references names that are not imported: {unresolved}. "
			"Checkout raises NameError as soon as that branch runs.",
		)


class TestDokosHooks(FrappeTestCase):
	"""@dokos: the fork's controller overrides and portal context hooks."""

	def setUp(self):
		from webshop import hooks

		self.hooks = hooks

	def test_quotation_and_sales_order_are_overridden(self):
		overrides = self.hooks.override_doctype_class
		self.assertEqual(
			overrides.get("Quotation"),
			"webshop.webshop.doctype.override_doctype.quotation.WebshopQuotation",
		)
		self.assertEqual(
			overrides.get("Sales Order"),
			"webshop.controllers.sales_order.WebshopSalesOrder",
		)
		# both targets must actually be importable
		for path in (overrides["Quotation"], overrides["Sales Order"]):
			self.assertTrue(frappe.get_attr(path))

	def test_payment_request_is_not_overridden(self):
		# @dokos: webshop must not override Payment Request; the fork redirects after
		# payment from WebshopSalesOrder.get_redirect_url instead.
		self.assertNotIn("Payment Request", self.hooks.override_doctype_class)
		module = frappe.get_module("webshop.webshop.doctype.override_doctype.payment_request")
		self.assertFalse(
			hasattr(module, "PaymentRequest"),
			"upstream's PaymentRequest override was restored into the fork",
		)

	def test_booking_settings_updates_website_context(self):
		self.assertIn(
			"webshop.webshop.doctype.override_doctype.booking_settings.update_website_context",
			self.hooks.update_website_context,
		)
		# the module must import cleanly (it carries a TYPE_CHECKING-only annotation)
		self.assertTrue(
			frappe.get_attr(
				"webshop.webshop.doctype.override_doctype.booking_settings.update_website_context"
			)
		)

	def test_session_creation_has_no_upstream_debtors_hook(self):
		# @dokos: upstream wires portal.update_debtors_account here; the fork does not.
		self.assertNotIn(
			"webshop.webshop.utils.portal.update_debtors_account",
			self.hooks.on_session_creation,
		)


class TestDokosInstaller(FrappeTestCase):
	"""@dokos: the fork's installer must still create custom fields and run its v3 patches."""

	def test_add_custom_fields_creates_them(self):
		from webshop.setup.install import add_custom_fields

		self.assertIn(
			"create_custom_fields",
			_calls_in(add_custom_fields),
			"add_custom_fields() no longer calls create_custom_fields(): "
			"the webshop custom fields would silently never be created",
		)

	def test_v3_patches_always_run(self):
		from webshop.setup import install

		self.assertTrue(install.v3_patches, "v3_patches was dropped")
		for patch in install.v3_patches:
			self.assertTrue(frappe.get_attr(f"webshop.patches.{patch}.execute"))

		source = inspect.getsource(install.run_patches)
		self.assertEqual(
			source.count("v3_patches"),
			2,
			"run_patches() must run v3_patches on both the fresh-install and the already-installed branch",
		)

	def test_version_is_the_forks(self):
		import webshop

		self.assertNotEqual(webshop.__version__, "0.0.1", "upstream's placeholder version was restored")


class TestDokosItemReviewRatingScale(FrappeTestCase):
	"""@dokos: Item Review ratings are stored on a 0-1 scale, not upstream's 0-5."""

	def test_half_star_rounds_up_to_one(self):
		from webshop.webshop.doctype.item_review.item_review import scale_and_round_star_rating

		# 0.1 == half a star, 0.2 == one full star, 1.0 == five stars
		self.assertEqual(scale_and_round_star_rating(1.0), 5)
		self.assertEqual(scale_and_round_star_rating(0.6), 3)
		self.assertEqual(scale_and_round_star_rating(0.2), 1)
		# never round a real review down to zero stars
		self.assertEqual(scale_and_round_star_rating(0.1), 1)

	def test_average_is_not_multiplied_by_five(self):
		from webshop.webshop.doctype.item_review.item_review import get_queried_reviews

		tree = ast.parse(inspect.getsource(get_queried_reviews).lstrip())
		avg_args = [
			node.args
			for node in ast.walk(tree)
			if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "Avg"
		]
		self.assertTrue(avg_args, "the Avg(rating) aggregation was dropped")
		for args in avg_args:
			self.assertFalse(
				any(isinstance(arg, ast.BinOp) for arg in args),
				"Avg(rating * 5) is upstream's 0-5 scale; the fork stores ratings on 0-1",
			)

	def test_reviews_per_rating_is_grouped_not_queried_per_star(self):
		from webshop.webshop.doctype.item_review.item_review import get_queried_reviews

		tree = ast.parse(inspect.getsource(get_queried_reviews).lstrip())
		# @dokos: the fork aggregates every star bucket in ONE group-by query; upstream
		# runs five per-star queries instead. A half-ported merge leaves the grouping loop
		# reading reviews_per_rating_raw while the query that binds it is gone, so assert
		# the name is *assigned*, not merely mentioned.
		assigned = {
			target.id
			for node in ast.walk(tree)
			if isinstance(node, ast.Assign)
			for target in node.targets
			if isinstance(target, ast.Name)
		}
		self.assertIn(
			"reviews_per_rating_raw",
			assigned,
			"the fork's single grouped query was dropped; the grouping loop below it now "
			"reads an undefined name",
		)
		self.assertIn("reviews_per_rating_grouped", assigned)


class TestDokosLintConfig(FrappeTestCase):
	"""@dokos: the fork's lint configuration must not be shadowed or reset by a port."""

	def test_eslintrc_carries_the_fork_globals(self):
		self.assertFalse(
			(REPO_ROOT / ".eslintrc.json").exists(),
			".eslintrc.json shadows .eslintrc (eslint prefers the .json extension); keep a single config",
		)
		config = (REPO_ROOT / ".eslintrc").read_text()
		for global_name in ("erpnext", "posthog", "localforage", "doc_info"):
			self.assertIn(f'"{global_name}"', config, f"eslint global {global_name} was dropped")

	def test_jinja_templated_js_is_excluded_from_formatters(self):
		checkout = APP_ROOT / "templates" / "pages" / "checkout.js"
		self.assertIn("{%", checkout.read_text(), "checkout.js is no longer jinja-templated")
		config = (REPO_ROOT / ".pre-commit-config.yaml").read_text()
		self.assertEqual(
			config.count("webshop/templates/pages/checkout.js"),
			2,
			"checkout.js must stay excluded from both the prettier and the eslint hooks",
		)


class TestDokosPyprojectDependencies(FrappeTestCase):
	"""@dokos: the declared payments bound must admit the fork's payments version."""

	def test_payments_bound_admits_installed_payments(self):
		import payments

		pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())
		spec = pyproject["tool"]["bench"]["frappe-dependencies"]["payments"]
		self.assertIn(
			payments.__version__,
			SpecifierSet(spec),
			f"payments {payments.__version__} is outside {spec}: Dokos Cloud pre-build validation will fail",
		)

	def test_payments_bound_rejects_upstream_payments_versions(self):
		pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())
		spec = pyproject["tool"]["bench"]["frappe-dependencies"]["payments"]
		self.assertNotIn(
			"16.0.0",
			SpecifierSet(spec),
			f"{spec} follows upstream's payments versioning: keep the bound on the Dokos payments major",
		)
