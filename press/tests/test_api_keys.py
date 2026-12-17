# Copyright (c) 2026, Frappe and Contributors
# See license.txt

from unittest.mock import patch

import frappe
from frappe.core.doctype.user.user import generate_keys
from frappe.tests.utils import FrappeTestCase

from press.security.api_keys import reject_system_manager_api_keys


def create_user(email: str, roles: list[str]):
	user = frappe.get_doc(
		{"doctype": "User", "email": email, "first_name": "Key Test", "send_welcome_email": 0}
	)
	user.insert(ignore_permissions=True)
	user.add_roles(*roles)
	return user


class TestAdminApiKeys(FrappeTestCase):
	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def test_system_manager_cannot_generate_api_keys(self):
		create_user("sm-keys@test.example", ["System Manager"])
		with self.assertRaisesRegex(frappe.PermissionError, "API keys are not allowed for administrators"):
			generate_keys("sm-keys@test.example")
		self.assertFalse(frappe.db.get_value("User", "sm-keys@test.example", "api_key"))

	def test_administrator_cannot_generate_api_keys(self):
		with self.assertRaisesRegex(frappe.PermissionError, "API keys are not allowed for administrators"):
			generate_keys("Administrator")

	def test_user_without_admin_roles_can_still_generate_api_keys(self):
		create_user("reporter-keys@test.example", ["Press Firewall Reporter"])
		self.assertTrue(generate_keys("reporter-keys@test.example")["api_secret"])

	def test_api_key_call_as_a_system_manager_is_rejected(self):
		create_user("sm-call@test.example", ["System Manager"])
		frappe.set_user("sm-call@test.example")
		with (
			patch("press.security.api_keys.is_api_key_request", return_value=True),
			self.assertRaisesRegex(frappe.AuthenticationError, "not allowed for administrators"),
		):
			reject_system_manager_api_keys()

	def test_desk_session_of_a_system_manager_is_not_rejected(self):
		create_user("sm-desk@test.example", ["System Manager"])
		frappe.set_user("sm-desk@test.example")
		with patch("press.security.api_keys.is_api_key_request", return_value=False):
			reject_system_manager_api_keys()
