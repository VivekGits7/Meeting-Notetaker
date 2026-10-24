# Meeting Note Taker user test cases

## 1. Logging in

### TC-01 · Log in
- **Use case:** A TCG employee opens the console.
- **Steps:** Open the console link and log in with a TCG email and password.
- **Pass if:** The home page opens with the MEETING / NOTE TAKER header.

### TC-02 · Wrong password
- **Use case:** Only the right password works.
- **Steps:** Log in with a wrong password.
- **Pass if:** An error shows and you stay on the login page.

### TC-03 · Pages need a login
- **Use case:** Nobody sees meetings without logging in.
- **Steps:** Log out, then paste a meeting page link, `/meetings` and `/calendar` into the browser.
- **Pass if:** Each one sends you to the login page.

### TC-04 · Log out
- **Use case:** A shared computer is safe after logging out.
- **Steps:** Log out, then press the browser back button.
- **Pass if:** You land on the login page, not on meeting data.

### TC-05 · Change password
- **Use case:** User changes their own password on the account page.
- **Steps:** Stay logged in on a second browser, change the password on the first one, then log out and log in again with the old and the new password.
- **Pass if:** The old password fails, the new one works, and the second browser is logged out.

### TC-06 · Change password mistakes
- **Use case:** Bad password changes are refused.
- **Steps:** Try a wrong current password, then a confirm that does not match, then a new password equal to the current one.
- **Pass if:** Each shows its own clear error and the password does not change.

### TC-07 · Too many wrong logins
- **Use case:** Password guessing is slowed down.
- **Steps:** Enter a wrong password 11 times within one minute.
- **Pass if:** The page shows "Too many attempts. Please wait a minute and try again." and login works again after a minute.

## 2. Sending the bot from the console

### TC-08 · Teams meeting, join now
- **Use case:** The most common flow.
- **Steps:** Start a Teams meeting, paste its link and a title in the console, leave the join time empty, submit.
- **Pass if:** The console says "Bot is on its way to the meeting", and the bot appears in the meeting within about a minute.

### TC-09 · Google Meet, join now
- **Use case:** Same flow on Google Meet.
- **Steps:** As TC-08 with a Meet link, admit the bot when it asks to join.
- **Pass if:** The bot joins after you admit it and the console shows it in the meeting.

### TC-10 · Wrong kind of link
- **Use case:** Only Teams and Meet are supported.
- **Steps:** Submit a Zoom link, then a normal website link.
- **Pass if:** Both show an error saying only Google Meet and Microsoft Teams links are supported, and no bot is sent.

### TC-11 · Missing title
- **Use case:** Every meeting needs a name for the MOM.
- **Steps:** Submit a link with an empty title, then with only spaces.
- **Pass if:** Both are refused with a title error.

### TC-12 · Join time in the past
- **Use case:** A bot can only be scheduled ahead.
- **Steps:** Submit with a join time earlier than now.
- **Pass if:** Refused with an error saying the join time must be in the future.

### TC-13 · Schedule the bot for later
- **Use case:** User sets up the bot before the meeting.
- **Steps:** Submit a link with a join time about 5 minutes ahead and start the meeting before then.
- **Pass if:** The console says "Bot scheduled for the meeting", the meeting shows on the calendar page, and the bot joins within about a minute of the join time.

### TC-14 · Status follows the bot
- **Use case:** User knows what the bot is doing.
- **Steps:** Keep the meeting page open from sending the bot until the MOM is ready.
- **Pass if:** The status moves through scheduled or joining, in progress, processing and completed, without reloading the page.

## 3. Inside the meeting

### TC-15 · Bot name
- **Use case:** People know who the bot is.
- **Steps:** Open the participant list after the bot joins.
- **Pass if:** It shows TCG Notetaker.

### TC-16 · Bot picture
- **Use case:** The bot shows the TCG avatar on its video tile.
- **Steps:** Look at the bot's tile in the meeting.
- **Pass if:** The avatar shows, not a blank tile.

### TC-17 · Hello chat message
- **Use case:** Everyone is told the meeting is being noted.
- **Steps:** Open the meeting chat after the bot joins.
- **Pass if:** The bot posts "Hi everyone, TCG Notetaker is here to take notes for this meeting."

### TC-18 · Live transcript
- **Use case:** User follows the meeting from the console.
- **Steps:** Open the meeting page and talk in the meeting.
- **Pass if:** Your words appear within a few seconds under your name, and the page shows "Live · real time".

### TC-19 · Two speakers
- **Use case:** The MOM knows who said what.
- **Steps:** Two people speak in turns from two devices.
- **Pass if:** The transcript groups lines under each person's own name.

### TC-20 · Reload during the meeting
- **Use case:** User refreshes or opens the page late.
- **Steps:** Reload the meeting page mid meeting, or open it on a second device.
- **Pass if:** All earlier lines show and new lines keep arriving.

### TC-21 · Lobby, host admits the bot
- **Use case:** Meetings that use a lobby.
- **Steps:** Turn on the lobby, send the bot, admit it after a minute.
- **Pass if:** The bot waits, then joins and the transcript starts.

