# Copyright (c) 2026, Frappe and contributors
# For license information, please see license.txt

import frappe

from press.press.doctype.firewall_ban.firewall_ban import (
	blocklist,
	pending_blocks,
	pending_unbans,
	sync_bans,
)
from press.press.doctype.firewall_event.firewall_event import record_events


@frappe.whitelist(methods=["POST"])
def report(server: str, bans: list | str, events: list | str) -> dict:
	"""Take the bans and suspicious requests of one server, and return the IPs to unban or block.

	`blocklist` holds the IPs banned on every server, which each server drops too."""
	frappe.only_for("Press Firewall Reporter")
	sync_bans(server, frappe.parse_json(bans))
	record_events(server, frappe.parse_json(events))
	return {"unban": pending_unbans(server), "block": pending_blocks(server), "blocklist": blocklist()}
