# Copyright (c) 2026, Frappe and contributors
# For license information, please see license.txt

import ipaddress

import frappe
import requests
from frappe import _
from frappe.model.document import Document

from press.security.fail2ban import ignore_ips

OPEN_STATUSES = ("Active", "Block Requested", "Unban Requested")
SERVER_DOCTYPES = (
	"Proxy Server",
	"Server",
	"Database Server",
	"Log Server",
	"Monitor Server",
	"Registry Server",
	"Bastion Server",
)


class FirewallBan(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		ban_until: DF.Datetime | None
		banned_at: DF.Datetime | None
		city: DF.Data | None
		country: DF.Data | None
		failures: DF.Int
		forever: DF.Check
		hostname: DF.Data | None
		ip: DF.Data
		network: DF.Data | None
		rule: DF.Data | None
		sample: DF.Code | None
		server: DF.DynamicLink
		server_type: DF.Link | None
		sites: DF.SmallText | None
		status: DF.Literal["Active", "Block Requested", "Unban Requested", "Unbanned", "Expired"]
	# end: auto-generated types

	def before_insert(self):
		if not self.rule:
			self.request_block()

	def after_insert(self):
		frappe.enqueue_doc(self.doctype, self.name, "fetch_whois", queue="short", enqueue_after_commit=True)

	@frappe.whitelist()
	def fetch_whois(self):
		"""Fill in who owns the IP: network, hostname, country and city."""
		response = requests.get(f"https://ipinfo.io/{self.ip}/json", timeout=15)
		response.raise_for_status()
		info = response.json()
		self.db_set(
			{
				"network": info.get("org"),
				"hostname": info.get("hostname"),
				"country": country_name(info.get("country")),
				"city": info.get("city"),
			}
		)

	def request_block(self):
		"""A ban made in Press: the server blocks the IP forever on its next report."""
		validate_blockable_ip(self.ip)
		self.status = "Block Requested"
		self.forever = 1

	@frappe.whitelist()
	def block_forever(self) -> str:
		"""Keep this IP blocked on all ports until someone unbans it, also after this ban ended."""
		if open_forever_ban(self.server, self.ip):
			frappe.throw(_("{0} is already blocked forever.").format(self.ip))
		ban = frappe.get_doc(
			{"doctype": "Firewall Ban", "ip": self.ip, "server_type": self.server_type, "server": self.server}
		).insert()
		return ban.name

	@frappe.whitelist()
	def request_unban(self):
		"""Ask the server to lift the ban on its next report."""
		if self.status != "Active":
			frappe.throw(_("Only an active ban can be lifted."))
		self.db_set("status", "Unban Requested")

	def refresh_from(self, ban: dict):
		"""Update a known ban with the latest report, keeping an unban request."""
		values = {
			"rule": ban["rule"],
			"ban_until": ban.get("ban_until"),
			"failures": ban.get("failures") or 0,
			"forever": int(bool(ban.get("forever"))),
			"sites": ban.get("sites") or self.sites,
		}
		if self.status == "Block Requested":
			values.update(
				{"status": "Active", "banned_at": ban.get("banned_at"), "sample": ban.get("sample")}
			)
		self.db_set(values)

	def close(self):
		"""Mark a ban the server no longer holds."""
		self.db_set("status", "Unbanned" if self.status == "Unban Requested" else "Expired")


def validate_blockable_ip(ip: str):
	"""Refuse an invalid IP, or one of ours that fail2ban must never ban."""
	try:
		address = ipaddress.ip_address(ip.strip())
	except ValueError:
		frappe.throw(_("{0} is not a valid IP address.").format(ip))
	protected = [ipaddress.ip_network(network, strict=False) for network in ignore_ips().split()]
	if address.is_private or any(address in network for network in protected):
		frappe.throw(_("{0} belongs to our own servers or network and cannot be blocked.").format(ip))


def sync_bans(server: str, bans: list[dict]):
	"""Make the open bans of `server` match the bans it reported."""
	reported = {(ban["ip"], ban["rule"]) for ban in bans}
	for ban in bans:
		upsert_ban(server, ban)
	for name, ip, rule in reported_open_bans(server):
		if (ip, rule) not in reported:
			frappe.get_doc("Firewall Ban", name).close()


def upsert_ban(server: str, ban: dict):
	name = find_open_ban(server, ban)
	if name:
		frappe.get_doc("Firewall Ban", name).refresh_from(ban)
		return
	frappe.get_doc(
		{
			"doctype": "Firewall Ban",
			"server_type": server_doctype(server),
			"server": server,
			"ip": ban["ip"],
			"rule": ban["rule"],
			"forever": int(bool(ban.get("forever"))),
			"banned_at": ban.get("banned_at"),
			"ban_until": ban.get("ban_until"),
			"failures": ban.get("failures") or 0,
			"sample": ban.get("sample"),
			"sites": ban.get("sites"),
		}
	).insert(ignore_permissions=True)


def find_open_ban(server: str, ban: dict) -> str | None:
	"""The open ban for this IP and rule, or a block requested in Press for the IP."""
	return frappe.db.get_value(
		"Firewall Ban",
		{"server": server, "ip": ban["ip"], "rule": ban["rule"], "status": ("in", OPEN_STATUSES)},
	) or (
		ban.get("forever")
		and frappe.db.get_value(
			"Firewall Ban", {"server": server, "ip": ban["ip"], "status": "Block Requested"}
		)
	)


def open_forever_ban(server: str, ip: str) -> str | None:
	return frappe.db.get_value(
		"Firewall Ban", {"server": server, "ip": ip, "forever": 1, "status": ("in", OPEN_STATUSES)}
	)


def reported_open_bans(server: str) -> list[tuple[str, str, str]]:
	"""Open bans the server already confirmed. A block request waits for the server."""
	return frappe.get_all(
		"Firewall Ban",
		{"server": server, "status": ("in", ("Active", "Unban Requested"))},
		["name", "ip", "rule"],
		as_list=True,
	)


def pending_unbans(server: str) -> list[dict]:
	return frappe.get_all("Firewall Ban", {"server": server, "status": "Unban Requested"}, ["ip", "rule"])


def pending_blocks(server: str) -> list[dict]:
	return frappe.get_all("Firewall Ban", {"server": server, "status": "Block Requested"}, ["ip"])


def blocklist() -> list[str]:
	"""Every IP banned on any server, so that each server blocks it too."""
	ips = frappe.get_all(
		"Firewall Ban", {"status": ("in", ("Active", "Block Requested"))}, pluck="ip", distinct=True
	)
	return sorted(set(ips))


def server_doctype(server: str) -> str | None:
	"""The server doctype that has a record named `server`."""
	return next((doctype for doctype in SERVER_DOCTYPES if frappe.db.exists(doctype, server)), None)


def country_name(code: str | None) -> str | None:
	if not code:
		return None
	return frappe.db.get_value("Country", {"code": code.lower()}, "name") or code
