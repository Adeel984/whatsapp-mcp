import logging
import os
import sys
from typing import List, Dict, Any, Optional
from mcp.server.fastmcp import FastMCP
from whatsapp import (
    search_contacts as whatsapp_search_contacts,
    list_messages as whatsapp_list_messages,
    list_chats as whatsapp_list_chats,
    get_chat as whatsapp_get_chat,
    get_direct_chat_by_contact as whatsapp_get_direct_chat_by_contact,
    get_contact_chats as whatsapp_get_contact_chats,
    get_last_interaction as whatsapp_get_last_interaction,
    get_message_context as whatsapp_get_message_context,
    send_message as whatsapp_send_message,
    send_file as whatsapp_send_file,
    send_audio_message as whatsapp_audio_voice_message,
    download_media as whatsapp_download_media
)

# MCP_TOKEN set -> serve over HTTP at /<MCP_TOKEN>/mcp (the secret URL is the auth).
# Unset -> stdio, for local use as before.
MCP_TOKEN = os.environ.get("MCP_TOKEN")
if MCP_TOKEN is not None and (len(MCP_TOKEN) < 32 or not MCP_TOKEN.isalnum()):
    sys.exit("MCP_TOKEN must be at least 32 letters/digits, e.g. `openssl rand -hex 32`")
if MCP_TOKEN:
    logging.getLogger("uvicorn.access").addFilter(lambda record: False)  # access log would print the secret URL

# ponytail: secret-URL auth, fine for one owner; switch to OAuth (auth= / token_verifier=) before sharing with others
mcp = FastMCP(
    "whatsapp",
    host=os.environ.get("MCP_HOST", "0.0.0.0"),
    port=int(os.environ.get("MCP_PORT", "8000")),
    streamable_http_path=f"/{MCP_TOKEN}/mcp",
) if MCP_TOKEN else FastMCP("whatsapp")

