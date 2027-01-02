# Telegram personal assistant

A private Telegram bot, powered by Claude, that reads the chats you connect and answers only you.
Ask it things like "what did the team agree on this week?" or "remind me Sunday at 9 to follow up".

| Source | How it gets in | Limits |
|---|---|---|
| Telegram groups | Add the bot to the group | Only messages sent after it joins |
| WhatsApp chats | Export chat, Without media, and send the file to the bot | A snapshot. Send a newer export to update it; only new messages are added |
| Anything else | Forward messages to the bot | |
| Photos and PDFs | Send one with a question, or reply to one | 20 MB; not kept after the answer |

It also keeps tasks with reminders, writes a digest (`/digest`, or daily), and drafts messages to
your Telegram groups. It can't listen to voice notes, and it can't send anything to WhatsApp.

## Set up

You need a computer or small server that stays on, with Docker.

1. In Telegram, message **@BotFather**, send `/newbot`, and copy the token.
2. Still in BotFather, send `/setprivacy`, choose your bot, then **Disable**. Without this the bot
   can't see normal group messages. Do it before adding the bot to any group.
3. Create an API key in the [Claude Console](https://platform.claude.com). Usage is billed there,
   separately from a claude.ai plan. Set a monthly spend limit while you are there.
4. On the machine that will host the bot, download this repository and run `./setup.sh`. Paste the
   two keys when it asks. It checks them, starts the bot and shows a 6-digit code.
5. Send that code to the bot. You become its owner, and it ignores everyone else from then on.

To change a setting later, edit `.env` and run `docker compose up -d`.

On Google Cloud, `./deploy-gcp.sh PROJECT_ID` in Cloud Shell creates the server and runs the setup on it.

Without Docker (Python 3.12 or later): `pip install -r requirements.txt`, `python -m assistant.setup`,
then `python -m assistant`.
Run only one copy at a time; Telegram refuses a second one.

## Weekly follow-up report

`/weekly` reports, for each project chat, what waits on whom and for how long, what is holding up work, and
which instructions given in chat need written confirmation. `/weekly Site Team` covers one chat.
To get it every week, run `./update.sh WEEKLY_REPORT=sun-08:00` on the server.

It knows only what was written in the chats, so check items against your official logs before using them
in a letter or a claim.

## Privacy and safety

- The bot ignores everyone but its owner, and leaves groups that anyone else adds it to.
- It posts in a group only when you mention it there, reply to it there, or tap **Send** on a draft.
- An answer in a group uses that group's messages only, never your other chats, tasks or private conversation.
- Messages are stored unencrypted in `data/assistant.db` on your machine. Back that file up and
  protect it. Only the account that runs the bot can read it, so with Docker a backup needs `sudo`.
- `/forget <chat name>` deletes a chat's messages and drafts, and your conversation with the bot, which
  may quote them. Tasks stay, and so do messages already sent and copies in a Google Sheet or webhook.
- When you ask something, the messages needed to answer it go to the Claude API. The default model
  requires Anthropic to retain API data for 30 days.
- Group members see the bot in the member list, but it doesn't announce that it records. For groups
  with clients or consultants, check your confidentiality obligations and tell people first.

## Develop

`pip install -r requirements-dev.txt`, then `pytest`. The tests fake Telegram and Claude, so they
need no keys.

## Changing settings on the server

`./update.sh DAILY_DIGEST=08:00` changes a setting in `.env` and restarts the bot with the latest code.

Telegram delivers a bot's messages to one receiver only. To let another service see them too, set `RELAY_URL`
to a webhook: the bot sends it a copy of every new message from the groups it is active in. Sending the bot
`/relay https://...` does the same from Telegram. `./go` updates the bot with the daily digest at 08:00.

### Logging to a Google Sheet

`tools/sheet_logger.gs` lets the bot log group messages in a Google Sheet, with no other service in between.
The sheet needs a tab named `Inbox` with a header row; the script lists the columns.

1. In the sheet, open **Extensions > Apps Script**, replace the code with `tools/sheet_logger.gs` and save.
2. **Deploy > New deployment > Web app**. Execute as **Me**, access for **Anyone**. Approve the permissions.
3. Send the bot the link that ends in `/exec`, in your private chat. It checks the link and confirms.

Anyone who has the link can add rows to the sheet, so keep it private.
