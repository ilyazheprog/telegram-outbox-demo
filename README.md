**English** · [Русский](README.ru.md)

# One order, two Telegram notifications

[![CI](https://github.com/ilyazheprog/telegram-outbox-demo/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ilyazheprog/telegram-outbox-demo/actions/workflows/ci.yml)

A customer taps Confirm twice. In a different incident, the bot delivers a notification but never receives the acknowledgment. Both can look like duplicate orders. This Python example lets you inspect the SQLite state after each step and see where a duplicate can still occur.

[Read the walkthrough](https://ilyazheprog.com/en/blog/telegram-bots) · [Try all four scenarios](https://ilyazheprog.com/en/blog/telegram-bots#outbox)

## Run offline

Use Python 3.10+ with the standard sqlite3 module. Each scenario creates a temporary database. No Telegram token, dependencies or network connection are required. GitHub Actions runs the tests and verifies the JSON output on Python 3.10–3.15.

```sh
git clone https://github.com/ilyazheprog/telegram-outbox-demo.git
cd telegram-outbox-demo
python3 demo.py --lang en
python3 -m unittest -v
```

Use `--lang en` for English in the terminal and JSON export. Omitting it keeps the original Russian output. The IDs and counters are the same in both languages.

```sh
python3 demo.py --lang en --scenario lost
python3 demo.py --lang en --json
```

| Scenario | What happens | Orders | IDs received |
| --- | --- | ---: | --- |
| double | One event arrives twice, followed by another button tap | 1 | [1] |
| edit | The customer edits a draft, clicks an obsolete button, then confirms the new revision | 1 | [1] |
| restart | The database closes and reopens after the order is committed | 1 | [1] |
| lost | The recipient accepts the message but the acknowledgment is lost | 1 | [1, 1] |

## Where the transaction ends

In [outbox.py](outbox.py), confirm acquires a write lock with BEGIN IMMEDIATE before reading the draft. The primary key on events.update_id filters repeated delivery of the same event. A revision check rejects old buttons. The unique constraint on orders.draft_id prevents two different taps from creating two orders.

The order and its pending notification share a transaction. If writing the notification fails, the event and order roll back as well. A separate sender calls send_next and marks the task as sent only after the send function returns successfully.

## Why a retry can still deliver twice

In [demo.py](demo.py) the recipient keeps a list of IDs outside SQLite. The lost scenario appends an ID and then raises TimeoutError.

| Step | Orders | Pending | IDs received |
| --- | ---: | ---: | --- |
| Confirm order | 1 | 1 | [] |
| Lose acknowledgment | 1 | 1 | [1] |
| Reopen database | 1 | 1 | [1] |
| Retry | 1 | 0 | [1, 1] |
| Check empty queue | 1 | 0 | [1, 1] |

If the timeout occurs before the recipient appends the ID, the retry delivers only one copy. [Tests](test_outbox.py) cover both cases, a failed outbox insert and simultaneous confirmations from separate connections.

## Scope

This example uses one sender and one notification type per order. Retries are explicit. Reopening the SQLite file simulates a restart. Multiple workers would need to coordinate claims. A downstream CRM can use a stable order ID to prevent duplicate deals. The [CRM webhook demo](https://github.com/ilyazheprog/crm-webhook-demo) shows how the receiver handles duplicates.