QR_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer"><meta name="robots" content="noindex">
{refresh}<title>Link WhatsApp</title>
<style>
:root{{color-scheme:light dark;font-family:system-ui,sans-serif}}
body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px;box-sizing:border-box}}
main{{max-width:22rem;text-align:center}}
h1{{font-size:1.25rem;margin:0 0 .75rem}}
p{{margin:.5rem 0;line-height:1.5}}
.hint{{opacity:.7;font-size:.875rem}}
img{{display:block;width:100%;max-width:18rem;margin:0 auto 1rem;background:#fff;image-rendering:pixelated}}
a{{color:inherit}}
button{{font:inherit;margin:1rem 0 .5rem;padding:.5rem 1.25rem;border:1px solid currentColor;border-radius:6px;
  background:none;color:light-dark(#b3261e,#ff8a80);cursor:pointer}}
button:hover{{background:light-dark(#b3261e14,#ff8a801f)}}
</style></head><body><main>{body}</main></body></html>"""

if MCP_TOKEN:
    import html
    import httpx
    from starlette.requests import Request
    from starlette.responses import HTMLResponse
    from whatsapp import WHATSAPP_API_BASE_URL

    @mcp.custom_route(f"/{MCP_TOKEN}/qr", methods=["GET"])
    async def qr_page(request: Request) -> HTMLResponse:
        """Browser page for linking WhatsApp: shows the bridge's current QR code and reloads itself."""
        try:
            async with httpx.AsyncClient(timeout=5) as http:
                state = (await http.get(f"{WHATSAPP_API_BASE_URL}/qr")).json()
        except (httpx.HTTPError, ValueError):
            state = {"status": "unreachable"}

        refresh = '<meta http-equiv="refresh" content="5">\n'
        status = state.get("status")
        if status == "linked":
            refresh = ""
            body = ("<h1>WhatsApp is linked</h1><p>Claude can read and send messages on this account.</p>"
                    f'<form method="post" action="/{MCP_TOKEN}/qr/logout" '
                    """onsubmit="return confirm('Log out of WhatsApp on this server? The synced messages will be deleted.')">"""
                    '<button type="submit">Log out</button></form>'
                    '<p class="hint">Unlinks this server from WhatsApp and deletes the messages it synced. '
                    "You can link again afterwards.</p>")
        elif status == "scan":
            body = (f'<img src="data:image/png;base64,{state["png"]}" alt="WhatsApp pairing QR code">'
                    "<h1>Link WhatsApp</h1>"
                    "<p>On your phone, open WhatsApp → Settings → Linked devices → Link a device, and scan this code.</p>"
                    '<p class="hint">The code changes every 20 seconds. This page updates itself.</p>')
        elif status == "waiting":
            body = '<h1>Getting a new code…</h1><p class="hint">This takes a few seconds.</p>'
        else:
            body = "<h1>Can't reach the WhatsApp bridge</h1><p class=\"hint\">Retrying every few seconds.</p>"
        return HTMLResponse(QR_PAGE.format(refresh=refresh, body=body), headers={"Cache-Control": "no-store"})

    @mcp.custom_route(f"/{MCP_TOKEN}/qr/logout", methods=["POST"])
    async def qr_logout(request: Request) -> HTMLResponse:
        """Log out of WhatsApp (the bridge deletes the synced data and restarts pairing), then return to the QR page."""
        back = f"/{MCP_TOKEN}/qr"
        try:
            async with httpx.AsyncClient(timeout=15) as http:
                resp = await http.post(f"{WHATSAPP_API_BASE_URL}/logout")
            # 409: already not linked, nothing to log out
            error = None if resp.is_success or resp.status_code == 409 else resp.json().get("error", resp.text)
        except (httpx.HTTPError, ValueError) as e:
            error = str(e) or type(e).__name__
        if error:
            body = (f'<h1>Couldn\'t log out</h1><p class="hint">{html.escape(error)}</p>'
                    f'<p><a href="{back}">Back</a></p>')
            return HTMLResponse(QR_PAGE.format(refresh="", body=body), status_code=502, headers={"Cache-Control": "no-store"})
        body = '<h1>Logged out</h1><p class="hint">The synced messages were deleted. Getting a new QR code…</p>'
        refresh = f'<meta http-equiv="refresh" content="3;url={back}">\n'
        return HTMLResponse(QR_PAGE.format(refresh=refresh, body=body), headers={"Cache-Control": "no-store"})

# structured_output=False: the return hints below don't match what the functions return (str, dataclasses),
# and mcp>=1.10 rejects mismatches. Send results as JSON text, as mcp 1.6 did.
@mcp.tool(structured_output=False)
def search_contacts(query: str) -> List[Dict[str, Any]]:
    """Search WhatsApp contacts by name or phone number.
    
    Args:
        query: Search term to match against contact names or phone numbers
    """
    contacts = whatsapp_search_contacts(query)
    return contacts

@mcp.tool(structured_output=False)
def list_messages(
    after: Optional[str] = None,
    before: Optional[str] = None,
    sender_phone_number: Optional[str] = None,
    chat_jid: Optional[str] = None,
    query: Optional[str] = None,
    limit: int = 20,
    page: int = 0,
    include_context: bool = True,
    context_before: int = 1,
    context_after: int = 1
) -> List[Dict[str, Any]]:
    """Get WhatsApp messages matching specified criteria with optional context.
    
    Args:
        after: Optional ISO-8601 date/time to only return messages after it. Times are UTC unless the value has an offset (e.g. 2026-12-14T17:00:00+05:00)
        before: Optional ISO-8601 date/time to only return messages before it. Times are UTC unless the value has an offset
        sender_phone_number: Optional phone number (or LID) to filter messages by sender
        chat_jid: Optional chat JID to filter messages by chat; a phone JID also matches the person's LID chat
        query: Optional search term to filter messages by content
        limit: Maximum number of messages to return (default 20)
        page: Page number for pagination (default 0)
        include_context: Whether to include messages before and after matches (default True)
        context_before: Number of messages to include before each match (default 1)
        context_after: Number of messages to include after each match (default 1)
    """
    messages = whatsapp_list_messages(
        after=after,
        before=before,
        sender_phone_number=sender_phone_number,
        chat_jid=chat_jid,
        query=query,
        limit=limit,
        page=page,
        include_context=include_context,
        context_before=context_before,
        context_after=context_after
    )
    return messages

@mcp.tool(structured_output=False)
def list_chats(
    query: Optional[str] = None,
    limit: int = 20,
    page: int = 0,
    include_last_message: bool = True,
    sort_by: str = "last_active"
) -> List[Dict[str, Any]]:
    """Get WhatsApp chats matching specified criteria.
    
    Args:
        query: Optional search term to filter chats by name or JID
        limit: Maximum number of chats to return (default 20)
        page: Page number for pagination (default 0)
        include_last_message: Whether to include the last message in each chat (default True)
        sort_by: Field to sort results by, either "last_active" or "name" (default "last_active")
    """
    chats = whatsapp_list_chats(
        query=query,
        limit=limit,
        page=page,
        include_last_message=include_last_message,
        sort_by=sort_by
    )
    return chats

@mcp.tool(structured_output=False)
def get_chat(chat_jid: str, include_last_message: bool = True) -> Dict[str, Any]:
    """Get WhatsApp chat metadata by JID.
    
    Args:
        chat_jid: The JID of the chat to retrieve
        include_last_message: Whether to include the last message (default True)
    """
    chat = whatsapp_get_chat(chat_jid, include_last_message)
    return chat

@mcp.tool(structured_output=False)
def get_direct_chat_by_contact(sender_phone_number: str) -> Dict[str, Any]:
    """Get WhatsApp chat metadata by sender phone number.
    
    Args:
        sender_phone_number: The phone number to search for
    """
    chat = whatsapp_get_direct_chat_by_contact(sender_phone_number)
    return chat

@mcp.tool(structured_output=False)
def get_contact_chats(jid: str, limit: int = 20, page: int = 0) -> List[Dict[str, Any]]:
    """Get all WhatsApp chats involving the contact.
    
    Args:
        jid: The contact's JID to search for
        limit: Maximum number of chats to return (default 20)
        page: Page number for pagination (default 0)
    """
    chats = whatsapp_get_contact_chats(jid, limit, page)
    return chats

@mcp.tool(structured_output=False)
def get_last_interaction(jid: str) -> str:
    """Get most recent WhatsApp message involving the contact.
    
    Args:
        jid: The JID of the contact to search for
    """
    message = whatsapp_get_last_interaction(jid)
    return message

@mcp.tool(structured_output=False)
def get_message_context(
    message_id: str,
    before: int = 5,
    after: int = 5
) -> Dict[str, Any]:
    """Get context around a specific WhatsApp message.
    
    Args:
        message_id: The ID of the message to get context for
        before: Number of messages to include before the target message (default 5)
        after: Number of messages to include after the target message (default 5)
    """
    context = whatsapp_get_message_context(message_id, before, after)
    return context

@mcp.tool(structured_output=False)
def send_message(
    recipient: str,
    message: str
) -> Dict[str, Any]:
    """Send a WhatsApp message to a person or group. For group chats use the JID.

    Args:
        recipient: The recipient - either a phone number with country code but no + or other symbols,
                 or a JID (e.g., "123456789@s.whatsapp.net" or a group JID like "123456789@g.us")
        message: The message text to send
    
    Returns:
        A dictionary containing success status and a status message
    """
    # Validate input
    if not recipient:
        return {
            "success": False,
            "message": "Recipient must be provided"
        }
    
    # Call the whatsapp_send_message function with the unified recipient parameter
    success, status_message = whatsapp_send_message(recipient, message)
    return {
        "success": success,
        "message": status_message
    }

@mcp.tool(structured_output=False)
def send_file(recipient: str, media_path: str) -> Dict[str, Any]:
    """Send a file such as a picture, raw audio, video or document via WhatsApp to the specified recipient. For group messages use the JID.
    
    Args:
        recipient: The recipient - either a phone number with country code but no + or other symbols,
                 or a JID (e.g., "123456789@s.whatsapp.net" or a group JID like "123456789@g.us")
        media_path: The absolute path to the media file to send (image, video, document)
    
    Returns:
        A dictionary containing success status and a status message
    """
    
    # Call the whatsapp_send_file function
    success, status_message = whatsapp_send_file(recipient, media_path)
    return {
        "success": success,
        "message": status_message
    }

@mcp.tool(structured_output=False)
def send_audio_message(recipient: str, media_path: str) -> Dict[str, Any]:
    """Send any audio file as a WhatsApp audio message to the specified recipient. For group messages use the JID. If it errors due to ffmpeg not being installed, use send_file instead.
    
    Args:
        recipient: The recipient - either a phone number with country code but no + or other symbols,
                 or a JID (e.g., "123456789@s.whatsapp.net" or a group JID like "123456789@g.us")
        media_path: The absolute path to the audio file to send (will be converted to Opus .ogg if it's not a .ogg file)
    
    Returns:
        A dictionary containing success status and a status message
    """
    success, status_message = whatsapp_audio_voice_message(recipient, media_path)
    return {
        "success": success,
        "message": status_message
    }

@mcp.tool(structured_output=False)
def download_media(message_id: str, chat_jid: str) -> Dict[str, Any]:
    """Download media from a WhatsApp message and get the local file path.
    
    Args:
        message_id: The ID of the message containing the media
        chat_jid: The JID of the chat containing the message
    
    Returns:
        A dictionary containing success status, a status message, and the file path if successful
    """
    file_path = whatsapp_download_media(message_id, chat_jid)
    
    if file_path:
        return {
            "success": True,
            "message": "Media downloaded successfully",
            "file_path": file_path
        }
    else:
        return {
            "success": False,
            "message": "Failed to download media"
        }

if __name__ == "__main__":
    # Initialize and run the server
    mcp.run(transport="streamable-http" if MCP_TOKEN else "stdio")