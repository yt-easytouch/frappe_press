# Copyright (c) 2026, Frappe and Contributors
# See license.txt

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from press.api.firewall import report
from press.press.doctype.proxy_server.test_proxy_server import create_test_proxy_server

SERVER = "fwtest.fc.dev"


def ban(ip="203.0.113.5", rule="easytouch-secret", failures=31):
	return {
		"ip": ip,
		"rule": rule,
		"banned_at": "2026-12-17 10:00:00",
		"ban_until": "2026-12-18 10:00:00",
		"failures": failures,
		"sample": "GET /api/method/frappe.client.get_password 200",
	}


def event(first_seen="2026-12-17 10:00:00", last_seen="2026-12-17 10:00:30", hits=40, statuses="200"):
	return {
		"ip": "203.0.113.5",
		"rule": "secret",
		"site": "shop.test.example",
		"path": "/api/method/frappe.client.get_password",
		"hits": hits,
		"statuses": statuses,
		"first_seen": first_seen,
		"last_seen": last_seen,
	}


def status_of(ip="203.0.113.5") -> str:
	return frappe.db.get_value("Firewall Ban", {"server": SERVER, "ip": ip}, "status")


class FirewallTestCase(FrappeTestCase):
	"""Bans link to a real server record, so each test reports from a test proxy."""

	def setUp(self):
		super().setUp()
		if not frappe.db.exists("Proxy Server", SERVER):
			create_test_proxy_server(hostname="fwtest", domain="fc.dev")


class TestFirewallBan(FirewallTestCase):
	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def test_report_creates_an_active_ban_for_a_newly_banned_ip(self):
		report(SERVER, [ban()], [])
		self.assertEqual(status_of(), "Active")
		self.assertEqual(frappe.db.get_value("Firewall Ban", {"ip": "203.0.113.5"}, "failures"), 31)

	def test_report_of_the_same_ban_updates_it_instead_of_adding_a_second(self):
		report(SERVER, [ban()], [])
		report(SERVER, [ban(failures=40)], [])
		self.assertEqual(frappe.db.count("Firewall Ban", {"server": SERVER}), 1)
		self.assertEqual(frappe.db.get_value("Firewall Ban", {"ip": "203.0.113.5"}, "failures"), 40)

	def test_ban_missing_from_the_next_report_is_marked_expired(self):
		report(SERVER, [ban()], [])
		report(SERVER, [], [])
		self.assertEqual(status_of(), "Expired")

	def test_unban_request_is_sent_to_the_server_and_then_marked_unbanned(self):
		report(SERVER, [ban()], [])
		frappe.get_doc("Firewall Ban", {"ip": "203.0.113.5"}).request_unban()
		response = report(SERVER, [ban()], [])
		self.assertEqual(response["unban"], [{"ip": "203.0.113.5", "rule": "easytouch-secret"}])
		self.assertEqual(status_of(), "Unban Requested")
		report(SERVER, [], [])
		self.assertEqual(status_of(), "Unbanned")

	def test_unban_of_a_ban_that_is_not_active_is_refused(self):
		report(SERVER, [ban()], [])
		report(SERVER, [], [])
		doc = frappe.get_doc("Firewall Ban", {"ip": "203.0.113.5"})
		with self.assertRaisesRegex(frappe.ValidationError, "Only an active ban can be lifted"):
			doc.request_unban()

	def test_blocklist_sent_to_every_server_holds_ips_banned_on_any_server(self):
		report(SERVER, [ban(), ban("203.0.113.6")], [])
		frappe.get_doc("Firewall Ban", {"ip": "203.0.113.6"}).request_unban()
		self.assertEqual(report(SERVER, [ban(), ban("203.0.113.6")], [])["blocklist"], ["203.0.113.5"])

	def test_report_from_a_user_without_the_reporter_role_is_refused(self):
		user = frappe.get_doc(
			{"doctype": "User", "email": "no-reporter@test.example", "first_name": "No Reporter"}
		).insert(ignore_permissions=True)
		frappe.set_user(user.name)
		with self.assertRaises(frappe.PermissionError):
			report(SERVER, [ban()], [])
		frappe.set_user("Administrator")
		self.assertIsNone(status_of())