### TC-22 · Lobby, nobody admits the bot
- **Use case:** The bot does not wait forever.
- **Steps:** Turn on the lobby and never admit the bot.
- **Pass if:** After about 10 minutes the bot gives up and the meeting shows failed with "No other participants joined".

### TC-23 · Meeting never starts
- **Use case:** The bot does not wait forever for a host.
- **Steps:** Send the bot to a scheduled meeting that nobody starts.
- **Pass if:** After about 15 minutes the meeting shows failed with "No other participants joined".

### TC-24 · Client's Teams meeting
- **Use case:** A meeting organised by another company.
- **Steps:** Send the bot to a Teams meeting a non-TCG person organises.
- **Pass if:** The bot joins, from the lobby if they have one, and the transcript works.

### TC-25 · Personal Teams meeting
- **Use case:** A `teams.live.com` link from a personal account.
- **Steps:** Send the bot to a personal Teams meeting.
- **Pass if:** The bot joins and records. It shows as a guest here, which is expected.

## 4. Verified bot in Teams, *Needs IT*

### TC-26 · Bot is not Unverified
- **Use case:** In TCG meetings the bot shows as a TCG member.
- **Steps:** Send the bot to a Teams meeting a TCG person organises, then open the participant list.
- **Pass if:** The bot shows without the Unverified label. Today it shows Unverified until IT turns off MFA for the MOM account.

### TC-27 · Bot has a profile photo
- **Use case:** The bot looks like a real TCG account.
- **Steps:** Same as TC-26, after a photo is set on the MOM account.
- **Pass if:** The participant list shows the MOM photo next to the bot.

### TC-28 · No second MOM entry
- **Use case:** Invited meetings show one notetaker, not two.
- **Steps:** Invite `MOM@tcgdigital.com` to a TCG Teams meeting and start it.
- **Pass if:** Only one MOM entry shows in the meeting. Today the invited MOM and the guest bot show separately.

## 5. The bot leaving

### TC-29 · Make bot leave
- **Use case:** User stops the notes early.
- **Steps:** Click "Make bot leave" on the meeting page.
- **Pass if:** The bot leaves the meeting, the status goes processing then completed, and the button turns off.

### TC-30 · Everyone leaves
- **Use case:** The bot does not stay in an empty meeting.
- **Steps:** All people leave the meeting.
- **Pass if:** The bot leaves about 30 seconds later and the MOM starts.

### TC-31 · Only other notetakers left
- **Use case:** Another bot like Otter does not keep ours inside.
- **Steps:** Leave the meeting so only our bot and another notetaker bot remain.
- **Pass if:** Our bot leaves about 30 seconds later.

### TC-32 · Long silence
- **Use case:** The bot leaves a meeting where nobody talks.
- **Steps:** Stay in the meeting but silent for 13 minutes after the bot joins.
- **Pass if:** The bot leaves after about 10 minutes of silence, counted from 2 minutes after it joined.

### TC-33 · Host removes the bot
- **Use case:** The host kicks the bot out.
- **Steps:** Remove the bot from the participant list mid meeting.
- **Pass if:** The meeting moves to processing and a MOM is made from what was said before.

## 6. One bot per meeting

### TC-34 · Two people add the same meeting
- **Use case:** Two colleagues both send the bot.
- **Steps:** User A sends the bot to a meeting link, then user B sends the same link the same day.
- **Pass if:** User B sees "The notetaker is already added to this meeting", only one bot joins, and only user A gets the MOM.

### TC-35 · Same link on another day
- **Use case:** A recurring meeting reuses one link.
- **Steps:** Schedule the same link for today and for tomorrow.
- **Pass if:** Both are accepted.

### TC-36 · Same link after the bot finished
- **Use case:** A meeting is restarted after the bot left.
- **Steps:** After the first bot finishes, send the same link again the same day.
- **Pass if:** Accepted and a new bot joins.

### TC-37 · Console and invite for one meeting
- **Use case:** User sends the bot and also invites MOM.
- **Steps:** Send the bot from the console, then invite `MOM@tcgdigital.com` to the same meeting.
- **Pass if:** Only one bot joins the meeting.

## 7. Inviting MOM from Outlook or Teams

### TC-38 · Invite to a scheduled meeting
- **Use case:** User invites the bot like a colleague.
- **Steps:** Schedule a Teams meeting 10 minutes ahead and invite `MOM@tcgdigital.com`.
- **Pass if:** Within about a minute it shows on the console calendar page, and the bot joins at the start time.

### TC-39 · Inviter gets the MOM, *Needs IT*
- **Use case:** The person who invited the bot receives the minutes.
- **Steps:** A TCG user invites MOM and holds the meeting to the end.
- **Pass if:** That user receives the MOM email. Today the MOM is made but the email shows skipped.

### TC-40 · Forwarded client meeting, *Needs IT*
- **Use case:** A client organises, a TCG attendee brings the bot.
- **Steps:** The client invites a TCG user, who forwards the invite to `MOM@tcgdigital.com`.
- **Pass if:** The bot joins and the MOM goes to the TCG user who forwarded it, never to the client.

