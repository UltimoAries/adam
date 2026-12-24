"""Reply policy shared by explicit browser commands and wake requests."""
from contextvars import ContextVar


# Bind the in-flight entry only during speech delivery. Publishing a first
# sentence must associate the page with the right follow-up grant immediately.
delivery_entry = ContextVar('delivery_entry', default=None)


def command_reply(entry, result, deliver):
    typed = entry.get('trigger') == 'text'
    if typed and not entry.get('speak_reply'):
        return result
    token = delivery_entry.set(entry)
    try:
        return deliver(result, entry['unit_id'])
    except Exception:
        if not typed:
            raise
        return dict(result, delivery_error='The answer could not be played. The command was not retried.')
    finally:
        delivery_entry.reset(token)
