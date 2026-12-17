# Copyright (c) 2021, Frappe and Contributors
# See license.txt

from __future__ import annotations

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from press.press.doctype.account_request.account_request import AccountRequest


def create_test_account_request(
	subdomain: str,
	email: str | None = None,
	erpnext: bool = True,
	creation=None,
	saas: bool = False,
	saas_app: str | None = None,
	product_trial: str | None = None,
):
	creation = creation or frappe.utils.now_datetime()
	email = email or frappe.mock("email")
	with patch.object(AccountRequest, "send_verification_email"):
		account_request = frappe.get_doc(
			{
				"doctype": "Account Request",
				"subdomain": subdomain,
				"email": email,
				"erpnext": erpnext,
				"saas": saas,
				"saas_app": saas_app,
				"product_trial": product_trial,
				"otp": "",
			}
		).insert(ignore_if_duplicate=True)
		account_request.db_set("creation", creation)
		account_request.reload()
		return account_request


class TestAccountRequest(FrappeTestCase):
	def test_bare(self):
		account_request = frappe.get_doc(
			{
				"doctype": "Account Request",
				"email": frappe.mock("email"),
			}
		)

		self.assertIsNotNone(account_request.insert())

	@patch("press.utils.disposable_emails.domains")
	def test_temporary_email_provider(self, domains):
		frappe.db.set_value("Press Settings", "Press Settings", "disallow_disposable_emails", 1)
		domain = frappe.mock("domain_name")
		domains.return_value = [domain]

		account_request = frappe.get_doc(
			{
				"doctype": "Account Request",
				"email": "hello@" + domain,
			}
		)

		with self.assertRaises(frappe.ValidationError):
			account_request.insert()
			domains.assert_called_once()


class TestSignupEmailDomain(FrappeTestCase):
	"""Press Settings can limit sign-up to some email domains, with a contact for everyone else."""

	def setUp(self):
		super().setUp()
		frappe.db.set_single_value(
			"Press Settings",
			{
				"allowed_signup_email_domains": "gmail.com",
				"signup_contact": "helpdesk@example.com, +252 61 000 0000",
			},
		)
		frappe.set_user("Guest")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def test_signup_from_a_domain_that_is_not_allowed_is_refused_with_the_contact(self):
		with self.assertRaisesRegex(
			frappe.ValidationError,
			r"only to @gmail\.com email addresses.*helpdesk@example\.com, \+252 61 000 0000",
		):
			create_test_account_request("signup-other", email="owner@company.example")
		self.assertFalse(frappe.db.exists("Account Request", {"email": "owner@company.example"}))

	def test_signup_from_an_allowed_domain_is_accepted(self):
		account_request = create_test_account_request("signup-gmail", email="owner@GMAIL.com")
		self.assertEqual(account_request.email, "owner@gmail.com")

	def test_invite_to_a_team_skips_the_domain_check(self):
		with patch.object(AccountRequest, "send_verification_email"):
			account_request = frappe.get_doc(
				{
					"doctype": "Account Request",
					"email": "staff@company.example",
					"invited_by": "owner@gmail.com",
				}
			).insert(ignore_permissions=True)
		self.assertTrue(frappe.db.exists("Account Request", account_request.name))

	def test_empty_setting_allows_signup_from_any_domain(self):
		frappe.db.set_single_value("Press Settings", "allowed_signup_email_domains", "")
		account_request = create_test_account_request("signup-any", email="owner@company.example")
		self.assertEqual(account_request.email, "owner@company.example")
