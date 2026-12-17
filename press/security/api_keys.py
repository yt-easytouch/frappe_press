# Copyright (c) 2026, Frappe and contributors
# For license information, please see license.txt

"""Administrator and System Managers may not use API keys.

On Dec 15 an attacker used a stolen Administrator API key to read every password
in Press. Admins work in the desk with a password and two-factor; integrations get
their own user with only the roles they need.
"""

import frappe
from frappe import _

BLOCKED_ROLES = {"Administrator", "System Manager"}


def has_blocked_role(user) -> bool:
	return user.name == "Administrator" or bool(BLOCKED_ROLES & {row.role for row in user.get("roles", [])})


def is_setting_api_key(user) -> bool:
	return any(user.get(field) and user.has_value_changed(field) for field in ("api_key", "api_secret"))


def is_api_key_request() -> bool:
	"""Desk sessions never send an Authorization header; API key, Basic and OAuth calls do."""
	return bool(getattr(frappe.local, "request", None) and frappe.get_request_header("Authorization"))


def reject_system_manager_api_keys():
	"""`auth_hooks` hook. Refuse any API key call made as Administrator or a System Manager."""
	if is_api_key_request() and BLOCKED_ROLES & set(frappe.get_roles()):
		frappe.flags.disable_traceback = True
		frappe.throw(_("API keys are not allowed for administrators."), frappe.AuthenticationError)
