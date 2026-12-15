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


def run(name: str) -> dict:
    title, actions = SCENARIOS[name]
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

                steps.append({
                    "label": LABELS[action],
                    "detail": DETAILS[status],
                    "status": status,
                    "orders": db.execute("SELECT COUNT(*) FROM orders").fetchone()[0],
                    "pending": db.execute(
                        "SELECT COUNT(*) FROM outbox WHERE sent = 0"
                    ).fetchone()[0],
                    "received": received.copy(),
                })
    return {"id": name, "title": title, "steps": steps}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=SCENARIOS)
    parser.add_argument("--json", action="store_true", help="Export all step snapshots")
    args = parser.parse_args()
    traces = [run(name) for name in ([args.scenario] if args.scenario else SCENARIOS)]
    if args.json:
        print(json.dumps(traces, ensure_ascii=False, indent=2))
        return
    for trace in traces:
        print(f"\n{trace['title']}")
        for step in trace["steps"]:
            print(f"{step['label']:<29} заявок {step['orders']} | "
                  f"в очереди {step['pending']} | получены номера {step['received']}")


if __name__ == "__main__":
    main()