class TestFirewallBanForever(FirewallTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def block_by_hand(self, ip="203.0.113.9"):
		return frappe.get_doc(
			{"doctype": "Firewall Ban", "ip": ip, "server": SERVER, "server_type": "Proxy Server"}
		).insert()

	def test_ban_added_by_hand_is_sent_to_the_server_as_a_block_forever(self):
		self.block_by_hand()
		response = report(SERVER, [], [])
		self.assertEqual(response["block"], [{"ip": "203.0.113.9"}])
		self.assertEqual(status_of("203.0.113.9"), "Block Requested")

	def test_block_request_becomes_active_when_the_server_reports_the_forever_ban(self):
		self.block_by_hand()
		report(SERVER, [{**ban("203.0.113.9", "easytouch-repeat"), "ban_until": None, "forever": True}], [])
		self.assertEqual(frappe.db.count("Firewall Ban", {"ip": "203.0.113.9"}), 1)
		ban_doc = frappe.get_doc("Firewall Ban", {"ip": "203.0.113.9"})
		self.assertEqual((ban_doc.status, ban_doc.rule, ban_doc.forever), ("Active", "easytouch-repeat", 1))

	def test_block_forever_on_a_temporary_ban_adds_a_forever_block_for_the_ip(self):
		report(SERVER, [ban()], [])
		name = frappe.get_doc("Firewall Ban", {"ip": "203.0.113.5"}).block_forever()
		self.assertEqual(
			frappe.db.get_value("Firewall Ban", name, ["status", "forever"]), ("Block Requested", 1)
		)

	def test_block_forever_of_an_ip_that_is_already_blocked_forever_is_refused(self):
		report(SERVER, [{**ban(rule="easytouch-repeat"), "forever": True}], [])
		with self.assertRaisesRegex(frappe.ValidationError, "already blocked forever"):
			frappe.get_doc("Firewall Ban", {"ip": "203.0.113.5"}).block_forever()

	def test_block_forever_on_an_expired_ban_adds_a_new_forever_block(self):
		report(SERVER, [ban()], [])
		report(SERVER, [], [])
		name = frappe.get_doc("Firewall Ban", {"ip": "203.0.113.5", "status": "Expired"}).block_forever()
		self.assertEqual(
			frappe.db.get_value("Firewall Ban", name, ["status", "forever"]), ("Block Requested", 1)
		)

	def test_block_forever_again_after_a_forever_ban_was_unbanned(self):
		report(SERVER, [{**ban(rule="easytouch-repeat"), "forever": True}], [])
		frappe.get_doc("Firewall Ban", {"ip": "203.0.113.5"}).request_unban()
		report(SERVER, [], [])
		name = frappe.get_doc("Firewall Ban", {"ip": "203.0.113.5", "status": "Unbanned"}).block_forever()
		self.assertEqual(report(SERVER, [], [])["block"], [{"ip": "203.0.113.5"}])
		self.assertEqual(frappe.db.get_value("Firewall Ban", name, "status"), "Block Requested")

	def test_block_of_a_private_ip_is_refused(self):
		with self.assertRaisesRegex(frappe.ValidationError, "cannot be blocked"):
			self.block_by_hand("10.0.0.5")


class TestFirewallEvent(FirewallTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def test_same_request_within_the_hour_adds_hits_to_one_event(self):
		report(SERVER, [], [event()])
		report(SERVER, [], [event("2026-12-17 10:20:00", "2026-12-17 10:21:00", hits=10, statuses="401")])
		events = frappe.get_all("Firewall Event", {"server": SERVER}, ["hits", "statuses", "last_seen"])
		self.assertEqual(len(events), 1)
		self.assertEqual(events[0].hits, 50)
		self.assertEqual(events[0].statuses, "200, 401")

	def test_same_request_after_more_than_an_hour_starts_a_new_event(self):
		report(SERVER, [], [event()])
		report(SERVER, [], [event("2026-12-17 12:00:00", "2026-12-17 12:00:30")])
		self.assertEqual(frappe.db.count("Firewall Event", {"server": SERVER}), 2)


class TestFirewallBanDetails(FirewallTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def test_reported_ban_keeps_the_sites_it_attacked(self):
		report(SERVER, [{**ban(), "sites": "shop.test.example"}], [])
		self.assertEqual(
			frappe.db.get_value("Firewall Ban", {"ip": "203.0.113.5"}, "sites"), "shop.test.example"
		)

	def test_whois_fills_network_hostname_country_and_city(self):
		report(SERVER, [ban()], [])
		doc = frappe.get_doc("Firewall Ban", {"ip": "203.0.113.5"})
		whois = {
			"org": "AS64500 Example Hosting",
			"hostname": "scan.example",
			"country": "NL",
			"city": "Amsterdam",
		}
		with patch("press.press.doctype.firewall_ban.firewall_ban.requests.get") as get:
			get.return_value.json.return_value = whois
			doc.fetch_whois()
		doc.reload()
		self.assertEqual(
			(doc.network, doc.hostname, doc.country, doc.city),
			("AS64500 Example Hosting", "scan.example", "Netherlands", "Amsterdam"),
		)

	def test_ban_links_to_the_server_record_of_its_type(self):
		report(SERVER, [ban()], [])
		self.assertEqual(
			frappe.db.get_value("Firewall Ban", {"ip": "203.0.113.5"}, "server_type"), "Proxy Server"
		)
