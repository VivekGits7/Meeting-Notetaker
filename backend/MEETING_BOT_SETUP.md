# Meeting bot identity and MOM delivery

## Remove the Unverified label

Teams and Google Meet assign participant trust labels. The bot name and image cannot override them. For signed-in joins:

1. Create a dedicated Teams account for the bot. If meetings are hosted in the same Microsoft 365 tenant, use an account in that tenant. An account from another tenant may show an External or Guest label instead of no label.
2. Create a dedicated Google Workspace bot user and complete the Attendee Google Meet SSO setup.
3. Set the profile photo on both accounts to [`assets/bot-avatar.png`](assets/bot-avatar.png). The `bot_image` sent in Attendee's create-bot request shows this image in the bot's video tile; it does not set the platform account's profile photo.
4. In Attendee, create a Teams bot login group and a Google Meet bot login group containing those accounts. Set `ATTENDEE_TEAMS_LOGIN_GROUP` and `ATTENDEE_MEET_LOGIN_GROUP` in `backend/.env` to their exact group names, then restart the backend. When a group is configured, the create-bot request uses `use_login: true` for that platform.
5. Join one meeting on each platform and check the participant list. Meeting organizer policies and tenant trust settings still control the final label.

Attendee's platform setup instructions are in [`../attendee/docs/signed_in_bots.md`](../attendee/docs/signed_in_bots.md).

## Send MOM to the person who added the bot

For a meeting created in the app, the signed-in user's email is the only MOM recipient. API key callers must provide one allowed recipient email. The recipient is saved with the meeting.

For Teams calendar invitations, the backend reads the notetaker mailbox's invitation message and matches its linked calendar event. The invitation sender becomes the only MOM recipient. Give the Microsoft Entra app `Calendars.Read` and `Mail.Read` application permissions with admin consent. Limit the app's mailbox access to the notetaker mailbox according to your Microsoft 365 policy.

The invitation must still be in the mailbox and within `TEAMS_INVITE_LOOKBACK_DAYS`. If it cannot be matched, has an email outside the allowed domains, or Graph mail access is unavailable, the bot still joins but MOM email is skipped. The meeting detail reports `email_status: skipped`. No shared mailbox receives a fallback copy. If mailbox access is fixed before the meeting ends, the backend retries sender lookup before sending MOM.

Set `ALLOWED_EMAIL_DOMAINS` to the domains that may receive MOM. Signed-in users on `SIGNUP_EMAIL_DOMAINS` are also allowed. Existing meetings keep their saved recipient.
