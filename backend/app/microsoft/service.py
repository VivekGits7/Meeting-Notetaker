import base64
import html
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlparse

import httpx
from jose import JWTError, jwt

from app.config import settings
from app.error import ExternalServiceException
from app.logger import get_logger

logger = get_logger(__name__)

GRAPH_URL = "https://graph.microsoft.com/v1.0"
MEETING_UPDATE_TYPES = {"fullUpdate", "informationalUpdate", "silentUpdate", "outdated"}
TEAMS_LINK = re.compile(
    r"https://(?:[a-z0-9-]+\.)?teams\.microsoft\.com/l/meetup-join/[^\s\"'<>]+", re.I
)


def _is_teams_url(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (
        host in {"teams.microsoft.com", "teams.live.com"}
        or host.endswith(".teams.microsoft.com")
    )


@dataclass(frozen=True)
class CalendarEvent:
    event_id: str
    title: str
    meeting_url: str
    start_at: datetime
    end_at: datetime
    organizer_email: str | None
    is_recurring: bool = False


@dataclass(frozen=True)
class EventAttendee:
    name: str
    email: str


@dataclass(frozen=True)
class TeamsCallInvite:
    call_id: str
    meeting_url: str
    inviter_id: str | None


@dataclass(frozen=True)
class GraphSubscription:
    subscription_id: str
    resource: str
    notification_url: str
    expires_at: datetime


@dataclass(frozen=True)
class InviteMessage:
    message_id: str
    sender_email: str | None
    event_id: str
    title: str
    meeting_url: str
    start_at: datetime
    end_at: datetime
    received_at: datetime
    is_series: bool
    is_rescheduled: bool
    is_update_only: bool


_call_signing_keys: dict = {"keys": None, "fetched_at": 0.0}


async def _graph_token(client: httpx.AsyncClient) -> str:
    auth = await client.post(
        f"https://login.microsoftonline.com/{settings.MICROSOFT_TENANT_ID}/oauth2/v2.0/token",
        data={
            "client_id": settings.MICROSOFT_CLIENT_ID,
            "client_secret": settings.MICROSOFT_CLIENT_SECRET,
            "grant_type": "client_credentials",
            "scope": "https://graph.microsoft.com/.default",
        },
    )
    if auth.status_code != 200:
        raise ExternalServiceException(
            f"Microsoft sign-in failed with HTTP {auth.status_code}"
        )
    return auth.json()["access_token"]


def _graph_error(response: httpx.Response) -> str:
    try:
        error = response.json().get("error", {})
    except ValueError:
        return f"HTTP {response.status_code}"
    return f"HTTP {response.status_code} {error.get('code', '')} {error.get('message', '')[:200]}".strip()


def _subscription(data: dict) -> GraphSubscription:
    return GraphSubscription(
        subscription_id=data["id"],
        resource=data.get("resource") or "",
        notification_url=data.get("notificationUrl") or "",
        expires_at=_utc_date({"dateTime": data["expirationDateTime"]}),
    )


async def list_subscriptions() -> list[GraphSubscription]:
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            token = await _graph_token(client)
            url = f"{GRAPH_URL}/subscriptions"
            subscriptions: list[GraphSubscription] = []
            while url:
                response = await client.get(
                    url, headers={"Authorization": f"Bearer {token}"}
                )
                if response.status_code != 200:
                    raise ExternalServiceException(
                        f"Microsoft subscription list failed with {_graph_error(response)}"
                    )
                page = response.json()
                subscriptions.extend(map(_subscription, page.get("value", [])))
                url = page.get("@odata.nextLink")
                if url and not url.startswith(f"{GRAPH_URL}/"):
                    raise ExternalServiceException(
                        "Microsoft subscriptions returned an invalid page URL"
                    )
            return subscriptions
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ExternalServiceException(
                "Could not list the Microsoft subscriptions"
            ) from exc


async def create_subscription(
    resource: str,
    change_type: str,
    notification_url: str,
    client_state: str,
    expires_at: datetime,
) -> GraphSubscription:
    body = {
        "changeType": change_type,
        "notificationUrl": notification_url,
        "resource": resource,
        "expirationDateTime": expires_at.isoformat(),
        "clientState": client_state,
    }
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            token = await _graph_token(client)
            response = await client.post(
                f"{GRAPH_URL}/subscriptions",
                json=body,
                headers={"Authorization": f"Bearer {token}"},
            )
            if response.status_code != 201:
                raise ExternalServiceException(
                    f"Microsoft subscription failed with {_graph_error(response)}"
                )
            return _subscription(response.json())
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ExternalServiceException(
                "Could not create the Microsoft subscription"
            ) from exc


async def renew_subscription(
    subscription_id: str, expires_at: datetime
) -> GraphSubscription | None:
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            token = await _graph_token(client)
            response = await client.patch(
                f"{GRAPH_URL}/subscriptions/{quote(subscription_id, safe='')}",
                json={"expirationDateTime": expires_at.isoformat()},
                headers={"Authorization": f"Bearer {token}"},
            )
            if response.status_code == 404:
                return None
            if response.status_code != 200:
                raise ExternalServiceException(
                    f"Microsoft subscription renewal failed with {_graph_error(response)}"
                )
            return _subscription(response.json())
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ExternalServiceException(
                "Could not renew the Microsoft subscription"
            ) from exc


async def delete_subscription(subscription_id: str) -> None:
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            token = await _graph_token(client)
            response = await client.delete(
                f"{GRAPH_URL}/subscriptions/{quote(subscription_id, safe='')}",
                headers={"Authorization": f"Bearer {token}"},
            )
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ExternalServiceException(
                "Could not remove the Microsoft subscription"
            ) from exc
    if response.status_code not in (204, 404):
        raise ExternalServiceException(
            f"Microsoft subscription removal failed with {_graph_error(response)}"
        )


async def send_email_from_mailbox(
    to_email: str,
    subject: str,
    html_body: str,
    text_attachments: dict[str, str] | None = None,
) -> None:
    mailbox = quote(str(settings.TEAMS_CALENDAR_MAILBOX), safe="")
    message = {
        "subject": subject,
        "body": {"contentType": "HTML", "content": html_body},
        "toRecipients": [{"emailAddress": {"address": to_email}}],
        "attachments": [
            {
                "@odata.type": "#microsoft.graph.fileAttachment",
                "name": name,
                "contentType": "text/plain",
                "contentBytes": base64.b64encode(content.encode("utf-8")).decode(
                    "ascii"
                ),
            }
            for name, content in (text_attachments or {}).items()
        ],
    }
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            token = await _graph_token(client)
            response = await client.post(
                f"{GRAPH_URL}/users/{mailbox}/sendMail",
                json={"message": message, "saveToSentItems": True},
                headers={"Authorization": f"Bearer {token}"},
            )
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            logger.error(f"Email to {to_email} failed: {type(exc).__name__}")
            raise ExternalServiceException("Could not send the email") from exc
    if response.status_code != 202:
        try:
            error_code = response.json().get("error", {}).get("code", "")
        except ValueError:
            error_code = ""
        logger.error(
            f"Email to {to_email} failed with HTTP {response.status_code} {error_code}".rstrip()
        )
        raise ExternalServiceException("Could not send the email")
    logger.debug(
        f"Minutes email sent to {to_email} from {settings.TEAMS_CALENDAR_MAILBOX}"
    )


async def list_event_attendees(event_id: str) -> list[EventAttendee]:
    mailbox = quote(str(settings.TEAMS_CALENDAR_MAILBOX), safe="")
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            token = await _graph_token(client)
            response = await client.get(
                f"{GRAPH_URL}/users/{mailbox}/events/{quote(event_id, safe='')}",
                params={"$select": "organizer,attendees"},
                headers={
                    "Authorization": f"Bearer {token}",
                    "Prefer": 'IdType="ImmutableId"',
                },
            )
            if response.status_code != 200:
                raise ExternalServiceException(
                    f"Microsoft event read failed with HTTP {response.status_code}"
                )
            event = response.json()
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ExternalServiceException(
                "Could not read the Microsoft event"
            ) from exc
    people = [event.get("organizer") or {}] + [
        attendee
        for attendee in event.get("attendees") or []
        if attendee.get("type") != "resource"
    ]
    attendees: list[EventAttendee] = []
    for person in people:
        address = person.get("emailAddress") or {}
        if address.get("address"):
            attendees.append(
                EventAttendee(name=address.get("name") or "", email=address["address"])
            )
    return attendees


async def find_invitation_sender(event_id: str) -> str | None:
    mailbox = quote(str(settings.TEAMS_CALENDAR_MAILBOX), safe="")
    cutoff = datetime.now(timezone.utc) - timedelta(
        days=settings.TEAMS_INVITE_LOOKBACK_DAYS
    )
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            token = await _graph_token(client)
            headers = {
                "Authorization": f"Bearer {token}",
                "Prefer": 'IdType="ImmutableId"',
            }
            event = await client.get(
                f"{GRAPH_URL}/users/{mailbox}/events/{quote(event_id, safe='')}",
                params={"$select": "seriesMasterId"},
                headers=headers,
            )
            # A repeating meeting is invited once for the whole series, so every day also matches the series invite.
            event_ids = {event_id}
            if event.status_code == 200 and event.json().get("seriesMasterId"):
                event_ids.add(event.json()["seriesMasterId"])
            url = f"{GRAPH_URL}/users/{mailbox}/mailFolders/inbox/messages"
            params = {
                "$filter": f"receivedDateTime ge {cutoff.isoformat()}",
                "$orderby": "receivedDateTime asc",
                "$select": "id,receivedDateTime,sender",
                "$expand": "microsoft.graph.eventMessage/event($select=id)",
                "$top": "100",
            }
            while url:
                response = await client.get(url, params=params, headers=headers)
                if response.status_code != 200:
                    raise ExternalServiceException(
                        f"Microsoft invitation read failed with HTTP {response.status_code}"
                    )
                page = response.json()
                for message in page.get("value", []):
                    if (
                        message.get("@odata.type")
                        == "#microsoft.graph.eventMessageRequest"
                        and (message.get("event") or {}).get("id") in event_ids
                    ):
                        return (
                            (message.get("sender") or {}).get("emailAddress") or {}
                        ).get("address")
                url = page.get("@odata.nextLink")
                if url and not url.startswith(f"{GRAPH_URL}/"):
                    raise ExternalServiceException(
                        "Microsoft mailbox returned an invalid page URL"
                    )
                params = None
            return None
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ExternalServiceException(
                "Could not read the Microsoft invitation"
            ) from exc


def _utc_date(value: dict) -> datetime:
    parsed = datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00"))
    return (
        parsed.replace(tzinfo=timezone.utc)
        if parsed.tzinfo is None
        else parsed.astimezone(timezone.utc)
    )


def _meeting_url(event: dict) -> str | None:
    url = (event.get("onlineMeeting") or {}).get("joinUrl")
    if url and _is_teams_url(url):
        return url
    body = html.unescape((event.get("body") or {}).get("content") or "")
    match = TEAMS_LINK.search(body)
    if match:
        url = match.group(0).rstrip(".,;)")
        if _is_teams_url(url):
            return url
    return None


def parse_calendar_event(event: dict) -> CalendarEvent | None:
    if event.get("isCancelled") or event.get("isAllDay"):
        return None
    if (event.get("responseStatus") or {}).get("response") == "declined":
        return None
    url = _meeting_url(event)
    if not url:
        return None
    start_at, end_at = _utc_date(event["start"]), _utc_date(event["end"])
    if end_at <= datetime.now(timezone.utc):
        return None
    organizer = (event.get("organizer") or {}).get("emailAddress") or {}
    return CalendarEvent(
        event_id=event["id"],
        title=(event.get("subject") or "Teams meeting")[:255],
        meeting_url=url,
        start_at=start_at,
        end_at=end_at,
        organizer_email=organizer.get("address"),
        is_recurring=bool(event.get("seriesMasterId"))
        or event.get("type") in {"occurrence", "exception"},
    )


def parse_invite_message(message: dict) -> InviteMessage | None:
    event = message.get("event") or {}
    if (
        message.get("@odata.type") != "#microsoft.graph.eventMessageRequest"
        or not event.get("id")
        or event.get("isCancelled")
    ):
        return None
    url = _meeting_url(event)
    if not url or not event.get("start") or not event.get("end"):
        return None
    sender = ((message.get("sender") or {}).get("emailAddress") or {}).get("address")
    start_at = _utc_date(event["start"])
    # Graph fills the previous start on every invite, so only a different time means the meeting moved.
    previous = message.get("previousStartDateTime") or {}
    # A forward keeps the FW prefix, an organizer edit to an invite the mailbox already has does not.
    is_forward = (message.get("subject") or "").strip().lower().startswith(("fw:", "fwd:"))
    return InviteMessage(
        message_id=message["id"],
        sender_email=sender.lower() if sender else None,
        event_id=event["id"],
        title=(event.get("subject") or "Teams meeting")[:255],
        meeting_url=url,
        start_at=start_at,
        end_at=_utc_date(event["end"]),
        received_at=_utc_date({"dateTime": message["receivedDateTime"]}),
        is_series=event.get("type") == "seriesMaster",
        is_rescheduled=bool(previous.get("dateTime")) and _utc_date(previous) != start_at,
        is_update_only=not is_forward
        and message.get("meetingRequestType") in MEETING_UPDATE_TYPES,
    )


async def list_recent_invites(since: datetime) -> list[InviteMessage]:
    mailbox = quote(str(settings.TEAMS_CALENDAR_MAILBOX), safe="")
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            token = await _graph_token(client)
            # Exchange moves a forward for a meeting the mailbox already has to Deleted Items, so every folder is read.
            url = f"{GRAPH_URL}/users/{mailbox}/messages"
            params = {
                "$filter": f"receivedDateTime ge {since.isoformat()}",
                "$orderby": "receivedDateTime asc",
                "$select": "id,receivedDateTime,sender,subject,microsoft.graph.eventMessageRequest/previousStartDateTime,microsoft.graph.eventMessageRequest/meetingRequestType",
                "$expand": "microsoft.graph.eventMessage/event($select=id,subject,start,end,type,isCancelled,onlineMeeting,body)",
                "$top": "50",
            }
            headers = {
                "Authorization": f"Bearer {token}",
                "Prefer": 'outlook.timezone="UTC", IdType="ImmutableId"',
            }
            invites: list[InviteMessage] = []
            while url:
                response = await client.get(url, params=params, headers=headers)
                if response.status_code != 200:
                    raise ExternalServiceException(
                        f"Microsoft invitation read failed with HTTP {response.status_code}"
                    )
                page = response.json()
                invites.extend(
                    invite
                    for invite in map(parse_invite_message, page.get("value", []))
                    if invite
                )
                url = page.get("@odata.nextLink")
                if url and not url.startswith(f"{GRAPH_URL}/"):
                    raise ExternalServiceException(
                        "Microsoft mailbox returned an invalid page URL"
                    )
                params = None
            return invites
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ExternalServiceException(
                "Could not read the Microsoft invitations"
            ) from exc


async def list_calendar_events() -> tuple[
    list[CalendarEvent], set[str], datetime, datetime
]:
    now = datetime.now(timezone.utc)
    window_start = now - timedelta(hours=4)
    window_end = now + timedelta(days=settings.TEAMS_CALENDAR_LOOKAHEAD_DAYS)
    mailbox = quote(str(settings.TEAMS_CALENDAR_MAILBOX), safe="")
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            token = await _graph_token(client)
            url = f"{GRAPH_URL}/users/{mailbox}/calendar/calendarView"
            params = {
                "startDateTime": window_start.isoformat(),
                "endDateTime": window_end.isoformat(),
                "$select": "id,subject,start,end,isCancelled,isAllDay,responseStatus,organizer,onlineMeeting,body,seriesMasterId,type",
                "$top": "100",
            }
            headers = {
                "Authorization": f"Bearer {token}",
                "Prefer": 'outlook.timezone="UTC", IdType="ImmutableId"',
            }
            events: list[CalendarEvent] = []
            ids: set[str] = set()
            while url:
                response = await client.get(url, params=params, headers=headers)
                if response.status_code != 200:
                    raise ExternalServiceException(
                        f"Microsoft calendar read failed with HTTP {response.status_code}"
                    )
                page = response.json()
                for raw in page.get("value", []):
                    parsed = parse_calendar_event(raw)
                    if parsed:
                        events.append(parsed)
                        ids.add(parsed.event_id)
                url = page.get("@odata.nextLink")
                if url and not url.startswith(f"{GRAPH_URL}/"):
                    raise ExternalServiceException(
                        "Microsoft calendar returned an invalid page URL"
                    )
                params = None
            return events, ids, window_start, window_end
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ExternalServiceException(
                "Could not read the Microsoft calendar"
            ) from exc


async def _teams_call_keys(client: httpx.AsyncClient, refresh: bool) -> dict:
    expired = (
        time.monotonic() - _call_signing_keys["fetched_at"]
        > settings.TEAMS_CALL_BOT_KEYS_TTL_SECONDS
    )
    if refresh or expired or not _call_signing_keys["keys"]:
        response = await client.get(settings.TEAMS_CALL_BOT_KEYS_URL)
        response.raise_for_status()
        _call_signing_keys.update(keys=response.json(), fetched_at=time.monotonic())
    return _call_signing_keys["keys"]


async def verify_teams_call_token(authorization: str | None) -> bool:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return False
    async with httpx.AsyncClient(timeout=10) as client:
        # Microsoft rotates its signing keys, so one fresh download is allowed before a token is refused.
        for refresh in (False, True):
            try:
                claims = jwt.decode(
                    token.strip(),
                    await _teams_call_keys(client, refresh),
                    algorithms=["RS256"],
                    audience=settings.MICROSOFT_CLIENT_ID,
                    issuer=settings.TEAMS_CALL_BOT_ISSUERS,
                )
            except JWTError:
                continue
            except (httpx.HTTPError, ValueError) as exc:
                logger.error(
                    f"Could not load the Teams call signing keys: {type(exc).__name__}"
                )
                return False
            tenant = claims.get("tid")
            return not tenant or tenant.lower() == settings.MICROSOFT_TENANT_ID.lower()
    return False


def build_teams_join_url(
    thread_id: str, message_id: str, tenant_id: str, organizer_id: str
) -> str:
    context = quote(
        json.dumps({"Tid": tenant_id, "Oid": organizer_id}, separators=(",", ":")),
        safe="",
    )
    return (
        f"https://teams.microsoft.com/l/meetup-join/{quote(thread_id, safe='')}"
        f"/{quote(message_id or '0', safe='')}?context={context}"
    )


def parse_teams_call_invites(body: dict) -> list[TeamsCallInvite]:
    invites: list[TeamsCallInvite] = []
    for notification in body.get("value") or []:
        call = notification.get("resourceData") or {}
        if (
            notification.get("changeType") != "created"
            or call.get("state") != "incoming"
        ):
            continue
        call_id = (notification.get("resourceUrl") or "").rstrip("/").rsplit("/", 1)[-1]
        chat = call.get("chatInfo") or {}
        meeting_info = call.get("meetingInfo") or {}
        organizer = (meeting_info.get("organizer") or {}).get("user") or {}
        tenant_id = organizer.get("tenantId") or call.get("tenantId") or ""
        if not (call_id and chat.get("threadId") and organizer.get("id")):
            logger.warning(
                f"Teams call {call_id or 'unknown'} has no meeting to join, meeting info is {meeting_info.get('@odata.type')}"
            )
            continue
        if tenant_id.lower() != settings.MICROSOFT_TENANT_ID.lower():
            logger.warning(
                f"Teams call {call_id} is for a meeting outside our tenant, ignored"
            )
            continue
        inviter = ((call.get("source") or {}).get("identity") or {}).get("user") or {}
        invites.append(
            TeamsCallInvite(
                call_id=call_id,
                meeting_url=build_teams_join_url(
                    chat["threadId"],
                    chat.get("messageId") or "0",
                    tenant_id,
                    organizer["id"],
                ),
                inviter_id=inviter.get("id"),
            )
        )
    return invites


async def reject_teams_call(call_id: str) -> None:
    async with httpx.AsyncClient(timeout=10) as client:
        try:
            token = await _graph_token(client)
            response = await client.post(
                f"{GRAPH_URL}/communications/calls/{quote(call_id, safe='')}/reject",
                json={"reason": "none"},
                headers={"Authorization": f"Bearer {token}"},
            )
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ExternalServiceException("Could not decline the Teams call") from exc
    if response.status_code not in (200, 202, 204):
        raise ExternalServiceException(
            f"Teams call decline failed with HTTP {response.status_code}"
        )


async def find_user_email(user_id: str) -> str | None:
    async with httpx.AsyncClient(timeout=10) as client:
        try:
            token = await _graph_token(client)
            response = await client.get(
                f"{GRAPH_URL}/users/{quote(user_id, safe='')}",
                params={"$select": "mail,userPrincipalName"},
                headers={"Authorization": f"Bearer {token}"},
            )
            if response.status_code != 200:
                raise ExternalServiceException(
                    f"Microsoft user read failed with HTTP {response.status_code}"
                )
            user = response.json()
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ExternalServiceException("Could not read the Microsoft user") from exc
    return user.get("mail") or user.get("userPrincipalName")


async def find_user_id(email: str) -> str | None:
    async with httpx.AsyncClient(timeout=10) as client:
        try:
            token = await _graph_token(client)
            response = await client.get(
                f"{GRAPH_URL}/users/{quote(email, safe='')}",
                params={"$select": "id"},
                headers={"Authorization": f"Bearer {token}"},
            )
            if response.status_code == 404:
                return None
            if response.status_code != 200:
                raise ExternalServiceException(
                    f"Microsoft user read failed with HTTP {response.status_code}"
                )
            return response.json().get("id")
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ExternalServiceException("Could not read the Microsoft user") from exc
