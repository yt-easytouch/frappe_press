# firewall_reporter

This role installs a reporter that sends the Fail2Ban bans of a server to Press every minute. On a proxy it also sends suspicious web requests. Press shows them in **Firewall Ban** and **Firewall Event**.

The reporter reads the Fail2Ban database and, when `firewall_reporter_access_log` is set, the new lines of the nginx access log. It posts both to `press.api.firewall.report`. Press answers with two lists. For each ban that an operator lifted with **Unban**, the reporter runs `fail2ban-client unbanip`. For each IP that an operator blocked with **Block Forever**, or added by hand in **Firewall Ban**, it bans the IP in the jail `forever_jail` (default `easytouch-repeat`). That jail must have `bantime = -1`, so the ban lasts until someone lifts it.

Press also returns `blocklist`: every IP with an Active or Block Requested ban on **any** server. The reporter keeps the ipset `press-blocklist` equal to that list and drops it in `INPUT` and, where Docker runs, in `DOCKER-USER`. So an IP banned on the proxy is blocked on every server within a minute, and is let in again when its ban ends. It never adds private IPs or `fail2ban_ignore_ips`. A server without Fail2Ban reports no bans of its own but still enforces the list.

A request counts as an event when it matches one of these rules:

- `scanner`: a probe for `.env`, `.git`, WordPress or PHP files that was refused
- `login`: a failed login (HTTP 401)
- `secret`: a call to `get_password`, the System Console or the backup files
- `repeated`: one IP called one path `repeat_threshold` times (default 300) in one run

## Variables

- `server`: the name of the server in Press
- `firewall_reporter_press_url`: the Press URL
- `firewall_reporter_api_key`, `firewall_reporter_api_secret`: keys of a user with only the **Press Firewall Reporter** role. Do not use Administrator keys.
- `fail2ban_ignore_ips`: `press.security.fail2ban.ignore_ips()`. The reporter never reports these IPs as events.
- `firewall_reporter_access_log`: set it on proxies, for example `/var/log/nginx/access.log`
- `firewall_reporter_utc_offset_hours`: the offset of the Press time zone, `3` for Africa/Mogadishu

## Run

```bash
ansible-playbook -i '<server-ip>,' -u root \
  -e server=<server-name> \
  -e firewall_reporter_press_url=https://<press-host> \
  -e firewall_reporter_api_key=<key> -e firewall_reporter_api_secret=<secret> \
  -e "fail2ban_ignore_ips='<ignore list>'" \
  apps/press/press/playbooks/firewall_reporter.yml
```

The reporter logs to `/var/log/press-firewall-reporter.log`. On its first run it starts at the end of the access log, so it never sends old requests.
