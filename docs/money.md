# Money

LifePilot records what you spend and tells you what it means. It can't log in to a bank, open a payment
app or move money.

## Where payments come from

| Feed | How |
| --- | --- |
| You | Say or type it: "paid 240 at Sharma Kirana" in the chat, Telegram or on a call |
| Bank statement | `/money` → Import statement, or `python -m lifepilot import FILE.csv "HDFC 1234"` |
| Bank messages | Share the text with LifePilot on the phone, or let the app's full version read them (see below), or `POST /v1/finance/sms` |

Every UPI app pays from a bank account, so your bank's statement covers Google Pay, PhonePe, Paytm and the
rest in one file. Download it as **CSV**. An Excel file works after *Save As → CSV*. PDFs don't.

The import shows what it found before it saves anything, and can be undone from the same page. Importing
the same file again, or two files that overlap, doesn't count anything twice.

## One payment stays one payment

Payments are matched in this order:

1. The same UPI reference number: the same payment.
2. The same amount, around the same time, to the same place, from a *different* feed: the same payment.
3. The same amount and time, but the names differ or are missing: counted, and `/money` asks you whether
   they're the same.

Two equal payments inside one feed are two payments. When a reference leaves one of your accounts and
reaches another, it's a transfer to yourself and isn't spending.

## Categories

Known shops are labelled straight away. For the rest, `/money` asks once per shop or person and remembers.
Use "Don't count" for money lent, paid back or moved between accounts.

If you import both a bank account and a credit card, choose "Don't count" for the card bill in the bank
statement. Otherwise the same spending counts twice.

## Budgets

Set a monthly limit for a category or for everything, on `/money` or by saying "keep food under 4000 a
month". You get one message at 80% and one at 100%, outside quiet hours.

## What it points out

* This month against the same days of last month, and what rose most.
* Payments several times your usual for that shop or category (after at least four payments to the shop, or
  eight in the category), and the same amount charged twice within 10 minutes.
* Recurring payments: weekly, monthly, quarterly or yearly, about the same amount, still going. Price rises
  and the next expected date are included. Ones due by tomorrow are in the morning brief.
* Small payments to one place that add up: five or more in a month, averaging ₹300 or less.

These are patterns in your own numbers, not financial advice.

## Bank alerts from your phone

**One at a time**, in any version of the app: open the bank's text, tap Share (or select the text), choose LifePilot and tap
Send. It counts the payment and says so. When a text says that money came in, LifePilot reminds you to look in your bank's app
before you send anything back, because fake ones are common.

**By themselves**, in the [full version](android.md#two-versions) of the app: in its **Settings**, turn on **Read bank payment texts** and allow SMS. The app sends the alerts from the last 60 days
that are already in your inbox, and then each new one as it arrives. A message the server has seen before is ignored, so
looking again counts nothing twice.

The phone decides what leaves it: only texts that look like a payment alert (a word like debited, credited,
spent or sent, an account, card or UPI mention, and a number), and only from a name or a short number, the way banks send
them. "₹5,000 credited to your account" from an ordinary phone number is a well-known trick and never counts. A message
about a one-time code never leaves, even from a bank. Personal texts never leave. If the server can't be reached, alerts
wait on the phone and go the next time it can.

Android 15 and later block SMS access for apps installed from a file until you allow it: if it says
the setting is restricted, open **App info → ⋮ → Allow restricted settings**, then turn the switch on again.
The same switch turns it off; remove the SMS permission in App info to be sure.

## Privacy

Statements and messages are read on your own computer. The statement file and the text of bank messages
aren't kept: only the date, amount, who was paid, the reference, the account name you gave and, for a
statement, its description line. A bank's text that you share together with words of your own stays in the chat, like
anything you write there. When you chat or call, the model sees your totals and budgets and
whatever it looks up to answer you.

## API

* `GET /v1/finance?month=2026-12`: everything on the page.
* `GET /v1/finance/payments?month=&category=&limit=&offset=`
* `POST /v1/finance/import` `{"text": "<csv>", "name": "...", "account": "...", "dry_run": true}`
* `DELETE /v1/finance/import/{id}`: undo an import. Payments another feed also reported stay.
* `POST /v1/finance/sms` `{"messages": [{"text": "...", "received": "2026-12-20T14:30:00+05:30"}]}`
