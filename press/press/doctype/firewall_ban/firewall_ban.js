// Copyright (c) 2026, Frappe and contributors
// For license information, please see license.txt

frappe.ui.form.on('Firewall Ban', {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__('Refresh Who Is'), () =>
			frm.call('fetch_whois').then(() => frm.reload_doc()),
		);
		const ended = ['Expired', 'Unbanned'].includes(frm.doc.status);
		if (frm.doc.status === 'Active') {
			frm.add_custom_button(__('Unban'), () => {
				frappe.confirm(
					__('Lift the ban on {0}? The server unbans it within a minute.', [
						frm.doc.ip,
					]),
					() => frm.call('request_unban').then(() => frm.reload_doc()),
				);
			});
		}
		if (ended || (frm.doc.status === 'Active' && !frm.doc.forever)) {
			frm.add_custom_button(__('Block Forever'), () => block_forever(frm));
		}
	},
});

function block_forever(frm) {
	frappe.confirm(
		__(
			'Block {0} on all ports until someone unbans it? The server applies it within a minute.',
			[frm.doc.ip],
		),
		() =>
			frm
				.call('block_forever')
				.then((r) => frappe.set_route('Form', 'Firewall Ban', r.message)),
	);
}
