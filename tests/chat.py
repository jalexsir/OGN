"""Дії редактора в тестах."""

from types import SimpleNamespace

from conftest import EDITOR_ID


class Chat:
    def __init__(self, editor, clock):
        self.editor, self.clock, self.answers = editor, clock, []

    async def write(self, text, *, user=EDITOR_ID, reply_to=None, sent_at=None):
        reply = SimpleNamespace(text=reply_to.text, from_user=SimpleNamespace(is_bot=True)) if reply_to else None
        message = SimpleNamespace(text=text, date=sent_at or self.clock(), reply_to_message=reply)
        await self.editor.on_message(self._update(user, message=message))

    async def press(self, data, *, user=EDITOR_ID, message_id=1):
        async def answer(text):
            self.answers.append(text)

        query = SimpleNamespace(data=data, answer=answer, message=SimpleNamespace(message_id=message_id))
        await self.editor.on_callback(self._update(user, callback_query=query))
        return self.answers[-1] if self.answers else None

    @staticmethod
    def _update(user, message=None, callback_query=None):
        who = SimpleNamespace(id=user)
        return SimpleNamespace(effective_user=who, effective_chat=who, message=message, callback_query=callback_query)


def buttons(message):
    return {b.text: b.callback_data for row in message.reply_markup.inline_keyboard for b in row}
