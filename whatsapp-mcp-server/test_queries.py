"""Self-check for the query layer: phone-number vs LID lookups and time-zone-aware filters.

Run: uv run python test_queries.py
"""
import os
import sqlite3
import tempfile

store = tempfile.mkdtemp()
os.environ["MESSAGES_DB_PATH"] = os.path.join(store, "messages.db")

msgs = sqlite3.connect(os.environ["MESSAGES_DB_PATH"])
msgs.executescript("""
CREATE TABLE chats (jid TEXT PRIMARY KEY, name TEXT, last_message_time TIMESTAMP);
CREATE TABLE messages (id TEXT, chat_jid TEXT, sender TEXT, content TEXT, timestamp TIMESTAMP, is_from_me BOOLEAN,
    media_type TEXT, filename TEXT, url TEXT, media_key BLOB, file_sha256 BLOB, file_enc_sha256 BLOB, file_length INTEGER,
    PRIMARY KEY (id, chat_jid));
-- Ali's chat is stored under his LID (555), as WhatsApp now does; his phone is 923001234567
INSERT INTO chats VALUES ('555@lid', 'Ali Khan', '2026-12-14 12:27:00+00:00'),
                         ('0@s.whatsapp.net', '0', '2026-12-01 10:00:00+00:00'),
                         ('120363@g.us', 'Padel group', '2026-12-07 09:00:00+00:00');
INSERT INTO messages (id, chat_jid, sender, content, timestamp, is_from_me) VALUES
    ('in1', '555@lid', '555', 'reply from Ali', '2026-12-14 12:23:00+00:00', 0),
    ('out1', '555@lid', '923390000000', 'sent via Claude', '2026-12-14 12:27:00+00:00', 1),
    ('g1', '120363@g.us', '555', 'Ali in the group', '2026-12-07 09:00:00+00:00', 0);
""")
msgs.commit()
wa = sqlite3.connect(os.path.join(store, "whatsapp.db"))
wa.executescript("CREATE TABLE whatsmeow_lid_map (lid TEXT PRIMARY KEY, pn TEXT UNIQUE); INSERT INTO whatsmeow_lid_map VALUES ('555', '923001234567');")
wa.commit()

import whatsapp as w  # noqa: E402  (reads MESSAGES_DB_PATH at import)

PHONE, PHONE_JID = "923001234567", "923001234567@s.whatsapp.net"


def count(output: str) -> int:
    return output.count("2026-12-")


assert sorted(w.user_ids("+92 300 1234567")) == ["555", PHONE]
assert count(w.list_messages(chat_jid=PHONE_JID, include_context=False)) == 2, "phone JID finds the LID chat"
assert count(w.list_messages(chat_jid="555@lid", include_context=False)) == 2
assert count(w.list_messages(sender_phone_number=PHONE, include_context=False)) == 2, "his messages: 1:1 and group"
# 17:00 in Pakistan (+05:00) is 12:00 UTC: both of today's messages are after it, only 12:27 is after 17:25
assert count(w.list_messages(after="2026-12-14T17:00:00+05:00", include_context=False)) == 2
assert count(w.list_messages(after="2026-12-14T17:25:00+05:00", include_context=False)) == 1
assert count(w.list_messages(after="2026-12-14T12:25:00", include_context=False)) == 1, "naive time is UTC"
assert count(w.list_messages(before="2026-12-14", include_context=False)) == 1
assert "12:27:00 UTC" in w.list_messages(chat_jid="555@lid", include_context=False), "output says UTC"

assert w.get_direct_chat_by_contact(PHONE).jid == "555@lid"
assert w.get_chat(PHONE_JID).name == "Ali Khan"
chats = w.get_contact_chats(PHONE_JID)
assert sorted(c.jid for c in chats) == ["120363@g.us", "555@lid"], "one row per chat, group included"
assert "12:27:00 UTC" in w.get_last_interaction(PHONE_JID)

contact = w.search_contacts(PHONE)[0]
assert (contact.jid, contact.phone_number) == ("555@lid", PHONE), "LID contact shows the real number"
assert [c.name for c in w.search_contacts("ali")] == ["Ali Khan"]
assert [c.name for c in w.search_contacts("a")] == ["Ali Khan"], "letters don't match the @s.whatsapp.net domain"
assert len(w.list_chats(include_last_message=False)) == 3
print("all query checks pass")
