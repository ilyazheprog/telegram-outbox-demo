"""Replay four deterministic failure scenarios against temporary databases."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from outbox import confirm, database, send_next

SCENARIOS = {
    "double": ("Два нажатия", ["confirm", "replay", "click", "send"]),
    "edit": ("Старая кнопка", ["edit", "confirm", "updated", "send"]),
    "restart": ("Перезапуск", ["confirm", "restart", "send", "check"]),
    "lost": ("Потеря ответа", ["confirm", "timeout", "restart", "retry", "check"]),
}

LABELS = {
    "confirm": "Клиент нажал «Отправить»",
    "replay": "Повтор события №11",
    "click": "Ещё одно нажатие",
    "edit": "Клиент изменил срок",
    "updated": "Подтверждена новая версия",
    "send": "Отправка менеджеру",
    "timeout": "Ответ потерялся",
    "retry": "Повторная отправка",
    "restart": "Перезапуск",
    "check": "Проверка очереди",
}

DETAILS = {
    "created": "Заявка №1 и задание на отправку сохранены одной транзакцией.",
    "duplicate_event": "Событие №11 уже обработано. В базе ничего не меняется.",
    "already_confirmed": "У события №12 новый номер, но для этого черновика уже есть заявка.",
    "edited": "Текущая версия черновика — 2. Старая кнопка ссылается на версию 1.",
    "stale_draft": "Кнопка относится к старой версии. Заказ по ней создать нельзя.",
    "sent": "Менеджер получил уведомление о заявке №1. Задание отмечено выполненным.",
    "timeout": "Менеджер уже получил сообщение. Подтверждение не вернулось, задание осталось в очереди.",
    "reopened": "Файл SQLite открыт заново. В нём сохранились заявка и задание.",
    "idle": "Очередь пуста. Повторный запуск ничего не отправляет.",
}


EN_TITLES = {
    "double": "Double tap",
    "edit": "Old button",
    "restart": "Restart",
    "lost": "Lost reply",
}

EN_LABELS = {
    "confirm": "Customer taps Send",
    "replay": "Event #11 arrives again",
    "click": "Customer taps again",
    "edit": "Customer changes the deadline",
    "updated": "Customer confirms the new draft",
    "send": "Notify the manager",
    "timeout": "The reply gets lost",
    "retry": "Retry delivery",
    "restart": "Restart the bot",
    "check": "Check the queue",
}

EN_DETAILS = {
    "created": "One transaction saved order #1 and queued its notification.",
    "duplicate_event": "The bot already processed event #11. The database stays unchanged.",
    "already_confirmed": "Event #12 has a new ID, but this draft already has an order.",
    "edited": "The draft is now at revision 2. The old button still points to revision 1.",
    "stale_draft": "This button refers to an older revision. The bot rejects the order.",
    "sent": "The manager received a message about order #1. The bot marked the job as sent.",
    "timeout": "The manager got the message. The bot never got a reply, so the job stays queued.",
    "reopened": "The bot reopened SQLite. Both the order and the delivery job are still there.",
    "idle": "The queue is empty. Running the sender again delivers nothing.",
}


def run(name: str, lang: str = "ru") -> dict:
    title, actions = SCENARIOS[name]
    labels, details = LABELS, DETAILS
    if lang == "en":
        title, labels, details = EN_TITLES[name], EN_LABELS, EN_DETAILS
    elif lang != "ru":
        raise ValueError(f"Unknown language: {lang}")
    received = []  # Independent recipient, deliberately outside the bot's database.
    steps = []

    def lose_reply(order_id: int) -> None:
        received.append(order_id)
        raise TimeoutError("recipient accepted, reply lost")

    with TemporaryDirectory() as directory:
        path = Path(directory) / "demo.sqlite"
        with database(path) as db:
            db.execute("INSERT INTO drafts VALUES (1, 1)")

        # Each step gets a fresh connection. Only committed changes survive.
        for action in actions:
            with database(path) as db:
                if action == "edit":
                    db.execute("UPDATE drafts SET revision = 2 WHERE id = 1")
                    status = "edited"
                elif action in ("confirm", "replay", "click", "updated"):
                    event = 11 if action in ("confirm", "replay") else 12
                    status = confirm(db, event, 1, 2 if action == "updated" else 1)
                elif action == "restart":
                    status = "reopened"
                elif action == "timeout":
                    try:
                        send_next(db, lose_reply)
                    except TimeoutError:
                        status = "timeout"
                    else:
                        raise AssertionError("Expected a pending notification")
                else:
                    status = send_next(db, received.append)

                steps.append(
                    {
                        "label": labels[action],
                        "detail": details[status],
                        "status": status,
                        "orders": db.execute("SELECT COUNT(*) FROM orders").fetchone()[
                            0
                        ],
                        "pending": db.execute(
                            "SELECT COUNT(*) FROM outbox WHERE sent = 0"
                        ).fetchone()[0],
                        "received": received.copy(),
                    }
                )
    return {"id": name, "title": title, "steps": steps}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=SCENARIOS)
    parser.add_argument("--json", action="store_true", help="Export all step snapshots")
    parser.add_argument(
        "--lang",
        choices=("ru", "en"),
        default="ru",
        help="Output language (default: ru)",
    )
    args = parser.parse_args()
    traces = [
        run(name, args.lang)
        for name in ([args.scenario] if args.scenario else SCENARIOS)
    ]
    if args.json:
        print(json.dumps(traces, ensure_ascii=False, indent=2))
        return
    orders, pending, received = (
        ("orders", "pending", "received IDs")
        if args.lang == "en"
        else ("заявок", "в очереди", "получены номера")
    )
    for trace in traces:
        print(f"\n{trace['title']}")
        for step in trace["steps"]:
            print(
                f"{step['label']:<29} {orders} {step['orders']} | "
                f"{pending} {step['pending']} | {received} {step['received']}"
            )


if __name__ == "__main__":
    main()
