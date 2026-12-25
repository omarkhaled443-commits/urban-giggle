/**
 * Logs the bot's group messages in the Google Sheet this script belongs to.
 * The bot posts each message here; see "Logging to a Google Sheet" in README.md.
 *
 * Inbox columns: time (UTC), chat, chat ID, sender, message, message ID, reply to, topic.
 */
const RECENT_ROWS = 300; // how far back to look for a message that was already logged

function doPost(event) {
  const message = JSON.parse(event.postData.contents);
  if (message.ping) return ContentService.createTextOutput("ok");
  if (!message.chat || !message.message_id) return ContentService.createTextOutput("not a message");

  const lock = LockService.getScriptLock();
  lock.waitLock(20000); // one at a time, so no two messages take the same row
  try {
    const inbox = SpreadsheetApp.getActiveSpreadsheet().getSheetByName("Inbox");
    if (!alreadyLogged(inbox, message)) {
      inbox.getRange(inbox.getLastRow() + 1, 1, 1, 8).setValues([toRow(message)]);
      SpreadsheetApp.flush();
    }
  } finally {
    lock.releaseLock();
  }
  return ContentService.createTextOutput("ok");
}

/** The bot sends a message again when it gets no answer, so the same one can arrive twice. */
function alreadyLogged(inbox, message) {
  const last = inbox.getLastRow();
  const first = Math.max(2, last - RECENT_ROWS + 1);
  if (last < first) return false;
  return inbox
    .getRange(first, 3, last - first + 1, 4)
    .getDisplayValues()
    .some((row) => row[0] === String(message.chat.id) && row[3] === String(message.message_id));
}

function toRow(message) {
  const from = message.from || {};
  const name = [from.first_name, from.last_name].filter(Boolean).join(" ");
  const sender = name && from.username ? `${name} (@${from.username})` : name;
  const reply = message.reply_to_message || {};

  // The bot puts "[topic: name] " before the text of a message in a forum topic.
  let text = String(message.text || "");
  let topic = message.chat.is_forum ? "General" : "";
  if (message.is_topic_message) {
    const tag = text.match(/^\[topic: ([^\n]*?)\] /);
    topic = tag ? tag[1] : savedTopic(message) || `Topic #${message.message_thread_id}`;
    if (tag) text = text.slice(tag[0].length);
  }
  const time = new Date(message.date).toISOString().slice(0, 19).replace("T", " ");
  return [
    time,
    asText(message.chat.title),
    asText(message.chat.id),
    asText(sender),
    asText(text),
    message.message_id,
    reply.message_id || "",
    asText(topic),
  ];
}

/** Topic names saved earlier in the Topics tab, newest last. */
function savedTopic(message) {
  const topics = SpreadsheetApp.getActiveSpreadsheet().getSheetByName("Topics");
  if (!topics) return "";
  const key = `topic ${message.message_thread_id} in ${message.chat.id}`;
  const match = topics.getDataRange().getDisplayValues().reverse().find((row) => row[0] === key);
  return match ? match[1] : "";
}

/** A leading apostrophe makes Sheets keep a value as text, so no message can become a formula. */
function asText(value) {
  return value ? `'${value}` : "";
}
