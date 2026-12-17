# Copyright (c) 2026, Frappe and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import add_to_date, get_datetime


class FirewallEvent(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		first_seen: DF.Datetime | None
		hits: DF.Int
		ip: DF.Data
		last_seen: DF.Datetime | None
		path: DF.SmallText | None
		rule: DF.Data
		server: DF.Data
		site: DF.Data | None
		statuses: DF.Data | None
	# end: auto-generated types

	def add(self, event: dict):
		"""Count more hits of the same request in this event."""
		self.db_set(
			{
				"hits": self.hits + int(event["hits"]),
				"last_seen": event["last_seen"],
				"statuses": merge_statuses(self.statuses, event.get("statuses")),
			}
		)


def record_events(server: str, events: list[dict]):
	for event in events:
		record_event(server, event)


def record_event(server: str, event: dict):
	"""Add hits to the same request seen within the hour, or start a new event."""
	name = frappe.db.get_value(
		"Firewall Event",
		{
			"server": server,
			"ip": event["ip"],
			"rule": event["rule"],
			"site": event.get("site"),
			"path": event.get("path"),
			"last_seen": (">=", add_to_date(get_datetime(event["first_seen"]), hours=-1)),
		},
	)
	if name:
		frappe.get_doc("Firewall Event", name).add(event)
		return
	frappe.get_doc({"doctype": "Firewall Event", "server": server, **event}).insert(ignore_permissions=True)


def merge_statuses(current: str | None, new: str | None) -> str:
	codes = {code.strip() for code in f"{current or ''},{new or ''}".split(",") if code.strip()}
	return ", ".join(sorted(codes))
