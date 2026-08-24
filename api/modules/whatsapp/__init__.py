"""Every consumer imports `modules.whatsapp.client` directly.

Re-exporting the same names here gave us a second public surface to keep in
sync by hand, and it had already drifted — `update_message_template` was
missing from it.
"""
