"""Собирает dashboard/data.js из bot/seed.json без бота (стартовое заполнение из стратегии)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from bot.db import DB  # noqa: E402
from bot.export import build_payload  # noqa: E402

seed = json.load(open(ROOT / "bot" / "seed.json", encoding="utf-8"))
db = DB(":memory:")
db.seed(seed)
payload = build_payload(db, seed, [], mode="seed")
out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dashboard" / "data.js"
out.write_text("// Сгенерировано tools/build_seed.py из bot/seed.json. В рабочем режиме файл перезаписывает бот.\n"
               "window.CLUB_DATA = " + json.dumps(payload, ensure_ascii=False, indent=1) + ";\n", encoding="utf-8")
print("ok", out, len(payload["tasks"]), "tasks", len(payload["events"]), "events")
