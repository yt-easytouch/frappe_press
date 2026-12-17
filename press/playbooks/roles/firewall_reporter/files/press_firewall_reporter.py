#!/usr/bin/env python3
"""Report fail2ban bans and suspicious web requests of this server to Press.

Cron runs it every minute. It reads the fail2ban database and, on a proxy, the new
lines of the nginx access log. It posts both to Press and lifts the bans that an
operator asked Press to lift. It also drops every IP banned on any other server.
Standard library only, so it runs on Python 3.8.
"""

import ipaddress
import json
import os
import re
import shutil
import sqlite3
import subprocess
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone

CONFIG = "/etc/press-firewall-reporter.json"
STATE = "/var/lib/press-firewall-reporter/state.json"
FAIL2BAN_DB = "/var/lib/fail2ban/fail2ban.sqlite3"
MAX_READ_BYTES = 50 * 1024 * 1024
MAX_EVENTS = 300
BLOCKLIST = "press-blocklist"

SITE = re.compile(r'"([^"\s]+\.[^"\s]+)" [\d.-]+$')
LINE = re.compile(r'^(\S+) \S+ \S+ \[([^\]]+)\] "(\S+) (\S+)[^"]*" (\d{3}) .*"([^"]*)" [\d.]+$')
RULES = {
	"scanner": re.compile(
		r"(\.env|/\.git|wp-(admin|login|content|includes)|\.php|phpmyadmin|/cgi-bin/|/\.aws|/HNAP1"
		r"|/boaform|xmlrpc|/vendor/phpunit|/actuator|/\.DS_Store|/server-status)",
		re.I,
	),
	"login": re.compile(r"^/api/method/login"),
	"secret": re.compile(
		r"^/(api/method/(frappe\.client\.get_password|frappe\.desk\.doctype\.system_console"
		r"|frappe\.desk\.page\.backups)|backups/)"
	),
}


def main():
	config = read_json(CONFIG)
	state = read_json(STATE, default={})
	events = read_events(config, state) if config.get("access_log") else []
	response = post(config, active_bans(config), events)
	for ban in response.get("unban", []):
		unban(ban)
	for ban in response.get("block", []):
		block_forever(config, ban)
	enforce_blocklist(config, response.get("blocklist", []))
	write_json(STATE, state)


def enforce_blocklist(config, ips):
	"""Drop every IP that Press banned on any server, swapping the whole set at once."""
	ignored = [ipaddress.ip_network(network, strict=False) for network in config.get("ignore_ips", [])]
	keep = [ip for ip in ips if is_public_ipv4(ip) and not is_ignored(ip, ignored)]
	lines = [f"create {BLOCKLIST}-new hash:ip family inet maxelem 262144 -exist", f"flush {BLOCKLIST}-new"]
	lines += [f"add {BLOCKLIST}-new {ip} -exist" for ip in keep]
	subprocess.run(["ipset", "restore"], input="\n".join(lines) + "\n", text=True, check=True)
	run("ipset", "create", BLOCKLIST, "hash:ip", "family", "inet", "maxelem", "262144", "-exist")
	run("ipset", "swap", f"{BLOCKLIST}-new", BLOCKLIST)
	run("ipset", "destroy", f"{BLOCKLIST}-new")
	for chain in ("INPUT", "DOCKER-USER"):
		drop_blocklist_in(chain)


def drop_blocklist_in(chain):
	rule = ["-m", "set", "--match-set", BLOCKLIST, "src", "-j", "DROP"]
	if subprocess.run(["iptables", "-n", "-L", chain], capture_output=True).returncode:
		return  # DOCKER-USER exists only where Docker runs
	if subprocess.run(["iptables", "-C", chain, *rule], capture_output=True).returncode:
		run("iptables", "-I", chain, "1", *rule)


def is_public_ipv4(ip) -> bool:
	try:
		address = ipaddress.ip_address(ip)
	except ValueError:
		return False
	return address.version == 4 and address.is_global


def active_bans(config) -> list:
	if not shutil.which("fail2ban-client"):
		return []
	bans = []
	for jail in jails():
		for ip in banned_ips(jail):
			bans.append(ban_details(config, jail, ip))
	return bans


def jails() -> list:
	output = run("fail2ban-client", "status")
	match = re.search(r"Jail list:\s*(.*)", output)
	return [name.strip() for name in match.group(1).split(",") if name.strip()] if match else []


def banned_ips(jail) -> list:
	match = re.search(r"Banned IP list:\s*(.*)", run("fail2ban-client", "status", jail))
	return match.group(1).split() if match else []


def ban_details(config, jail, ip) -> dict:
	ban = {"ip": ip, "rule": jail}
	row = latest_ban(jail, ip)
	if row:
		time_of_ban, ban_time, data = row
		data = json.loads(data or "{}")
		ban["banned_at"] = press_time(config, time_of_ban)
		ban["ban_until"] = press_time(config, time_of_ban + ban_time) if ban_time > 0 else None
		ban["forever"] = ban_time < 0
		ban["failures"] = data.get("failures", 0)
		lines = log_lines(data)
		ban["sample"] = "\n".join(lines[-5:])[-2000:]
		ban["sites"] = sites_in(lines)
	return ban