### TC-41 · Client invites MOM directly
- **Use case:** An outsider tries to get TCG's minutes.
- **Steps:** A non-TCG person invites `MOM@tcgdigital.com` to their meeting.
- **Pass if:** The bot joins and the MOM is made, but nobody receives an email.

### TC-42 · Meeting moved
- **Use case:** The organiser changes the time.
- **Steps:** Move an invited meeting to a new time.
- **Pass if:** Within about a minute the calendar page shows the new time and the bot joins at it.

### TC-43 · Meeting cancelled
- **Use case:** The organiser cancels.
- **Steps:** Cancel an invited meeting.
- **Pass if:** Within about a minute it no longer shows as scheduled and no bot joins.

### TC-44 · Recurring series
- **Use case:** Series invites are ignored on purpose.
- **Steps:** Invite MOM to a weekly recurring meeting.
- **Pass if:** Nothing is scheduled on the calendar page.

### TC-45 · Invite after the meeting started
- **Use case:** User remembers the bot mid meeting.
- **Steps:** Start a meeting, then invite MOM to it.
- **Pass if:** The bot joins within about a minute.

## 8. Minutes and email

### TC-46 · MOM content
- **Use case:** The main result of the product.
- **Steps:** Hold a 5 minute meeting with clear decisions and action items, say owners and due dates, then let the bot leave.
- **Pass if:** The meeting page shows a summary, the outcomes with the right owners and due dates, and any open questions.

### TC-47 · MOM email
- **Use case:** The person who added the bot gets the minutes.
- **Steps:** Check the inbox of the user who sent the bot after TC-46.
- **Pass if:** An email from TCG Meeting Notes `mom@tcgdigital.com` arrives with subject "MOM: <title> (<date>)", the same outcomes, and the MEETING / NOTE TAKER footer, and the meeting page shows it was sent to that address.

### TC-48 · Other attendees get no email
- **Use case:** Only the person who added the bot receives the MOM.
- **Steps:** A second TCG user joins the TC-46 meeting as a normal participant.
- **Pass if:** The second user receives nothing.

### TC-49 · Nobody else joined
- **Use case:** The bot was alone in the meeting.
- **Steps:** Send the bot to a meeting where no person joins, or leave right after it joins.
- **Pass if:** The meeting shows failed with "No other participants joined" and no email arrives.

### TC-50 · Nobody spoke
- **Use case:** People joined but stayed muted.
- **Steps:** Join with a person, stay muted, end the meeting.
- **Pass if:** The meeting shows failed with "No speech was detected".

### TC-51 · Regenerate and resend
- **Use case:** User wants a fresh MOM.
- **Steps:** On a completed meeting, click "Regenerate & resend MOM".
- **Pass if:** The status shows processing, then completed with new minutes, and a new email arrives.

### TC-52 · Regenerate only after the meeting
- **Use case:** Minutes need a finished meeting.
- **Steps:** Open a meeting while the bot is still in it.
- **Pass if:** "Regenerate & resend MOM" is turned off until the meeting ends.

## 9. Console pages

### TC-53 · Home page
- **Use case:** Quick access to recent meetings.
- **Steps:** Open the home page after a few meetings, click one.
- **Pass if:** The latest meetings are listed and clicking one opens its page.

### TC-54 · Meetings list
- **Use case:** Find a past meeting.
- **Steps:** On the meetings page, search by title, filter by status and platform, change the sort, go to the next page.
- **Pass if:** Each control changes the list correctly and the count matches.

### TC-55 · Calendar page
- **Use case:** See upcoming bot joins.
- **Steps:** Open the calendar page, schedule a new bot in another tab.
- **Pass if:** All scheduled bots show and the new one appears within about 30 seconds.

### TC-56 · Meeting page details
- **Use case:** Everything about one meeting in one place.
- **Steps:** Open a completed meeting.
- **Pass if:** It shows the bot state, start and join times, email result, transcript and MOM. The copy button copies the meeting ID, and "Open meeting link" opens the meeting.

### TC-57 · Broken meeting link
- **Use case:** User opens an old or mistyped link.
- **Steps:** Change a few characters in a meeting page link and open it.
- **Pass if:** The page says the meeting is not available and offers a way back to all meetings.

### TC-58 · App name
- **Use case:** The product shows one name everywhere.
- **Steps:** Check the browser tab, page header, page footers and the MOM email footer.
- **Pass if:** All show Meeting Note Taker or MEETING / NOTE TAKER.

### TC-59 · Phone screen
- **Use case:** User checks a meeting from their phone.
- **Steps:** Log in on a phone, send a bot, open the meeting page.
- **Pass if:** Every page fits the screen without sideways scrolling and all buttons work.

### TC-60 · Other browsers
- **Use case:** Users are on different browsers.
- **Steps:** Repeat TC-01, TC-08 and TC-56 in Chrome, Edge and Safari.
- **Pass if:** All three behave the same.
