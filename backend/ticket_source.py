import json
from typing import Mapping, Protocol


class TicketSource(Protocol):
    def intake(self, ticket_id: int) -> Mapping: ...

    def current(self, ticket_id: int) -> Mapping: ...

    def events(self, ticket_id: int) -> list[Mapping]: ...


class LocalTicketSource:
    def __init__(self, db):
        self.db = db

    def intake(self, ticket_id):
        row = self.db.execute("SELECT payload FROM snapshots WHERE ticket_id = ?", (ticket_id,)).fetchone()
        return json.loads(row["payload"])

    def current(self, ticket_id):
        return dict(self.db.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone())

    def events(self, ticket_id):
        return [
            dict(row) | {"payload": json.loads(row["payload"])}
            for row in self.db.execute("SELECT * FROM events WHERE ticket_id = ? ORDER BY id", (ticket_id,))
        ]