def log_lines(data) -> list:
	"""Fail2ban stores each matched log line either whole or split into pieces."""
	return [match if isinstance(match, str) else "".join(match) for match in data.get("matches", [])]


def sites_in(matches) -> str:
	"""The sites named in the nginx log lines of a ban: the last quoted field is the host."""
	sites = {match.group(1) for match in (SITE.search(line) for line in matches) if match}
	return ", ".join(sorted(sites))


def latest_ban(jail, ip):
	with sqlite3.connect(f"file:{FAIL2BAN_DB}?mode=ro", uri=True) as db:
		return db.execute(
			"select timeofban, bantime, data from bans where jail = ? and ip = ? order by timeofban desc limit 1",
			(jail, ip),
		).fetchone()


def read_events(config, state) -> list:
	"""Count the suspicious requests in the log lines added since the last run."""
	path = config["access_log"]
	size = os.path.getsize(path)
	offset = state.get("offset")
	if offset is None or offset > size:
		offset = size if offset is None else 0
	with open(path, "rb") as log:
		log.seek(offset)
		chunk = log.read(MAX_READ_BYTES)
	state["offset"] = offset + len(chunk)
	return summarize(config, chunk.decode(errors="ignore").splitlines())


def summarize(config, lines) -> list:
	ignored = [ipaddress.ip_network(network, strict=False) for network in config.get("ignore_ips", [])]
	groups = defaultdict(lambda: {"hits": 0, "statuses": set(), "first_seen": None, "last_seen": None})
	for line in lines:
		request = parse(config, line)
		if request and not is_ignored(request["ip"], ignored):
			for rule in rules_for(config, request):
				add(groups[(request["ip"], rule, request["site"], request["path"])], request)
	return to_events(config, groups)


def parse(config, line):
	match = LINE.match(line)
	if not match:
		return None
	ip, logged_at, method, path, status, site = match.groups()
	seen = datetime.strptime(logged_at, "%d/%b/%Y:%H:%M:%S %z").timestamp()
	return {
		"ip": ip,
		"method": method,
		"path": path.split("?")[0][:500],
		"status": status,
		"site": site,
		"seen": seen,
	}


def rules_for(config, request) -> list:
	rules = [rule for rule, pattern in RULES.items() if pattern.search(request["path"])]
	if "login" in rules and request["status"] != "401":
		rules.remove("login")
	if "scanner" in rules and request["status"].startswith("2"):
		rules.remove("scanner")
	if not request["path"].startswith("/socket.io/"):
		rules.append("repeated")
	return rules


def add(group, request):
	group["hits"] += 1
	group["statuses"].add(request["status"])
	group["first_seen"] = group["first_seen"] or request["seen"]
	group["last_seen"] = request["seen"]


def to_events(config, groups) -> list:
	threshold = config.get("repeat_threshold", 300)
	events = []
	for (ip, rule, site, path), group in groups.items():
		if rule == "repeated" and group["hits"] < threshold:
			continue
		events.append(
			{
				"ip": ip,
				"rule": rule,
				"site": site,
				"path": path,
				"hits": group["hits"],
				"statuses": ", ".join(sorted(group["statuses"])),
				"first_seen": press_time(config, group["first_seen"]),
				"last_seen": press_time(config, group["last_seen"]),
			}
		)
	return sorted(events, key=lambda event: -event["hits"])[:MAX_EVENTS]


def is_ignored(ip, networks) -> bool:
	try:
		address = ipaddress.ip_address(ip)
	except ValueError:
		return False
	return any(address in network for network in networks)


def press_time(config, timestamp) -> str:
	offset = timezone(timedelta(hours=config.get("press_utc_offset_hours", 0)))
	return datetime.fromtimestamp(timestamp, offset).strftime("%Y-%m-%d %H:%M:%S")


def post(config, bans, events) -> dict:
	body = json.dumps({"server": config["server"], "bans": bans, "events": events}).encode()
	request = urllib.request.Request(
		config["press_url"].rstrip("/") + "/api/method/press.api.firewall.report",
		data=body,
		headers={
			"Content-Type": "application/json",
			"Authorization": f"token {config['api_key']}:{config['api_secret']}",
		},
	)
	with urllib.request.urlopen(request, timeout=30) as response:
		return json.load(response)["message"]


def unban(ban):
	run("fail2ban-client", "set", ban["rule"], "unbanip", ban["ip"])


def block_forever(config, ban):
	"""Ban the IP in the jail that never lifts a ban by itself."""
	run("fail2ban-client", "set", config.get("forever_jail", "easytouch-repeat"), "banip", ban["ip"])


def run(*command) -> str:
	return subprocess.run(command, capture_output=True, text=True, check=True).stdout


def read_json(path, default=None):
	if default is not None and not os.path.exists(path):
		return default
	with open(path) as file:
		return json.load(file)


def write_json(path, value):
	os.makedirs(os.path.dirname(path), exist_ok=True)
	with open(path, "w") as file:
		json.dump(value, file)


if __name__ == "__main__":
	main()
