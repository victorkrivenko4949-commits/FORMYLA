"""Per-account rolling chat windows, shared by workers. No external API calls under lock."""
from datetime import datetime, timedelta
from math import ceil

from sqlalchemy import and_, or_, text

from models import CuratorChatMessage, User, db


class ChatLimit(Exception):
    def __init__(self, limit, period, wait):
        self.retry_after = max(1, ceil(wait.total_seconds()))
        super().__init__(f'Достигнут лимит в {limit} сообщений за {period}. '
                         f'Попробуй снова через {ceil(self.retry_after / 60)} мин.')


def reserve_message(user_id, content, *, image=False):
    """Check and insert as one transaction, including concurrent sends from different tabs.

    A pending screenshot reserves a slot before recognition, without exposing incomplete
    messages in history. A crashed worker's reservation stops counting after 10 minutes.
    """
    from services.curator_chat import add_message

    connection = db.session.connection()
    if connection.dialect.name == 'sqlite':
        if not connection.connection.driver_connection.in_transaction:
            db.session.execute(text('BEGIN IMMEDIATE'))
    else:
        db.session.query(User.id).filter(User.id == user_id).with_for_update().one()
    now = datetime.utcnow()
    msg = CuratorChatMessage
    times = (db.session.query(msg.created_at)
             .filter(msg.user_id == user_id, msg.created_at > now - timedelta(days=1),
                     or_(msg.role == 'user',
                         and_(msg.role == 'upload', msg.created_at > now - timedelta(minutes=10))))
             .order_by(msg.created_at.desc()).limit(500).all())
    blocked = []
    for limit, period, window in ((200, 'час', timedelta(hours=1)), (500, '24 часа', timedelta(days=1))):
        if len(times) >= limit:
            delay = times[limit - 1][0] + window - now
            if delay > timedelta():
                blocked.append(ChatLimit(limit, period, delay))
    if blocked:
        db.session.rollback()
        raise max(blocked, key=lambda e: e.retry_after)
    row = add_message(user_id, 'upload' if image else 'user', '' if image else content)
    row.created_at = now
    db.session.flush()
    message_id = row.id
    db.session.commit()
    return message_id


def finish_upload(user_id, message_id, text=None):
    """Persist only the caption, never image bytes or extracted text."""
    pending = CuratorChatMessage.query.filter_by(user_id=user_id, id=message_id, role='upload')
    if text is None:
        pending.delete(synchronize_session=False)
    else:
        if pending.update({'role': 'user', 'content': ('[Скриншот] ' + text).rstrip()},
                          synchronize_session=False) != 1:
            raise RuntimeError('Screenshot reservation missing')
    db.session.commit()
