# Copyright (c) 2021, Frappe and Contributors
# See license.txt

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, now_datetime

from press.press.doctype.registry_server.registry_server import is_image_unused
from press.press.doctype.site.test_site import create_test_bench


class TestRegistryImageRetention(FrappeTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def set_bench_status(self, bench, status: str, days_ago: int = 0):
		modified = add_days(now_datetime(), -days_ago)
		frappe.db.set_value(
			"Bench", bench.name, {"status": status, "modified": modified}, update_modified=False
		)

	def test_image_of_an_active_bench_is_kept(self):
		bench = create_test_bench()
		self.assertFalse(is_image_unused(bench.build))

	def test_image_of_a_bench_still_being_deployed_is_kept(self):
		bench = create_test_bench()
		for status in ("Pending", "Installing"):
			self.set_bench_status(bench, status, days_ago=10)
			self.assertFalse(is_image_unused(bench.build), status)

	def test_image_is_kept_for_three_days_after_its_bench_is_archived(self):
		bench = create_test_bench()
		self.set_bench_status(bench, "Archived", days_ago=2)
		self.assertFalse(is_image_unused(bench.build))

	def test_image_is_deleted_more_than_three_days_after_its_bench_is_archived(self):
		bench = create_test_bench()
		self.set_bench_status(bench, "Archived", days_ago=4)
		self.assertTrue(is_image_unused(bench.build))

	def test_image_is_kept_while_another_bench_of_the_same_candidate_runs(self):
		bench = create_test_bench()
		archived = create_test_bench(group=frappe.get_doc("Release Group", bench.group))
		frappe.db.set_value("Bench", archived.name, "candidate", bench.candidate)
		self.set_bench_status(archived, "Archived", days_ago=10)
		self.assertFalse(is_image_unused(bench.build))

	def test_image_with_a_tag_no_build_knows_is_deleted(self):
		self.assertTrue(is_image_unused("no-such-build"))
