"""Private installation rehearsal, disconnected from external sources."""
import os
from datetime import datetime
from html import escape

from fastapi.responses import HTMLResponse

from app import database
from app.access import private_app

app = private_app()


def timestamp(value):
    return datetime.fromtimestamp(value, database.ZONE).isoformat() if value else "Czekam na timer"


@app.get("/", response_class=HTMLResponse)
def dashboard():
    last = database.get_status()["last_tick_at"]
    return (f'<!doctype html><html lang="pl"><meta charset="utf-8"><title>Dot Relay</title>'
            f'<h1>Dot Relay</h1><p>Próba instalacji A · wysyłka wyłączona</p>'
            f'<p>Wersja {escape(os.getenv("DOT_RELAY_SHA", "development"))}</p>'
            f'<p>Ostatnie wykonanie {timestamp(last)}</p></html>')
