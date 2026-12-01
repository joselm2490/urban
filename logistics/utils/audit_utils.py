from django.utils import timezone


def get_audit_user_name(user):
    if user and getattr(user, 'is_authenticated', False):
        full = (user.get_full_name() or '').strip()
        return full or getattr(user, 'username', 'Sistema')
    return 'Sistema'


def append_history_log(existing_text, action_text, user=None):
    ts = timezone.localtime().strftime('%d/%m/%Y %H:%M')
    actor = get_audit_user_name(user)
    entry = f"[{ts}] {action_text} ({actor})\n"
    return f"{existing_text}{entry}" if existing_text else entry
