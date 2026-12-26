from conftest import EDITOR_ID
from ogn.backup import send_backup
from ogn.store import Store


async def test_copy_can_be_restored(bot, store, add, clock, tmp_path):
    n = add()
    await send_backup(bot, EDITOR_ID, store, clock())
    copy = bot.documents[0]
    assert copy.chat_id == EDITOR_ID and copy.filename == "ogn-2027-01-11.db"
    path = tmp_path / "restored.db"
    path.write_bytes(copy.document)
    restored = Store(path)
    assert [x.id for x in restored.queue()] == [n]
    restored.close()
